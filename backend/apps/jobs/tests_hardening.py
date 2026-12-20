from datetime import timedelta
import io
import tempfile
import urllib.error
from pathlib import Path
from unittest.mock import patch

from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.ai.types import AITransientError
from apps.resumes.storage import LocalResumeStorage
from config.security import UnsafeURLError, validate_public_https_url_syntax

from .batch import build_batch_report, create_batch, execute_batch_item, get_daily_quota_status
from .discovery import STALE_DISCOVERY_SECONDS
from .execution import run_application_execution, start_application_execution
from .execution_auth import authorize_preparation_execution
from .execution_connectors import GreenhouseSubmissionConnector
from .models import (
    ApplicationBatch,
    ApplicationBatchItem,
    ApplicationExecution,
    ApplicationPreparation,
    DiscoveryRun,
)
from .network import canonicalize_url, resolve_application_destination
from .submission_verifier import sanitize_evidence_url, verify_submission_outcome
from .tests_execution import _prepare_ready_package
from .tests_preparation import _create_job, _create_resume, _create_verified_profile

User = get_user_model()


@override_settings(GEMINI_API_KEY="", GROQ_API_KEY="")
class Phase12HardeningRegressionTests(APITestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.storage_patch = override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name)
        self.storage_patch.enable()
        self.user = User.objects.create_user(
            email="p12.jobs@example.com",
            password="StrongPassword!1",
            is_email_verified=True,
        )
        _create_verified_profile(self.user)
        self.resume = _create_resume(
            self.user,
            title="Verified Resume",
            raw_text="Python Django PostgreSQL backend engineer",
            skills=["Python", "Django", "PostgreSQL"],
            is_preferred=True,
        )
        LocalResumeStorage(self.tmp_dir.name).save(
            self.resume.storage_key,
            b"%PDF-1.4\nVerified PDF content",
            "application/pdf",
        )
        self.client.force_authenticate(user=self.user)

    def tearDown(self):
        self.storage_patch.disable()
        self.tmp_dir.cleanup()

    def test_url_canonicalization_non_canonical_ipv4_and_redirect_resolution_limits(self):
        self.assertEqual(
            canonicalize_url("https://[2001:db8::1]:443/jobs/123?utm_source=test#sec"),
            "https://[2001:db8::1]/jobs/123",
        )
        for bad_url in (
            "https://0x7f000001/apply",
            "https://2130706433/apply",
            "https://0177.0.0.1/apply",
            "https://[::ffff:127.0.0.1]/apply",
        ):
            with self.assertRaises(UnsafeURLError):
                validate_public_https_url_syntax(bad_url)

        # Too many redirects raises UnsafeURLError cleanly rather than accepting unverified hops
        class _RedirectOpener:
            def __init__(self):
                self.count = 0

            def open(self, req, timeout=8):
                self.count += 1
                raise urllib.error.HTTPError(
                    req.full_url,
                    302,
                    "Found",
                    {"Location": f"https://boards.greenhouse.io/acme/jobs/{self.count}"},
                    io.BytesIO(b""),
                )

        with (
            patch(
                "apps.jobs.network._resolve_public_targets",
                side_effect=lambda u: (u, "boards.greenhouse.io", [("93.184.215.14", 2)]),
            ),
            patch("apps.jobs.network.urllib.request.build_opener", return_value=_RedirectOpener()),
        ):
            with self.assertRaises(UnsafeURLError):
                resolve_application_destination(
                    "https://example.org/listing",
                    "https://boards.greenhouse.io/acme/jobs/0",
                    source_key="remotive",
                    follow_redirects=True,
                )

        # 405 Method Not Allowed on HEAD falls back cleanly to GET range request
        class _OkGetResp:
            status = 200
            headers = {}

            def read(self, _n=-1):
                return b""

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class _MethodFallbackOpener:
            def open(self, req, timeout=8):
                if req.get_method() == "HEAD":
                    raise urllib.error.HTTPError(req.full_url, 405, "Method Not Allowed", {}, io.BytesIO(b""))
                return _OkGetResp()

        with (
            patch(
                "apps.jobs.network._resolve_public_targets",
                side_effect=lambda u: (u, "boards.greenhouse.io", [("93.184.215.14", 2)]),
            ),
            patch("apps.jobs.network.urllib.request.build_opener", return_value=_MethodFallbackOpener()),
        ):
            ok_out = resolve_application_destination(
                "https://example.org/listing",
                "https://boards.greenhouse.io/acme/jobs/final",
                source_key="remotive",
                follow_redirects=True,
            )
        self.assertEqual(ok_out["application_url"], "https://boards.greenhouse.io/acme/jobs/final")
        self.assertEqual(ok_out["destination_source"], "greenhouse")
        self.assertEqual(ok_out["destination_connector"], "company_portal")

    def test_submission_evidence_redacts_tokens_and_url_credentials_and_soft_timeout_marks_uncertain(self):
        cleaned = sanitize_evidence_url(
            "https://user:secretpass@boards.greenhouse.io/acme/thanks?access_token=tok123&code=abc&page=1"
        )
        self.assertNotIn("secretpass", cleaned)
        self.assertNotIn("tok123", cleaned)
        self.assertNotIn("code=abc", cleaned)
        self.assertIn("access_token=%5Bredacted%5D", cleaned)
        self.assertIn("code=%5Bredacted%5D", cleaned)
        self.assertIn("page=1", cleaned)

        verified = verify_submission_outcome(
            {
                "submit_clicked": True,
                "final_url": "https://user:secret@boards.greenhouse.io/acme/jobs/1/confirmation?token=secret99",
                "http_status": 200,
                "confirmation_signals": ["dom:Thank you for applying!"],
                "page_text_excerpt": "Authorization: Bearer supersecret_bearer_token Application submitted!",
            },
            connector="greenhouse",
        )
        self.assertEqual(verified["status"], ApplicationExecution.STATUS_CONFIRMED)
        self.assertNotIn("secret", verified["evidence"]["final_url"])
        self.assertNotIn("secret99", verified["evidence"]["final_url"])
        self.assertNotIn("supersecret_bearer_token", verified["evidence"]["redacted_snippet"])

        # SoftTimeLimitExceeded during live execution marks UNCERTAIN + retry_blocked=True and propagates
        job = _create_job(self.user, title="Senior Backend Engineer", company="TimeoutCo", location="Bengaluru")
        prep = _prepare_ready_package(self.user, job, resume=self.resume, storage_root=self.tmp_dir.name)
        ex = authorize_preparation_execution(prep)
        start_application_execution(prep)

        def _timeout_runner(_payload):
            raise SoftTimeLimitExceeded()

        with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
            with self.assertRaises(SoftTimeLimitExceeded):
                run_application_execution(str(ex.id), runner=_timeout_runner)

        ex.refresh_from_db()
        self.assertEqual(ex.status, ApplicationExecution.STATUS_UNCERTAIN)
        self.assertTrue(ex.retry_blocked)
        self.assertEqual(ex.failure_category, "worker_timeout_or_abort")

    def test_batch_stale_discovery_quota_release_concurrency_no_dangling_auth_readonly_report_and_delete(self):
        # Stale pending DiscoveryRun older than STALE_DISCOVERY_SECONDS no longer blocks create_batch
        stale_run = DiscoveryRun.objects.create(user=self.user, status=DiscoveryRun.STATUS_RUNNING)
        DiscoveryRun.objects.filter(pk=stale_run.pk).update(
            updated_at=timezone.now() - timedelta(seconds=STALE_DISCOVERY_SECONDS + 30)
        )
        batch = create_batch(self.user, sources=["remotive"])
        self.assertIsNotNone(batch)

        job = _create_job(self.user, title="Senior Backend Engineer", company="QuotaCo", location="Pune")
        prep = _prepare_ready_package(self.user, job, resume=self.resume, storage_root=self.tmp_dir.name)
        item = ApplicationBatchItem.objects.create(
            batch=batch,
            user=self.user,
            canonical_job=job,
            eligibility_status="eligible",
            suitability_score=85.0,
            priority_category="high",
            state=ApplicationBatchItem.STATE_EVALUATED,
            stage_bucket=ApplicationBatchItem.BUCKET_STAGE_1,
        )

        # Pre-submit failure inside execute_batch_item releases daily quota cleanly
        def _pre_submit_fail(_payload):
            return {
                "submit_clicked": False,
                "execution_stage": "pre_submit",
                "error_category": "form_validation_error",
                "error_message": "Missing external required field.",
            }

        with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
            updated_item, outcome = execute_batch_item(
                batch,
                item,
                allow_auto_authorize=True,
                runner=_pre_submit_fail,
            )
        self.assertEqual(outcome, "executed")
        self.assertEqual(updated_item.state, ApplicationBatchItem.STATE_FAILED)
        self.assertFalse(updated_item.daily_quota_reserved)
        self.assertEqual(get_daily_quota_status(self.user)["used_today"], 0)

        # Concurrency limit reached does NOT leave dangling auto-authorization created
        job2 = _create_job(self.user, title="Lead Platform Engineer", company="ConcCo", location="Pune")
        prep2 = _prepare_ready_package(self.user, job2, resume=self.resume, storage_root=self.tmp_dir.name)
        busy_ex = updated_item.execution
        ApplicationExecution.objects.filter(pk=busy_ex.pk).update(
            status=ApplicationExecution.STATUS_EXECUTING,
            execution_stage="browser_running",
            started_at=timezone.now(),
        )
        batch2 = ApplicationBatch.objects.create(
            user=self.user,
            status=ApplicationBatch.STATUS_EXECUTING_STAGE_1,
            rules_snapshot={
                **(batch.rules_snapshot or {}),
                "max_concurrent_executions": 1,
                "max_applications_per_day": 5,
                "require_user_authorization": False,
            },
        )
        item2 = ApplicationBatchItem.objects.create(
            batch=batch2,
            user=self.user,
            canonical_job=job2,
            eligibility_status="eligible",
            suitability_score=85.0,
            priority_category="high",
            state=ApplicationBatchItem.STATE_EVALUATED,
            stage_bucket=ApplicationBatchItem.BUCKET_STAGE_1,
        )
        _item2_out, conc_outcome = execute_batch_item(batch2, item2, allow_auto_authorize=True)
        self.assertEqual(conc_outcome, "concurrency_limit_reached")
        self.assertFalse(ApplicationExecution.objects.filter(preparation=prep2, is_authorized=True).exists())
        ApplicationExecution.objects.filter(pk=busy_ex.pk).update(status=ApplicationExecution.STATUS_FAILED)

        # build_batch_report is read-only on ApplicationPreparation.readiness_checklist
        original_checklist = list(prep2.readiness_checklist or [])
        ApplicationPreparation.objects.filter(pk=prep2.pk).update(readiness_checklist=[{"marker": "untouched"}])
        build_batch_report(batch2)
        prep2.refresh_from_db()
        self.assertEqual(prep2.readiness_checklist, [{"marker": "untouched"}])
        ApplicationPreparation.objects.filter(pk=prep2.pk).update(readiness_checklist=original_checklist)

        # Batch delete succeeds cleanly when no active or protected execution exists
        ApplicationBatch.objects.filter(pk=batch.pk).update(status=ApplicationBatch.STATUS_STAGE_2_READY)
        del_res = self.client.delete(reverse("batch-detail", args=[batch.id]))
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(ApplicationBatch.objects.filter(pk=batch.pk).exists())

    def test_preparation_new_question_ai_failure_and_frontend_url_sanitization(self):
        job = _create_job(self.user, title="Senior Backend Engineer", company="PrepCo", location="Bengaluru")
        prep = _prepare_ready_package(self.user, job, resume=self.resume, storage_root=self.tmp_dir.name)

        with patch("apps.jobs.preparation_views.generate_answer_payload", side_effect=AITransientError("timeout")):
            res = self.client.patch(
                f"/api/application-preparations/{prep.id}/",
                {"new_question": {"question_text": "Why do you want to join?", "use_ai": True}},
                format="json",
            )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        # Verify shared JS URL helpers and safe next= handling on auth page
        js_root = Path(settings.PROJECT_ROOT) / "frontend" / "static" / "js"
        app_js = (js_root / "app.js").read_text(encoding="utf-8")
        auth_js = (js_root / "auth.js").read_text(encoding="utf-8")
        self.assertIn("safeExternalUrl", app_js)
        self.assertIn("safeNextUrl", auth_js)
        self.assertIn('next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/\\\\")', auth_js)

        login_page = self.client.get("/login/?next=//evil.example")
        self.assertEqual(login_page.status_code, status.HTTP_200_OK)
