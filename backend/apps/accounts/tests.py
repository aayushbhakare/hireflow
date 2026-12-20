import re
import smtplib
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from .models import EmailOTP

User = get_user_model()


def _extract_otp(message) -> str:
    match = re.search(r"\b(\d{6})\b", message.body)
    assert match is not None, f"OTP not found in email body: {message.body}"
    return match.group(1)


class AccountsAuthTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.register_url = reverse("auth-register")
        self.verify_url = reverse("auth-verify-email")
        self.resend_url = reverse("auth-resend-verification")
        self.login_url = reverse("auth-login")
        self.logout_url = reverse("auth-logout")
        self.reset_request_url = reverse("auth-password-reset-request")
        self.reset_confirm_url = reverse("auth-password-reset-confirm")
        self.me_url = reverse("auth-me")
        self.csrf_url = reverse("auth-csrf")

    def tearDown(self):
        cache.clear()

    def _register_and_verify(self, email="user@example.com", password="StrongPass123!"):
        res = self.client.post(self.register_url, {"email": email, "password": password}, format="json")
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        code = _extract_otp(mail.outbox[-1])
        verify_res = self.client.post(self.verify_url, {"email": email, "otp": code}, format="json")
        self.assertEqual(verify_res.status_code, status.HTTP_200_OK)
        return User.objects.get(email=email.lower())

    def test_test_runner_uses_in_memory_email_backend(self):
        self.assertEqual(settings.EMAIL_BACKEND, "django.core.mail.backends.locmem.EmailBackend")

    def test_registration_success_hashes_password_and_otp(self):
        res = self.client.post(
            self.register_url,
            {"email": "  Alice@Example.com ", "password": "StrongPassword!99"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        user = User.objects.get(email="alice@example.com")
        self.assertFalse(user.is_email_verified)
        self.assertTrue(user.check_password("StrongPassword!99"))
        self.assertNotEqual(user.password, "StrongPassword!99")

        self.assertEqual(len(mail.outbox), 1)
        code = _extract_otp(mail.outbox[0])
        otp_obj = EmailOTP.objects.get(user=user, purpose=EmailOTP.PURPOSE_EMAIL_VERIFICATION)
        self.assertNotEqual(otp_obj.code_hash, code)
        self.assertTrue(otp_obj.matches(code))

    def test_registration_validation_and_duplicate_email(self):
        bad_pw = self.client.post(
            self.register_url,
            {"email": "alice@example.com", "password": "123"},
            format="json",
        )
        self.assertEqual(bad_pw.status_code, status.HTTP_400_BAD_REQUEST)

        overlong_email = f"{'a' * 64}@{'b' * 63}.{'c' * 63}.{'d' * 59}.com"
        self.assertGreater(len(overlong_email), 254)
        too_long = self.client.post(
            self.register_url,
            {"email": overlong_email, "password": "StrongPassword!99"},
            format="json",
        )
        self.assertEqual(too_long.status_code, status.HTTP_400_BAD_REQUEST)

        self._register_and_verify("alice@example.com", "StrongPassword!99")
        dup = self.client.post(
            self.register_url,
            {"email": "ALICE@EXAMPLE.COM", "password": "AnotherStrongPass!99"},
            format="json",
        )
        self.assertEqual(dup.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", dup.json())

    def test_otp_expiry_invalid_attempts_and_reuse_rejected(self):
        self.client.post(
            self.register_url,
            {"email": "bob@example.com", "password": "StrongPassword!99"},
            format="json",
        )
        user = User.objects.get(email="bob@example.com")
        valid_code = _extract_otp(mail.outbox[-1])
        wrong_code = "000000" if valid_code != "000000" else "999999"

        for _ in range(5):
            res = self.client.post(self.verify_url, {"email": "bob@example.com", "otp": wrong_code}, format="json")
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        otp_obj = EmailOTP.objects.get(user=user)
        self.assertEqual(otp_obj.attempts, 5)
        self.assertIsNotNone(otp_obj.consumed_at)

        locked_res = self.client.post(self.verify_url, {"email": "bob@example.com", "otp": valid_code}, format="json")
        self.assertEqual(locked_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Backdate cooldown to issue a new OTP and verify expiry behavior.
        otp_obj.created_at = timezone.now() - timedelta(minutes=2)
        otp_obj.save(update_fields=["created_at"])

        resend_res = self.client.post(self.resend_url, {"email": "bob@example.com"}, format="json")
        self.assertEqual(resend_res.status_code, status.HTTP_200_OK)
        fresh_code = _extract_otp(mail.outbox[-1])
        fresh_otp = EmailOTP.objects.filter(user=user, consumed_at__isnull=True).latest("created_at")
        fresh_otp.expires_at = timezone.now() - timedelta(seconds=1)
        fresh_otp.save(update_fields=["expires_at"])

        expired_res = self.client.post(self.verify_url, {"email": "bob@example.com", "otp": fresh_code}, format="json")
        self.assertEqual(expired_res.status_code, status.HTTP_400_BAD_REQUEST)

        fresh_otp.created_at = timezone.now() - timedelta(minutes=2)
        fresh_otp.save(update_fields=["created_at"])
        self.client.post(self.resend_url, {"email": "bob@example.com"}, format="json")
        final_code = _extract_otp(mail.outbox[-1])

        ok_res = self.client.post(self.verify_url, {"email": "bob@example.com", "otp": final_code}, format="json")
        self.assertEqual(ok_res.status_code, status.HTTP_200_OK)

        reuse_res = self.client.post(self.verify_url, {"email": "bob@example.com", "otp": final_code}, format="json")
        self.assertEqual(reuse_res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_otp_resend_cooldown_and_hourly_limit(self):
        self.client.post(
            self.register_url,
            {"email": "limit@example.com", "password": "StrongPassword!99"},
            format="json",
        )
        too_soon = self.client.post(self.resend_url, {"email": "limit@example.com"}, format="json")
        self.assertEqual(too_soon.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

        user = User.objects.get(email="limit@example.com")
        for idx in range(4):
            EmailOTP.objects.filter(user=user).update(created_at=timezone.now() - timedelta(minutes=2))
            res = self.client.post(self.resend_url, {"email": "limit@example.com"}, format="json")
            self.assertEqual(res.status_code, status.HTTP_200_OK, msg=f"step={idx}")

        EmailOTP.objects.filter(user=user).order_by("-created_at").update(
            created_at=timezone.now() - timedelta(minutes=2)
        )
        hourly_blocked = self.client.post(self.resend_url, {"email": "limit@example.com"}, format="json")
        self.assertEqual(hourly_blocked.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_login_requires_verified_email_and_valid_password(self):
        self.client.post(
            self.register_url,
            {"email": "verify@example.com", "password": "StrongPassword!99"},
            format="json",
        )
        unverified = self.client.post(
            self.login_url,
            {"email": "verify@example.com", "password": "StrongPassword!99"},
            format="json",
        )
        self.assertEqual(unverified.status_code, status.HTTP_403_FORBIDDEN)

        wrong_pw = self.client.post(
            self.login_url,
            {"email": "verify@example.com", "password": "WrongPassword!99"},
            format="json",
        )
        self.assertEqual(wrong_pw.status_code, status.HTTP_401_UNAUTHORIZED)

        code = _extract_otp(mail.outbox[-1])
        self.client.post(self.verify_url, {"email": "verify@example.com", "otp": code}, format="json")

        ok_login = self.client.post(
            self.login_url,
            {"email": "VERIFY@example.com", "password": "StrongPassword!99"},
            format="json",
        )
        self.assertEqual(ok_login.status_code, status.HTTP_200_OK)
        self.assertEqual(ok_login.json()["user"]["email"], "verify@example.com")

        me_res = self.client.get(self.me_url)
        self.assertEqual(me_res.status_code, status.HTTP_200_OK)
        self.assertEqual(me_res.json()["email"], "verify@example.com")

    def test_csrf_enforced_and_logout_destroys_session(self):
        self._register_and_verify("csrf@example.com", "StrongPassword!99")

        csrf_client = APIClient(enforce_csrf_checks=True)
        no_csrf_login = csrf_client.post(
            self.login_url,
            {"email": "csrf@example.com", "password": "StrongPassword!99"},
            format="json",
        )
        self.assertEqual(no_csrf_login.status_code, status.HTTP_403_FORBIDDEN)

        csrf_client.get(self.csrf_url)
        csrf_token = csrf_client.cookies[settings.CSRF_COOKIE_NAME].value

        login_res = csrf_client.post(
            self.login_url,
            {"email": "csrf@example.com", "password": "StrongPassword!99"},
            format="json",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(login_res.status_code, status.HTTP_200_OK)

        # Rotate CSRF token after login (Django cycles CSRF token on login).
        csrf_token = csrf_client.cookies[settings.CSRF_COOKIE_NAME].value

        no_csrf_logout = csrf_client.post(self.logout_url)
        self.assertEqual(no_csrf_logout.status_code, status.HTTP_403_FORBIDDEN)

        ok_logout = csrf_client.post(self.logout_url, HTTP_X_CSRFTOKEN=csrf_token)
        self.assertEqual(ok_logout.status_code, status.HTTP_200_OK)

        me_after_logout = csrf_client.get(self.me_url)
        self.assertEqual(me_after_logout.status_code, status.HTTP_403_FORBIDDEN)

    def test_password_reset_flow_and_session_invalidation(self):
        self._register_and_verify("reset@example.com", "OldStrongPass!99")
        self.client.post(
            self.login_url,
            {"email": "reset@example.com", "password": "OldStrongPass!99"},
            format="json",
        )
        self.assertEqual(self.client.get(self.me_url).status_code, status.HTTP_200_OK)

        unknown_req = self.client.post(
            self.reset_request_url,
            {"email": "nobody@example.com"},
            format="json",
        )
        self.assertEqual(unknown_req.status_code, status.HTTP_200_OK)

        req_res = self.client.post(self.reset_request_url, {"email": "reset@example.com"}, format="json")
        self.assertEqual(req_res.status_code, status.HTTP_200_OK)
        reset_code = _extract_otp(mail.outbox[-1])

        weak_pw = self.client.post(
            self.reset_confirm_url,
            {"email": "reset@example.com", "otp": reset_code, "new_password": "password123"},
            format="json",
        )
        self.assertEqual(weak_pw.status_code, status.HTTP_400_BAD_REQUEST)

        # Valid reset succeeds after weak password rejection because OTP was not consumed.
        confirm_res = self.client.post(
            self.reset_confirm_url,
            {"email": "reset@example.com", "otp": reset_code, "new_password": "BrandNewPass!2026"},
            format="json",
        )
        self.assertEqual(confirm_res.status_code, status.HTTP_200_OK)

        # Existing session is invalidated when password changes.
        self.assertEqual(self.client.get(self.me_url).status_code, status.HTTP_403_FORBIDDEN)

        old_login = self.client.post(
            self.login_url,
            {"email": "reset@example.com", "password": "OldStrongPass!99"},
            format="json",
        )
        self.assertEqual(old_login.status_code, status.HTTP_401_UNAUTHORIZED)

        new_login = self.client.post(
            self.login_url,
            {"email": "reset@example.com", "password": "BrandNewPass!2026"},
            format="json",
        )
        self.assertEqual(new_login.status_code, status.HTTP_200_OK)

    def test_unauthorized_access_blocked(self):
        self.assertEqual(self.client.get(self.me_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.post(self.logout_url).status_code, status.HTTP_403_FORBIDDEN)

    def test_smtp_delivery_failure_rolls_back_registration_without_logging_secrets(self):
        with (
            self.assertLogs("apps.accounts.otp", level="ERROR") as captured,
            patch("apps.accounts.otp.send_mail", side_effect=smtplib.SMTPException("smtp down")),
        ):
            res = self.client.post(
                self.register_url,
                {"email": "fail@example.com", "password": "SecretPassword!99"},
                format="json",
            )
        self.assertEqual(res.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertFalse(User.objects.filter(email="fail@example.com").exists())
        log_output = "\n".join(captured.output)
        self.assertNotIn("SecretPassword!99", log_output)

    @override_settings(OTP_RESEND_COOLDOWN_SECONDS=0)
    def test_login_rate_limit(self):
        self._register_and_verify("throttle@example.com", "StrongPass!99")
        for _ in range(10):
            res = self.client.post(
                self.login_url,
                {"email": "throttle@example.com", "password": "WrongPassword!99"},
                format="json",
            )
            self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)
        blocked = self.client.post(
            self.login_url,
            {"email": "throttle@example.com", "password": "StrongPass!99"},
            format="json",
        )
        self.assertEqual(blocked.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_password_whitespace_preserved_across_auth_flows(self):
        spaced_password = "  SpacedPass!2026  "
        user = self._register_and_verify("spaces@example.com", spaced_password)
        self.assertTrue(user.check_password(spaced_password))
        self.assertFalse(user.check_password(spaced_password.strip()))

        trimmed_login = self.client.post(
            self.login_url,
            {"email": "spaces@example.com", "password": spaced_password.strip()},
            format="json",
        )
        self.assertEqual(trimmed_login.status_code, status.HTTP_401_UNAUTHORIZED)

        spaced_login = self.client.post(
            self.login_url,
            {"email": "spaces@example.com", "password": spaced_password},
            format="json",
        )
        self.assertEqual(spaced_login.status_code, status.HTTP_200_OK)

    def test_verify_email_rolls_back_otp_consumption_if_user_save_fails(self):
        self.client.post(
            self.register_url,
            {"email": "atomic@example.com", "password": "StrongPassword!99"},
            format="json",
        )
        user = User.objects.get(email="atomic@example.com")
        code = _extract_otp(mail.outbox[-1])

        with patch.object(User, "save", side_effect=RuntimeError("save failed")):
            with self.assertRaises(RuntimeError):
                self.client.post(self.verify_url, {"email": "atomic@example.com", "otp": code}, format="json")

        user.refresh_from_db()
        self.assertFalse(user.is_email_verified)
        otp_obj = EmailOTP.objects.get(user=user)
        self.assertIsNone(otp_obj.consumed_at)

        retry = self.client.post(self.verify_url, {"email": "atomic@example.com", "otp": code}, format="json")
        self.assertEqual(retry.status_code, status.HTTP_200_OK)


class Phase12AccountHardeningTests(APITestCase):
    def setUp(self):
        cache.clear()

    def test_spoofed_xff_does_not_bypass_throttle_when_num_proxies_zero(self):
        rate_override = {
            **settings.REST_FRAMEWORK,
            "NUM_PROXIES": 0,
        }
        with override_settings(REST_FRAMEWORK=rate_override):
            for idx in range(10):
                res = self.client.post(
                    reverse("auth-register"),
                    {"email": f"p12.xff{idx}@example.com", "password": "StrongPassword!99"},
                    format="json",
                    REMOTE_ADDR="127.0.0.1",
                    HTTP_X_FORWARDED_FOR=f"198.51.100.{idx + 1}",
                )
                self.assertEqual(res.status_code, status.HTTP_201_CREATED)
            blocked = self.client.post(
                reverse("auth-register"),
                {"email": "p12.xff.blocked@example.com", "password": "StrongPassword!99"},
                format="json",
                REMOTE_ADDR="127.0.0.1",
                HTTP_X_FORWARDED_FOR="198.51.100.99",
            )
        self.assertEqual(blocked.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_uniform_otp_errors_and_reset_password_validation_and_integrity_error(self):
        self.client.post(
            reverse("auth-register"),
            {"email": "p12.otp@example.com", "password": "StrongPassword!99"},
            format="json",
        )
        # Missing account vs invalid code vs locked code all return identical message
        missing_res = self.client.post(
            reverse("auth-verify-email"),
            {"email": "p12.missing@example.com", "otp": "000000"},
            format="json",
        )
        wrong_res = self.client.post(
            reverse("auth-verify-email"),
            {"email": "p12.otp@example.com", "otp": "000000"},
            format="json",
        )
        self.assertEqual(missing_res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(wrong_res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(missing_res.json(), wrong_res.json())

        # Weak password checked consistently even when account does not exist
        weak_reset = self.client.post(
            reverse("auth-password-reset-confirm"),
            {"email": "p12.missing@example.com", "otp": "123456", "new_password": "123"},
            format="json",
        )
        self.assertEqual(weak_reset.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("new_password", weak_reset.json())

        # IntegrityError race during registration returns clean 400 rather than 500
        from django.db import IntegrityError

        with patch("apps.accounts.views.User.objects.create_user", side_effect=IntegrityError("dup key")):
            dup_res = self.client.post(
                reverse("auth-register"),
                {"email": "p12.race@example.com", "password": "StrongPassword!99"},
                format="json",
            )
        self.assertEqual(dup_res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", dup_res.json())
