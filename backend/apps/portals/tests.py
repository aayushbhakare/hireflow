import time

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from apps.resumes.models import Resume

from .catalog import PORTAL_CATALOG
from .crypto import decrypt_session_payload
from .models import PortalConnection, PortalResumeState
from .resume_state import compare_portal_resume_with_recommendation
from .services import check_portal_connection

User = get_user_model()


class PortalConnectionsTests(APITestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(
            email="portal.a@example.com",
            password="StrongPassword!1",
            is_email_verified=True,
        )
        self.user_b = User.objects.create_user(
            email="portal.b@example.com",
            password="StrongPassword!2",
            is_email_verified=True,
        )
        self.list_url = reverse("portal-list-create")

    def test_unauthenticated_access_rejected(self):
        self.assertEqual(self.client.get(self.list_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.post(self.list_url, {"portal": "naukri"}).status_code, status.HTTP_403_FORBIDDEN)

    def test_catalog_listing_creation_resume_ownership_and_isolation(self):
        resume_a = Resume.objects.create(
            user=self.user_a,
            title="Python CV",
            original_filename="python.pdf",
            file_format="pdf",
            file_size=1024,
            storage_backend="local",
            storage_key="users/1/resumes/a.pdf",
        )
        resume_b = Resume.objects.create(
            user=self.user_b,
            title="Other User CV",
            original_filename="other.pdf",
            file_format="pdf",
            file_size=1024,
            storage_backend="local",
            storage_key="users/2/resumes/b.pdf",
        )

        self.client.force_authenticate(user=self.user_a)
        list_res = self.client.get(self.list_url)
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_res.json()), len(PORTAL_CATALOG))
        self.assertTrue(all(item["connection"] is None for item in list_res.json()))

        # Creating connection starts honestly as pending_login, never connected
        create_res = self.client.post(
            self.list_url,
            {
                "portal": "naukri",
                "preferred_resume": str(resume_a.id),
                "resume_handling_mode": PortalConnection.RESUME_PROMPT_BEFORE_REPLACE,
            },
            format="json",
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        naukri = create_res.json()
        self.assertEqual(naukri["status"], PortalConnection.STATUS_PENDING_LOGIN)
        self.assertEqual(naukri["health"], "pending")
        self.assertFalse(naukri["has_session"])
        self.assertNotIn("encrypted_session_data", naukri)

        # Duplicate portal blocked; insecure URLs and custom URL on non-company portal rejected; cross-user resume rejected
        self.assertEqual(self.client.post(self.list_url, {"portal": "naukri"}, format="json").status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            self.client.post(self.list_url, {"portal": "company_portal", "portal_url": "http://insecure.example"}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.patch(reverse("portal-detail", args=[naukri["id"]]), {"portal_url": "https://naukri.com"}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.patch(reverse("portal-detail", args=[naukri["id"]]), {"preferred_resume": str(resume_b.id)}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Password submission rejected
        pw_res = self.client.post(
            self.list_url,
            {"portal": "wellfound", "password": "secret-password"},
            format="json",
        )
        self.assertEqual(pw_res.status_code, status.HTTP_400_BAD_REQUEST)

        # User B cannot access or mutate User A's portal connection
        self.client.force_authenticate(user=self.user_b)
        self.assertEqual(self.client.get(reverse("portal-detail", args=[naukri["id"]])).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.post(reverse("portal-check", args=[naukri["id"]])).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.post(reverse("portal-disconnect", args=[naukri["id"]])).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.delete(reverse("portal-detail", args=[naukri["id"]])).status_code, status.HTTP_404_NOT_FOUND)

    def test_encrypted_session_lifecycle_expiry_reconnect_and_portal_isolation(self):
        fernet_key = Fernet.generate_key().decode("utf-8")
        with override_settings(PORTAL_ENCRYPTION_KEY=fernet_key):
            self.client.force_authenticate(user=self.user_a)
            naukri_id = self.client.post(self.list_url, {"portal": "naukri"}, format="json").json()["id"]
            company_id = self.client.post(
                self.list_url,
                {"portal": "company_portal", "portal_url": "https://careers.acme.example", "custom_label": "Acme"},
                format="json",
            ).json()["id"]

            # Checking without session does NOT mark connected
            check_empty = self.client.post(reverse("portal-check", args=[naukri_id]))
            self.assertEqual(check_empty.status_code, status.HTTP_200_OK)
            self.assertEqual(check_empty.json()["status"], PortalConnection.STATUS_PENDING_LOGIN)
            self.assertIsNotNone(check_empty.json()["last_checked_at"])
            self.assertIsNone(check_empty.json()["last_verified_at"])

            # Cross-domain cookie or embedded password rejected on session upload
            bad_domain = self.client.post(
                reverse("portal-session", args=[naukri_id]),
                {"cookies": [{"name": "sid", "value": "tok", "domain": ".evil.com"}]},
                format="json",
            )
            self.assertEqual(bad_domain.status_code, status.HTTP_400_BAD_REQUEST)
            bad_secret = self.client.post(
                reverse("portal-session", args=[naukri_id]),
                {"cookies": [{"name": "password", "value": "abc", "domain": ".naukri.com"}], "password": "raw"},
                format="json",
            )
            self.assertEqual(bad_secret.status_code, status.HTTP_400_BAD_REQUEST)

            # Valid session encrypted at rest and never exposed in API output
            future_ts = int(time.time()) + 3600
            session_res = self.client.post(
                reverse("portal-session", args=[naukri_id]),
                {
                    "cookies": [{"name": "naukri_sid", "value": "sensitive-cookie-val", "domain": ".naukri.com", "expires": future_ts}],
                    "origins": [],
                },
                format="json",
            )
            self.assertEqual(session_res.status_code, status.HTTP_200_OK)
            self.assertTrue(session_res.json()["has_session"])
            self.assertEqual(session_res.json()["status"], PortalConnection.STATUS_PENDING_LOGIN)
            self.assertNotIn("sensitive-cookie-val", session_res.content.decode("utf-8"))

            conn = PortalConnection.objects.get(pk=naukri_id)
            self.assertTrue(conn.encrypted_session_data)
            self.assertNotIn("sensitive-cookie-val", conn.encrypted_session_data)
            decrypted = decrypt_session_payload(conn.encrypted_session_data)
            self.assertEqual(decrypted["cookies"][0]["value"], "sensitive-cookie-val")

            # Live API check without a connector verifier still refuses to claim connected
            check_no_verifier = self.client.post(reverse("portal-check", args=[naukri_id]))
            self.assertEqual(check_no_verifier.json()["status"], PortalConnection.STATUS_PENDING_LOGIN)

            # Service check WITH explicit verifier transitions cleanly to connected
            conn.refresh_from_db()
            check_portal_connection(conn, verifier=lambda portal, payload: portal == "naukri")
            self.assertEqual(conn.status, PortalConnection.STATUS_CONNECTED)
            self.assertIsNotNone(conn.last_verified_at)

            # Disconnect wipes encrypted session and leaves company_portal untouched
            disc_res = self.client.post(reverse("portal-disconnect", args=[naukri_id]))
            self.assertEqual(disc_res.status_code, status.HTTP_200_OK)
            self.assertEqual(disc_res.json()["status"], PortalConnection.STATUS_DISCONNECTED)
            self.assertFalse(disc_res.json()["has_session"])
            conn.refresh_from_db()
            self.assertEqual(conn.encrypted_session_data, "")
            self.assertEqual(PortalConnection.objects.get(pk=company_id).status, PortalConnection.STATUS_PENDING_LOGIN)

            # Expired session transitions cleanly to expired; reconnect resets to pending_login
            past_ts = int(time.time()) - 120
            self.client.post(
                reverse("portal-session", args=[naukri_id]),
                {"cookies": [{"name": "naukri_sid", "value": "old", "domain": ".naukri.com", "expires": past_ts}]},
                format="json",
            )
            expired_res = self.client.post(reverse("portal-check", args=[naukri_id]))
            self.assertEqual(expired_res.json()["status"], PortalConnection.STATUS_EXPIRED)
            self.assertEqual(expired_res.json()["health"], "needs_reconnection")

            reconn_res = self.client.post(reverse("portal-reconnect", args=[naukri_id]))
            self.assertEqual(reconn_res.status_code, status.HTTP_200_OK)
            self.assertEqual(reconn_res.json()["status"], PortalConnection.STATUS_PENDING_LOGIN)
            self.assertFalse(reconn_res.json()["has_session"])

        # Wrong encryption key handles decryption failure gracefully without crashing
        other_key = Fernet.generate_key().decode("utf-8")
        with override_settings(PORTAL_ENCRYPTION_KEY=fernet_key):
            self.client.post(
                reverse("portal-session", args=[naukri_id]),
                {"cookies": [{"name": "naukri_sid", "value": "v2", "domain": ".naukri.com", "expires": int(time.time()) + 3600}]},
                format="json",
            )
        with override_settings(PORTAL_ENCRYPTION_KEY=other_key):
            corrupt_res = self.client.post(reverse("portal-check", args=[naukri_id]))
            self.assertEqual(corrupt_res.status_code, status.HTTP_200_OK)
            self.assertEqual(corrupt_res.json()["status"], PortalConnection.STATUS_ERROR)
            self.assertFalse(corrupt_res.json()["has_session"])


class PortalResumeStateTests(APITestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(
            email="portal.res.a@example.com",
            password="StrongPassword!1",
            is_email_verified=True,
        )
        self.user_b = User.objects.create_user(
            email="portal.res.b@example.com",
            password="StrongPassword!2",
            is_email_verified=True,
        )
        self.naukri_a = PortalConnection.objects.create(
            user=self.user_a,
            portal="naukri",
            status=PortalConnection.STATUS_CONNECTED,
        )
        self.company_a = PortalConnection.objects.create(
            user=self.user_a,
            portal="company_portal",
            status=PortalConnection.STATUS_CONNECTED,
        )
        self.resume_backend = Resume.objects.create(
            user=self.user_a,
            title="Backend Python Resume",
            original_filename="backend_python.pdf",
            file_format=Resume.FORMAT_PDF,
            file_size=1024,
            storage_backend=Resume.STORAGE_LOCAL,
            storage_key="users/a/backend.pdf",
            processing_status=Resume.STATUS_COMPLETED,
        )
        self.resume_frontend = Resume.objects.create(
            user=self.user_a,
            title="Frontend React Resume",
            original_filename="frontend_react.pdf",
            file_format=Resume.FORMAT_PDF,
            file_size=1024,
            storage_backend=Resume.STORAGE_LOCAL,
            storage_key="users/a/frontend.pdf",
            processing_status=Resume.STATUS_COMPLETED,
        )
        self.resume_b = Resume.objects.create(
            user=self.user_b,
            title="Other User Resume",
            original_filename="other.pdf",
            file_format=Resume.FORMAT_PDF,
            file_size=1024,
            storage_backend=Resume.STORAGE_LOCAL,
            storage_key="users/b/other.pdf",
            processing_status=Resume.STATUS_COMPLETED,
        )

    def test_auth_ownership_honest_unknown_and_confirm_flow(self):
        state_url = reverse("portal-resume-state", args=[self.naukri_a.id])
        confirm_url = reverse("portal-resume-state-confirm", args=[self.naukri_a.id])

        self.assertEqual(self.client.get(state_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.post(confirm_url, {}, format="json").status_code, status.HTTP_403_FORBIDDEN)

        # User B cannot access User A's portal resume state
        self.client.force_authenticate(user=self.user_b)
        self.assertEqual(self.client.get(state_url).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.post(confirm_url, {"status": "unknown"}, format="json").status_code, status.HTTP_404_NOT_FOUND)

        # User A gets honest unknown for naukri (never claims known automatically)
        self.client.force_authenticate(user=self.user_a)
        res = self.client.get(state_url, {"recommended_resume_id": str(self.resume_backend.id)})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()
        self.assertEqual(data["status"], PortalResumeState.STATUS_UNKNOWN)
        self.assertEqual(data["source_method"], PortalResumeState.SOURCE_NOT_SUPPORTED)
        self.assertFalse(data["user_confirmed"])
        self.assertIn("Unverified", data["provenance_label"])
        self.assertTrue(data["comparison"]["requires_user_action"])
        self.assertEqual(data["comparison"]["comparison_result"], "unknown")
        self.assertIn("Unverified", data["comparison"]["provenance_label"])

        # Company portal reports not_applicable for per-application upload ATS
        comp_res = self.client.get(reverse("portal-resume-state", args=[self.company_a.id]))
        self.assertEqual(comp_res.status_code, status.HTTP_200_OK)
        self.assertEqual(comp_res.json()["status"], PortalResumeState.STATUS_NOT_APPLICABLE)

        # Reject linking another user's resume or passing forbidden secret keys
        bad_owner = self.client.post(
            confirm_url,
            {"status": "known", "matched_library_resume_id": str(self.resume_b.id)},
            format="json",
        )
        self.assertEqual(bad_owner.status_code, status.HTTP_400_BAD_REQUEST)
        bad_secret = self.client.post(
            confirm_url,
            {"status": "known", "detected_resume_name": "CV", "password": "secret"},
            format="json",
        )
        self.assertEqual(bad_secret.status_code, status.HTTP_400_BAD_REQUEST)

        # Confirm wrong resume -> mismatch
        mismatch_confirm = self.client.post(
            confirm_url,
            {
                "status": "known",
                "matched_library_resume_id": str(self.resume_frontend.id),
                "detected_resume_name": "Frontend React Resume",
            },
            format="json",
        )
        self.assertEqual(mismatch_confirm.status_code, status.HTTP_200_OK)
        comp_mismatch = compare_portal_resume_with_recommendation(self.naukri_a, self.resume_backend)
        self.assertEqual(comp_mismatch["comparison_result"], "mismatch")
        self.assertEqual(comp_mismatch["portal_resume_state"], PortalResumeState.STATUS_REQUIRES_USER_ACTION)
        self.assertTrue(comp_mismatch["requires_user_action"])

        # Confirm matching resume -> match
        match_confirm = self.client.post(
            confirm_url,
            {"status": "known", "matched_library_resume_id": str(self.resume_backend.id)},
            format="json",
        )
        self.assertEqual(match_confirm.status_code, status.HTTP_200_OK)
        self.assertTrue(match_confirm.json()["user_confirmed"])
        self.assertIsNotNone(match_confirm.json()["user_confirmed_at"])
        self.assertEqual(match_confirm.json()["source_method"], PortalResumeState.SOURCE_USER_CONFIRMED)
        self.assertIn("User-confirmed", match_confirm.json()["provenance_label"])
        comp_match = compare_portal_resume_with_recommendation(self.naukri_a, self.resume_backend)
        self.assertEqual(comp_match["comparison_result"], "match")
        self.assertFalse(comp_match["requires_user_action"])
        self.assertIn("User-confirmed", comp_match["explanation"])
        self.assertIn("User-confirmed", comp_match["provenance_label"])

        # Setting status explicitly to unknown leaves confirmation false
        unk = self.client.post(confirm_url, {"status": "unknown"}, format="json")
        self.assertEqual(unk.status_code, status.HTTP_200_OK)
        self.assertEqual(unk.json()["status"], PortalResumeState.STATUS_UNKNOWN)
        self.assertFalse(unk.json()["user_confirmed"])
        self.assertEqual(unk.json()["source_method"], PortalResumeState.SOURCE_NOT_SUPPORTED)

        # Clear confirmation -> returns cleanly to unknown
        cleared = self.client.post(confirm_url, {"clear_confirmation": True}, format="json")
        self.assertEqual(cleared.status_code, status.HTTP_200_OK)
        self.assertEqual(cleared.json()["status"], PortalResumeState.STATUS_UNKNOWN)
        self.assertFalse(cleared.json()["user_confirmed"])


class Phase12PortalHardeningTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="portal.p12@example.com",
            password="StrongPassword!1",
            is_email_verified=True,
        )
        self.client.force_authenticate(user=self.user)

    def test_portal_url_ssrf_cookie_expiry_domain_and_uuid_validation(self):
        # Non-public / hex / localhost portal_url must fail 400
        for bad_url in (
            "https://localhost/jobs",
            "https://169.254.169.254/latest",
            "https://0x7f000001/jobs",
        ):
            res = self.client.post(
                reverse("portal-list-create"),
                {"portal": "company_portal", "portal_url": bad_url},
                format="json",
            )
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST, bad_url)

        conn_res = self.client.post(reverse("portal-list-create"), {"portal": "naukri"}, format="json")
        self.assertIn(conn_res.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        naukri_id = conn_res.json()["id"]

        fernet_key = Fernet.generate_key().decode("utf-8")
        with override_settings(PORTAL_ENCRYPTION_KEY=fernet_key):
            # Cross-domain cookie rejected on naukri connection
            cross_domain = self.client.post(
                reverse("portal-session", args=[naukri_id]),
                {"cookies": [{"name": "sid", "value": "x", "domain": ".evil.com"}]},
                format="json",
            )
            self.assertEqual(cross_domain.status_code, status.HTTP_400_BAD_REQUEST)

            # Millisecond / overflow cookie expires rejected 400 cleanly
            for bad_exp in (1767225600000, 9999999999999999, "nan"):
                exp_res = self.client.post(
                    reverse("portal-session", args=[naukri_id]),
                    {"cookies": [{"name": "sid", "value": "x", "domain": ".naukri.com", "expires": bad_exp}]},
                    format="json",
                )
                self.assertEqual(exp_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Malformed non-UUID recommended_resume_id returns 400 instead of 500
        bad_uuid = self.client.get(reverse("portal-resume-state", args=[naukri_id]) + "?recommended_resume_id=not-a-uuid")
        self.assertEqual(bad_uuid.status_code, status.HTTP_400_BAD_REQUEST)
