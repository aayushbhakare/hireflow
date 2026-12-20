from datetime import timedelta
import tempfile
from unittest.mock import patch

from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.ai.types import AIResponse
from apps.portals.crypto import encrypt_session_payload
from apps.portals.models import PortalConnection
from apps.portals.resume_state import confirm_portal_resume_state
from apps.resumes.models import Resume

from .execution import (
    recover_execution_abort,
    resolve_uncertain_execution,
    run_application_execution,
    start_application_execution,
)
from .execution_auth import (
    ExecutionPreconditionError,
    authorize_preparation_execution,
    cleanup_expired_application_executions,
    compute_execution_payload_hash,
    recover_stale_application_executions,
)
from .execution_connectors import (
    CompanyPortalSubmissionConnector,
    GreenhouseSubmissionConnector,
    LeverSubmissionConnector,
    UnsupportedSubmissionConnector,
    get_submission_connector,
    run_browser_worker_subprocess,
)
from .execution_mapping import build_execution_form_bundle, interpret_unfamiliar_labels
from .evaluation import request_job_evaluation, run_job_evaluation
from .models import ApplicationExecution, ApplicationPreparation, CanonicalJob, JobEvaluation, TailoredResume
from .preparation import request_application_preparation, run_application_preparation
from .resume_tailoring import approve_tailored_resume, run_resume_tailoring, update_tailored_resume_proposal
from .submission_verifier import extract_confirmation_reference, sanitize_evidence_text, verify_submission_outcome
from .tasks import cleanup_expired_executions_task, execute_application_task
from .tests_preparation import _create_job, _create_resume, _create_verified_profile

User = get_user_model()


def _prepare_ready_package(user, job, *, resume: Resume, storage_root: str | None = None, approve_sensitive: bool = True):
    if storage_root:
        from apps.resumes.storage import LocalResumeStorage

        LocalResumeStorage(storage_root).save(
            resume.storage_key,
            b"%PDF-1.4\nVerified test resume PDF bytes",
            "application/pdf",
        )
    ev, _ = request_job_evaluation(user=user, job=job)
    run_job_evaluation(ev)
    prep, _ = request_application_preparation(user=user, job=job)
    prep = run_application_preparation(prep, use_ai_answers=False)

    for m in prep.field_mappings.all():
        if m.is_sensitive:
            if m.is_required and approve_sensitive:
                m.display_value = "Authorized / Explicit"
                m.is_approved = True
                m.save(update_fields=["display_value", "is_approved", "updated_at"])
        elif m.requires_user_approval and (m.display_value or "").strip():
            m.is_approved = True
            m.save(update_fields=["is_approved", "updated_at"])

    for ans in prep.answers.all():
        ans.edited_answer = ans.effective_answer or "Confirmed verified answer."
        ans.is_approved = True
        ans.save(update_fields=["edited_answer", "is_approved", "updated_at"])

    prep, _ = request_application_preparation(user=user, job=job, refresh=False)
    prep = run_application_preparation(prep, use_ai_answers=False)
    return prep


@override_settings(GEMINI_API_KEY="", GROQ_API_KEY="")
class Phase10ExecutionReadinessAndAuthTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.user = User.objects.create_user(email="exec@example.com", password="StrongPassword!1", is_email_verified=True)
        self.other = User.objects.create_user(email="exec.other@example.com", password="StrongPassword!1", is_email_verified=True)
        _create_verified_profile(self.user)
        self.resume = _create_resume(
            self.user,
            title="Senior Python Resume",
            raw_text="Aayush Engineer Python Django PostgreSQL FinScale Corp B.Tech Computer Science",
            skills=["Python", "Django", "PostgreSQL"],
            experience=[{"role_title": "Senior Backend Developer", "company": "FinScale Corp"}],
            is_preferred=True,
        )
        self.job = _create_job(self.user, title="Senior Python Backend Engineer")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_ready_vs_blocked_readiness_gates_and_hash_invalidation(self):
        with override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name):
            prep = _prepare_ready_package(self.user, self.job, resume=self.resume, storage_root=self.tmp_dir.name)
            self.assertEqual(prep.status, ApplicationPreparation.STATUS_READY)

            # Cannot start without authorization
            with self.assertRaises(ExecutionPreconditionError) as ctx_unauth:
                start_application_execution(prep)
            self.assertEqual(ctx_unauth.exception.code, "authorization_required")

            # Authorize with wrong hash -> rejected
            with self.assertRaises(ExecutionPreconditionError) as ctx_hash:
                authorize_preparation_execution(prep, expected_content_hash="deadbeef", sensitive_acknowledged=True)
            self.assertEqual(ctx_hash.exception.code, "content_hash_mismatch")

            # Authorize with valid exact hash -> succeeds
            h1 = compute_execution_payload_hash(prep)
            ex = authorize_preparation_execution(prep, expected_content_hash=h1, sensitive_acknowledged=True)
            self.assertTrue(ex.is_authorized)
            self.assertEqual(ex.authorized_payload_hash, h1)

            # Mutate an approved answer after authorization -> automatically invalidates authorization!
            ans = prep.answers.first()
            ans.edited_answer = "Changed answer text after approval."
            ans.save(update_fields=["edited_answer", "updated_at"])
            ex.refresh_from_db()
            self.assertFalse(ex.is_authorized)
            self.assertEqual(ex.authorized_payload_hash, "")

            with self.assertRaises(ExecutionPreconditionError) as ctx_inv:
                start_application_execution(prep)
            self.assertEqual(ctx_inv.exception.code, "authorization_invalidated")

            # Also verify sensitive acknowledgment gate when job requests visa_sponsorship
            sens_job = _create_job(
                self.user,
                title="Staff Python Engineer",
                location="Bengaluru",
                description="Looking for Python Django PostgreSQL engineer with 2+ years and B.Tech. Visa sponsorship required.",
            )
            sens_prep = _prepare_ready_package(
                self.user, sens_job, resume=self.resume, storage_root=self.tmp_dir.name, approve_sensitive=True
            )
            with self.assertRaises(ExecutionPreconditionError) as ctx_sens:
                authorize_preparation_execution(sens_prep, sensitive_acknowledged=False)
            self.assertEqual(ctx_sens.exception.code, "sensitive_acknowledgment_required")

            ex_sens = authorize_preparation_execution(sens_prep, sensitive_acknowledged=True)
            self.assertTrue(ex_sens.sensitive_acknowledged)

    def test_ineligible_unknown_stale_expired_missing_file_and_tailored_invalidation(self):
        with override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name):
            # 1. Ineligible job blocked
            inelig_job = _create_job(self.user, title="Principal Engineer", min_exp=12.0, location="Pune")
            ev_in, _ = request_job_evaluation(user=self.user, job=inelig_job)
            run_job_evaluation(ev_in)
            prep_in, _ = request_application_preparation(user=self.user, job=inelig_job)
            prep_in = run_application_preparation(prep_in, use_ai_answers=False)
            with self.assertRaises(ExecutionPreconditionError) as ctx_in:
                authorize_preparation_execution(prep_in)
            self.assertEqual(ctx_in.exception.code, "ineligible_job")

            # 2. Unknown eligibility blocked
            unk_job = _create_job(
                self.user,
                title="Clearance Engineer",
                location="Delhi",
                description="Must hold mandatory active government security clearance and 2+ years Python.",
            )
            unk_job.analysis.structured_data["other_requirements"]["additional_conditions"] = [
                {"text": "Active government security clearance required", "classification": "mandatory", "evidence": "government security clearance"}
            ]
            unk_job.analysis.save(update_fields=["structured_data"])
            ev_unk, _ = request_job_evaluation(user=self.user, job=unk_job)
            ev_unk = run_job_evaluation(ev_unk)
            self.assertEqual(ev_unk.eligibility_status, JobEvaluation.ELIGIBILITY_UNKNOWN)
            prep_unk, _ = request_application_preparation(user=self.user, job=unk_job)
            prep_unk = run_application_preparation(prep_unk, use_ai_answers=False)
            with self.assertRaises(ExecutionPreconditionError) as ctx_unk:
                authorize_preparation_execution(prep_unk)
            self.assertEqual(ctx_unk.exception.code, "ineligible_job")

            # 3. Expired deadline + stale preparation blocked
            prep = _prepare_ready_package(self.user, self.job, resume=self.resume, storage_root=self.tmp_dir.name)
            self.job.application_deadline = timezone.now() - timedelta(days=1)
            self.job.save(update_fields=["application_deadline"])
            with self.assertRaises(ExecutionPreconditionError) as ctx_exp:
                authorize_preparation_execution(prep)
            self.assertEqual(ctx_exp.exception.code, "job_expired")
            self.job.application_deadline = None
            self.job.save(update_fields=["application_deadline"])

            ApplicationPreparation.objects.filter(pk=prep.pk).update(status=ApplicationPreparation.STATUS_STALE)
            prep.refresh_from_db()
            with self.assertRaises(ExecutionPreconditionError) as ctx_stale:
                authorize_preparation_execution(prep)
            self.assertEqual(ctx_stale.exception.code, "stale_preparation")
            prep = run_application_preparation(prep, use_ai_answers=False)

            # 4. Tailored resume edited after approval invalidates authorization & readiness
            tailored = TailoredResume.objects.create(
                user=self.user, canonical_job=self.job, source_resume=self.resume, version_number=1
            )
            tailored = run_resume_tailoring(tailored, use_ai=False)
            tailored = approve_tailored_resume(tailored)
            prep.tailored_resume = tailored
            prep.use_tailored_resume = True
            prep.save(update_fields=["tailored_resume", "use_tailored_resume", "updated_at"])
            prep = run_application_preparation(prep, use_ai_answers=False)
            ex = authorize_preparation_execution(prep, sensitive_acknowledged=True)
            start_application_execution(prep)

            # Edit tailored resume right before worker runs -> must block!
            update_tailored_resume_proposal(
                tailored,
                proposed_sections={**tailored.proposed_sections, "summary": "Edited summary breaking approval"},
            )
            finished = run_application_execution(str(ex.id), runner=lambda p: {"submit_clicked": True})
            self.assertEqual(finished.status, ApplicationExecution.STATUS_PENDING_APPROVAL)
            self.assertFalse(finished.is_authorized)
            self.assertEqual(finished.failure_category, "preparation_not_ready")

            # 5. Missing resume file on disk refuses execution safely
            missing_job = _create_job(self.user, title="No Disk File Job", location="Chennai")
            missing_prep = _prepare_ready_package(
                self.user, missing_job, resume=self.resume, storage_root=None
            )
            from apps.resumes.storage import LocalResumeStorage

            LocalResumeStorage(self.tmp_dir.name).delete(self.resume.storage_key)
            authorize_preparation_execution(missing_prep)
            with self.assertRaises(ExecutionPreconditionError) as ctx_file:
                start_application_execution(missing_prep)
            self.assertEqual(ctx_file.exception.code, "missing_resume_file")


@override_settings(GEMINI_API_KEY="", GROQ_API_KEY="")
class Phase10ConnectorVerificationAndAPITests(APITestCase):
    def setUp(self):
        cache.clear()
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.user = User.objects.create_user(email="submitter@example.com", password="StrongPassword!1", is_email_verified=True)
        self.other = User.objects.create_user(email="intruder@example.com", password="StrongPassword!1", is_email_verified=True)
        _create_verified_profile(self.user)
        self.resume = _create_resume(
            self.user,
            title="Primary Backend CV",
            raw_text="Aayush Engineer Python Django PostgreSQL FinScale Corp B.Tech Computer Science",
            skills=["Python", "Django", "PostgreSQL"],
            experience=[{"role_title": "Senior Backend Developer", "company": "FinScale Corp"}],
            is_preferred=True,
        )
        self.gh_job = _create_job(
            self.user,
            title="Senior Python Engineer",
            primary_source="naukri",
            destination_type=CanonicalJob.DEST_EXTERNAL_ATS,
            destination_source="greenhouse",
            destination_connector="company_portal",
            location="Bengaluru",
        )

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_destination_routing_independence_from_discovery_source(self):
        # Discovered on Naukri -> redirects to Greenhouse -> uses Greenhouse connector, ignores expired Naukri!
        PortalConnection.objects.create(
            user=self.user,
            portal="naukri",
            status=PortalConnection.STATUS_EXPIRED,
            encrypted_session_data=encrypt_session_payload({"cookies": [{"name": "n", "value": "v", "domain": "naukri.com"}]}),
        )
        conn = get_submission_connector(self.gh_job)
        self.assertIsInstance(conn, GreenhouseSubmissionConnector)

        lever_job = _create_job(
            self.user,
            title="Lever Backend",
            destination_source="lever",
            location="Remote",
        )
        lever_job.application_url = "https://jobs.lever.co/acme/123456/apply"
        lever_job.save(update_fields=["application_url"])
        self.assertIsInstance(get_submission_connector(lever_job), LeverSubmissionConnector)

        career_job = _create_job(
            self.user,
            title="Custom Career Role",
            destination_type=CanonicalJob.DEST_EMPLOYER_CAREER,
            destination_source="careers.example.com",
            destination_connector="company_portal",
            location="Mumbai",
        )
        career_job.application_url = "https://careers.example.com/jobs/12"
        career_job.save(update_fields=["application_url"])
        with patch("apps.jobs.execution_auth.validate_public_https_url", return_value=career_job.application_url):
            self.assertIsInstance(get_submission_connector(career_job), CompanyPortalSubmissionConnector)

        for unsupported_portal in ("linkedin", "indeed", "wellfound", "instahyre", "naukri"):
            unsup_job = _create_job(
                self.user,
                title=f"Native {unsupported_portal} Role",
                primary_source=unsupported_portal,
                destination_type=CanonicalJob.DEST_SAME_PORTAL,
                destination_source=unsupported_portal,
                destination_connector=unsupported_portal,
                location="Pune",
            )
            unsup_job.application_url = f"https://www.{unsupported_portal}.com/jobs/999"
            unsup_job.save(update_fields=["application_url"])
            self.assertIsInstance(get_submission_connector(unsup_job), UnsupportedSubmissionConnector)

    def test_submission_verifier_never_accepts_click_only_and_sanitizes_pii(self):
        # Clicking Submit alone with no confirmation text/selector/ref MUST be UNCERTAIN, never CONFIRMED!
        click_only = verify_submission_outcome(
            {
                "submit_clicked": True,
                "final_url": "https://boards.greenhouse.io/acme/jobs/1",
                "http_status": 200,
                "page_text_excerpt": "Next steps page.",
            }
        )
        self.assertEqual(click_only["status"], ApplicationExecution.STATUS_UNCERTAIN)
        self.assertTrue(click_only["retry_blocked"])

        # Explicit confirmation message + reference -> CONFIRMED, PII masked in snippet!
        ok = verify_submission_outcome(
            {
                "submit_clicked": True,
                "final_url": "https://boards.greenhouse.io/acme/jobs/1/confirmation",
                "http_status": 200,
                "page_text_excerpt": "Thank you for applying, email aayush@example.com phone +91 9876543210 Confirmation ID: GH-8821",
                "confirmation_signals": ["dom:Thank you for applying"],
            }
        )
        self.assertEqual(ok["status"], ApplicationExecution.STATUS_CONFIRMED)
        self.assertEqual(ok["confirmation_reference"], "GH-8821")
        self.assertNotIn("aayush@example.com", ok["evidence"]["redacted_snippet"])
        self.assertNotIn("9876543210", ok["evidence"]["redacted_snippet"])
        self.assertEqual(sanitize_evidence_text("Bearer secretTokenValue123456"), "[redacted-token]")

        # CAPTCHA / missing mandatory / unsupported / crash pre vs post submit
        captcha_stop = verify_submission_outcome({"submit_clicked": False, "security_gate": "captcha_required"})
        self.assertEqual(captcha_stop["status"], ApplicationExecution.STATUS_PENDING_APPROVAL)
        self.assertEqual(captcha_stop["intervention_reason"], "captcha_required")

        crash_before = verify_submission_outcome({"submit_clicked": False, "error_category": "browser_crash"})
        self.assertEqual(crash_before["status"], ApplicationExecution.STATUS_FAILED)

        crash_after = verify_submission_outcome({"submit_clicked": True, "error_category": "post_submit_crash"})
        self.assertEqual(crash_after["status"], ApplicationExecution.STATUS_UNCERTAIN)
        self.assertTrue(crash_after["retry_blocked"])

        validation_err = verify_submission_outcome(
            {
                "submit_clicked": True,
                "http_status": 422,
                "page_text_excerpt": "Thank you? Please fix the errors below: Email field is required.",
            }
        )
        self.assertEqual(validation_err["status"], ApplicationExecution.STATUS_FAILED)

    def test_end_to_end_execution_uncertain_lock_duplicate_guard_and_cleanup(self):
        with override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name):
            # Even with expired Naukri discovery connection, Greenhouse application runs independently!
            PortalConnection.objects.create(user=self.user, portal="naukri", status=PortalConnection.STATUS_EXPIRED)
            prep = _prepare_ready_package(self.user, self.gh_job, resume=self.resume, storage_root=self.tmp_dir.name)
            h = compute_execution_payload_hash(prep)

            self.client.force_authenticate(user=self.user)
            auth_url = reverse("application-execution-authorize", args=[prep.id])
            start_url = reverse("application-execution-start", args=[prep.id])
            detail_url = reverse("application-execution-detail", args=[prep.id])
            resolve_url = reverse("application-execution-resolve-uncertain", args=[prep.id])

            # Security: reject secrets in API payload
            bad_sec = self.client.post(auth_url, {"password": "raw", "expected_content_hash": h}, format="json")
            self.assertEqual(bad_sec.status_code, status.HTTP_400_BAD_REQUEST)

            # Authorize via API
            r_auth = self.client.post(auth_url, {"expected_content_hash": h}, format="json")
            self.assertEqual(r_auth.status_code, status.HTTP_200_OK)
            self.assertTrue(r_auth.json()["authorization_valid"])

            # Start queued via API -> mocked Celery task
            with patch("apps.jobs.tasks.execute_application_task.delay") as mock_delay, self.captureOnCommitCallbacks(execute=True):
                r_start = self.client.post(start_url, {"expected_content_hash": h}, format="json")
            self.assertEqual(r_start.status_code, status.HTTP_202_ACCEPTED)
            mock_delay.assert_called_once()
            ex_id = r_start.json()["id"]

            # Duplicate concurrent start MUST be blocked with 409!
            r_dup = self.client.post(start_url, {"expected_content_hash": h}, format="json")
            self.assertEqual(r_dup.status_code, status.HTTP_409_CONFLICT)
            self.assertEqual(r_dup.json()["code"], "already_executing")

            # Run worker returning UNCERTAIN (click without confirmation signal)
            with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
                ex = run_application_execution(
                    ex_id,
                    runner=lambda p: {"submit_clicked": True, "final_url": p["target_url"], "http_status": 200, "page_text_excerpt": "Done."},
                )
            self.assertEqual(ex.status, ApplicationExecution.STATUS_UNCERTAIN)
            self.assertTrue(ex.retry_blocked)

            # Blind retry / re-authorize / clear ALL blocked while uncertain!
            self.assertEqual(self.client.post(auth_url, {"expected_content_hash": h}, format="json").status_code, status.HTTP_409_CONFLICT)
            self.assertEqual(self.client.post(start_url, {"expected_content_hash": h}, format="json").status_code, status.HTTP_409_CONFLICT)
            self.assertEqual(self.client.delete(detail_url).status_code, status.HTTP_409_CONFLICT)

            # Invalid resolution action returns 400
            self.assertEqual(self.client.post(resolve_url, {"action": "hack_retry"}, format="json").status_code, status.HTTP_400_BAD_REQUEST)

            # Read-only check_destination sees no confirmation -> stays uncertain (never re-clicks submit!)
            with patch.object(
                GreenhouseSubmissionConnector,
                "inspect_uncertain",
                return_value={"submit_clicked": False, "final_url": self.gh_job.application_url, "http_status": 200, "page_text_excerpt": "Open posting page"},
            ):
                r_chk = self.client.post(resolve_url, {"action": "check_destination"}, format="json")
            self.assertEqual(r_chk.status_code, status.HTTP_200_OK)
            self.assertEqual(r_chk.json()["status"], ApplicationExecution.STATUS_UNCERTAIN)

            # Unlock for fresh retry -> requires fresh authorization, then confirmed execution succeeds
            r_unlock = self.client.post(resolve_url, {"action": "allow_retry", "notes": "Checked portal; absent."}, format="json")
            self.assertEqual(r_unlock.status_code, status.HTTP_200_OK)
            self.assertFalse(r_unlock.json()["retry_blocked"])
            self.assertFalse(r_unlock.json()["is_authorized"])

            r_reauth = self.client.post(auth_url, {"expected_content_hash": h}, format="json")
            self.assertEqual(r_reauth.status_code, status.HTTP_200_OK)
            start_application_execution(prep, expected_content_hash=h)
            with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
                confirmed = run_application_execution(
                    ex_id,
                    runner=lambda p: {
                        "submit_clicked": True,
                        "final_url": "https://boards.greenhouse.io/acme/jobs/1/confirmation",
                        "http_status": 200,
                        "confirmation_signals": ["dom:Thank you for applying"],
                        "page_text_excerpt": "Thank you for applying! Confirmation #CONF-7741",
                    },
                )
            self.assertEqual(confirmed.status, ApplicationExecution.STATUS_CONFIRMED)
            self.assertEqual(confirmed.confirmation_reference, "CONF-7741")
            self.assertIsNotNone(confirmed.expires_at)

            # Duplicate execution after CONFIRMED is refused!
            self.assertEqual(self.client.post(auth_url, {"expected_content_hash": h}, format="json").status_code, status.HTTP_409_CONFLICT)

            # Temporary cleanup removes expired execution WITHOUT deleting job or resume!
            ApplicationExecution.objects.filter(pk=ex_id).update(expires_at=timezone.now() - timedelta(seconds=10))
            deleted = cleanup_expired_executions_task()
            self.assertEqual(deleted, 1)
            self.assertFalse(ApplicationExecution.objects.filter(pk=ex_id).exists())
            self.assertTrue(CanonicalJob.objects.filter(pk=self.gh_job.id).exists())
            self.assertTrue(Resume.objects.filter(pk=self.resume.id).exists())

            # Confirm no persistent hiring-tracking fields exist on ApplicationExecution
            field_names = {f.name for f in ApplicationExecution._meta.get_fields()}
            for forbidden in ("interview_status", "offer_status", "rejection_reason", "hiring_stage", "application_history"):
                self.assertNotIn(forbidden, field_names)

    def test_cross_user_isolation_skip_worker_timeout_and_ai_label_mapping(self):
        with override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name):
            prep = _prepare_ready_package(self.user, self.gh_job, resume=self.resume, storage_root=self.tmp_dir.name)
            detail_url = reverse("application-execution-detail", args=[prep.id])
            auth_url = reverse("application-execution-authorize", args=[prep.id])
            start_url = reverse("application-execution-start", args=[prep.id])
            skip_url = reverse("application-execution-skip", args=[prep.id])
            resolve_url = reverse("application-execution-resolve-uncertain", args=[prep.id])

            # Anonymous -> 403
            for url, meth in ((detail_url, "get"), (auth_url, "post"), (start_url, "post"), (skip_url, "post"), (resolve_url, "post")):
                self.assertEqual(getattr(self.client, meth)(url).status_code, status.HTTP_403_FORBIDDEN)

            # Another user -> 404
            self.client.force_authenticate(user=self.other)
            self.assertEqual(self.client.get(detail_url).status_code, status.HTTP_404_NOT_FOUND)
            self.assertEqual(self.client.post(auth_url, {}, format="json").status_code, status.HTTP_404_NOT_FOUND)
            self.assertEqual(self.client.post(start_url, {}, format="json").status_code, status.HTTP_404_NOT_FOUND)
            self.assertEqual(self.client.post(skip_url, {}, format="json").status_code, status.HTTP_404_NOT_FOUND)

            # Skip workflow as owner
            self.client.force_authenticate(user=self.user)
            r_skip = self.client.post(skip_url, {"reason": "User skipped"}, format="json")
            self.assertEqual(r_skip.status_code, status.HTTP_200_OK)
            self.assertEqual(r_skip.json()["status"], ApplicationExecution.STATUS_SKIPPED)
            r_del = self.client.delete(detail_url)
            self.assertEqual(r_del.status_code, status.HTTP_200_OK)
            self.assertFalse(r_del.json()["exists"])

            # SoftTimeLimitExceeded mid-execution marks UNCERTAIN cleanly rather than blind retrying!
            ex = authorize_preparation_execution(prep)
            start_application_execution(prep)
            ApplicationExecution.objects.filter(pk=ex.pk).update(status=ApplicationExecution.STATUS_EXECUTING)
            with patch("apps.jobs.execution.run_application_execution", side_effect=SoftTimeLimitExceeded()):
                out = execute_application_task(str(ex.pk))
            self.assertEqual(out, ApplicationExecution.STATUS_UNCERTAIN)
            ex.refresh_from_db()
            self.assertTrue(ex.retry_blocked)

            # Confirm user resolution externally sets CONFIRMED cleanly
            res_ex = resolve_uncertain_execution(
                ex,
                action="confirm_submitted",
                confirmation_reference="EMAIL-REF-55",
                notes="Received employer confirmation email.",
            )
            self.assertEqual(res_ex.status, ApplicationExecution.STATUS_CONFIRMED)
            self.assertEqual(res_ex.confirmation_reference, "EMAIL-REF-55")
            self.assertFalse(res_ex.retry_blocked)

            # Form label AI helper: maps verified keys only, NEVER auto-maps sensitive labels via AI
            bundle = build_execution_form_bundle(prep)
            mock_ai = AIResponse(
                task_type="form_field_interpretation",
                prompt_version="v1",
                provider="gemini",
                model_id="gemini-3.5-flash-lite",
                data={
                    "mappings": [
                        {"label": "Primary Coding Profile", "matched_key": "github_url", "confidence": "high"},
                        {"label": "Do you require visa support?", "matched_key": "github_url", "confidence": "high"},
                    ]
                },
            )
            with patch("apps.jobs.execution_mapping.AIService.execute", return_value=mock_ai):
                mapped = interpret_unfamiliar_labels(
                    user=self.user,
                    unfamiliar_labels=["Primary Coding Profile", "Do you require visa support?"],
                    bundle=bundle,
                    use_ai=True,
                )
            self.assertEqual(mapped.get("Primary Coding Profile"), "github_url")
            self.assertNotIn("Do you require visa support?", mapped)

    def test_connector_failure_modes_session_expiry_mismatch_and_closed_job(self):
        with override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name):
            # 1. Missing mandatory field -> pending_approval
            prep = _prepare_ready_package(self.user, self.gh_job, resume=self.resume, storage_root=self.tmp_dir.name)
            authorize_preparation_execution(prep)
            start_application_execution(prep)
            with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
                r_miss = run_application_execution(
                    str(prep.execution.id),
                    runner=lambda p: {"submit_clicked": False, "error_category": "missing_mandatory_field", "missing_fields": ["Work Portfolio Link"]},
                )
            self.assertEqual(r_miss.status, ApplicationExecution.STATUS_PENDING_APPROVAL)
            self.assertEqual(r_miss.intervention_reason, "missing_mandatory_field")
            self.assertIn("Work Portfolio Link", r_miss.intervention_details["missing_fields"])

            # 2. Unsupported field control -> pending_approval
            authorize_preparation_execution(prep)
            start_application_execution(prep)
            with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
                r_unsup = run_application_execution(
                    str(prep.execution.id),
                    runner=lambda p: {"submit_clicked": False, "error_category": "unsupported_field", "unsupported_controls": ["Salary slider (unsupported_type:range)"]},
                )
            self.assertEqual(r_unsup.status, ApplicationExecution.STATUS_PENDING_APPROVAL)
            self.assertEqual(r_unsup.intervention_reason, "unsupported_field")

            # 3. Job closed via Greenhouse 404 check -> failed
            authorize_preparation_execution(prep)
            start_application_execution(prep)
            with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(False, "Greenhouse listing is closed (HTTP 404).")):
                r_closed = run_application_execution(str(prep.execution.id), runner=lambda p: {"submit_clicked": True})
            self.assertEqual(r_closed.status, ApplicationExecution.STATUS_FAILED)
            self.assertEqual(r_closed.failure_category, "job_closed")

            # 4. Pre-submit crash vs post-submit timeout
            authorize_preparation_execution(prep)
            start_application_execution(prep)
            with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
                r_crash = run_application_execution(
                    str(prep.execution.id),
                    runner=lambda p: {"submit_clicked": False, "error_category": "browser_crash", "error_message": "Chromium terminated."},
                )
            self.assertEqual(r_crash.status, ApplicationExecution.STATUS_FAILED)

            authorize_preparation_execution(prep)
            start_application_execution(prep)
            with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
                r_to = run_application_execution(
                    str(prep.execution.id),
                    runner=lambda p: {"submit_clicked": True, "error_category": "timeout", "error_message": "Timed out after submit."},
                )
            self.assertEqual(r_to.status, ApplicationExecution.STATUS_UNCERTAIN)
            self.assertTrue(r_to.retry_blocked)

            # check_destination confirming portal evidence transitions uncertain -> confirmed cleanly
            with patch.object(
                GreenhouseSubmissionConnector,
                "inspect_uncertain",
                return_value={
                    "submit_clicked": False,
                    "final_url": "https://boards.greenhouse.io/acme/jobs/1/confirmation",
                    "http_status": 200,
                    "page_text_excerpt": "Application received! Confirmation #GH-991",
                },
            ):
                r_res = resolve_uncertain_execution(r_to, action="check_destination")
            self.assertEqual(r_res.status, ApplicationExecution.STATUS_CONFIRMED)
            self.assertEqual(r_res.confirmation_reference, "GH-991")

            # 5. Destination session expired blocks execution safely & redirects away from destination fail cleanly
            career_job = _create_job(
                self.user,
                title="Career Portal Role",
                destination_type=CanonicalJob.DEST_EMPLOYER_CAREER,
                destination_source="company_portal",
                destination_connector="company_portal",
                location="Pune",
            )
            career_job.application_url = "https://careers.acmecorp.com/apply/42"
            career_job.save(update_fields=["application_url"])
            PortalConnection.objects.create(
                user=self.user,
                portal="company_portal",
                portal_url="https://careers.acmecorp.com",
                status=PortalConnection.STATUS_EXPIRED,
                encrypted_session_data=encrypt_session_payload({"cookies": [{"name": "sid", "value": "x", "domain": "careers.acmecorp.com"}]}),
            )
            with patch("apps.jobs.execution_auth.validate_public_https_url", return_value=career_job.application_url), \
                 patch("apps.jobs.execution_connectors.validate_public_https_url", return_value=career_job.application_url), \
                 patch("apps.jobs.execution_connectors.resolve_application_destination", return_value={"application_url": career_job.application_url}):
                c_prep = _prepare_ready_package(self.user, career_job, resume=self.resume, storage_root=self.tmp_dir.name)
                authorize_preparation_execution(c_prep)
                start_application_execution(c_prep)
                r_sess = run_application_execution(str(c_prep.execution.id), runner=lambda p: {"submit_clicked": False})
            self.assertEqual(r_sess.status, ApplicationExecution.STATUS_PENDING_APPROVAL)
            self.assertEqual(r_sess.intervention_reason, "session_expired")

            # 6. Unsupported destination (LinkedIn native) fails honestly without running Playwright!
            li_job = _create_job(
                self.user,
                title="LinkedIn Native Role",
                primary_source="linkedin",
                destination_type=CanonicalJob.DEST_SAME_PORTAL,
                destination_source="linkedin",
                destination_connector="linkedin",
                location="Bengaluru",
            )
            li_job.application_url = "https://www.linkedin.com/jobs/view/123"
            li_job.save(update_fields=["application_url"])
            li_conn = PortalConnection.objects.create(user=self.user, portal="linkedin", status=PortalConnection.STATUS_CONNECTED)
            confirm_portal_resume_state(connection=li_conn, status="known", matched_library_resume=self.resume)
            li_prep = _prepare_ready_package(self.user, li_job, resume=self.resume, storage_root=self.tmp_dir.name)
            authorize_preparation_execution(li_prep)
            start_application_execution(li_prep)
            r_li = run_application_execution(str(li_prep.execution.id))
            self.assertEqual(r_li.status, ApplicationExecution.STATUS_FAILED)
            self.assertEqual(r_li.failure_category, "unsupported_destination")


@override_settings(GEMINI_API_KEY="", GROQ_API_KEY="")
class Phase10HardeningRegressionTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.user = User.objects.create_user(email="harden@example.com", password="StrongPassword!1", is_email_verified=True)
        _create_verified_profile(self.user)
        self.resume = _create_resume(
            self.user,
            title="Hardening Python CV",
            raw_text="Aayush Engineer Python Django PostgreSQL FinScale Corp B.Tech Computer Science",
            skills=["Python", "Django", "PostgreSQL"],
            experience=[{"role_title": "Senior Backend Developer", "company": "FinScale Corp"}],
            is_preferred=True,
        )
        self.job = _create_job(
            self.user,
            title="Backend Platform Engineer",
            destination_type=CanonicalJob.DEST_EXTERNAL_ATS,
            destination_source="greenhouse",
            destination_connector="company_portal",
            location="Bengaluru",
        )

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_sensitive_declaration_individual_approvals_value_binding_and_unrequested_safety(self):
        with override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name):
            # 1. Job requesting two sensitive declarations (visa sponsorship + background check)
            sens_job = _create_job(
                self.user,
                title="Compliance Backend Engineer",
                description=(
                    "Hiring Python Django PostgreSQL B.Tech 2+ years engineer. "
                    "Requires visa sponsorship disclosure and mandatory background check consent."
                ),
            )
            prep = _prepare_ready_package(
                self.user, sens_job, resume=self.resume, storage_root=self.tmp_dir.name, approve_sensitive=False
            )
            sens_map = {m.field_key: m for m in prep.field_mappings.filter(is_sensitive=True)}
            self.assertTrue(sens_map["visa_sponsorship"].is_required)
            self.assertTrue(sens_map["background_check_consent"].is_required)
            self.assertFalse(sens_map["legal_attestation"].is_required)

            # Approve ONLY visa_sponsorship; leave background_check_consent populated but UNAPPROVED.
            visa_m = sens_map["visa_sponsorship"]
            visa_m.display_value = "No sponsorship required"
            visa_m.is_approved = True
            visa_m.save(update_fields=["display_value", "is_approved", "updated_at"])

            bg_m = sens_map["background_check_consent"]
            bg_m.display_value = "Consent granted"
            bg_m.is_approved = False
            bg_m.save(update_fields=["display_value", "is_approved", "updated_at"])

            # General sensitive_acknowledged=True MUST NOT replace individual declaration approvals!
            with self.assertRaises(ExecutionPreconditionError) as ctx_partial:
                authorize_preparation_execution(prep, sensitive_acknowledged=True)
            self.assertEqual(ctx_partial.exception.code, "sensitive_declaration_unapproved")

            # Also check sensitive_answer hash tamper / missing approval protection
            bg_m.is_approved = True
            bg_m.save(update_fields=["is_approved", "updated_at"])
            sens_ans = prep.answers.filter(is_sensitive=True).first()
            self.assertIsNotNone(sens_ans)
            sens_ans.is_approved = False
            sens_ans.save(update_fields=["is_approved", "updated_at"])
            with self.assertRaises(ExecutionPreconditionError) as ctx_ans:
                authorize_preparation_execution(prep, sensitive_acknowledged=True)
            self.assertEqual(ctx_ans.exception.code, "sensitive_declaration_unapproved")

            # Approve sensitive answer properly -> authorization succeeds
            sens_ans.edited_answer = "Authorized to work full-time in India."
            sens_ans.is_approved = True
            sens_ans.save(update_fields=["edited_answer", "is_approved", "updated_at"])
            prep = run_application_preparation(prep, use_ai_answers=False)
            ex = authorize_preparation_execution(prep, sensitive_acknowledged=True)
            self.assertTrue(ex.is_authorized)

            # Mutating a sensitive declaration value after authorization invalidates exact hash & blocks start!
            bg_m.refresh_from_db()
            bg_m.display_value = "Updated background check note"
            bg_m.save(update_fields=["display_value", "updated_at"])
            ex.refresh_from_db()
            self.assertFalse(ex.is_authorized)
            with self.assertRaises(ExecutionPreconditionError) as ctx_inv:
                start_application_execution(prep)
            self.assertEqual(ctx_inv.exception.code, "authorization_invalidated")

            # 2. Job with NO requested sensitive declarations reaches execution without filling optional placeholders
            clean_prep = _prepare_ready_package(
                self.user, self.job, resume=self.resume, storage_root=self.tmp_dir.name, approve_sensitive=False
            )
            ex_clean = authorize_preparation_execution(clean_prep, sensitive_acknowledged=False)
            self.assertTrue(ex_clean.is_authorized)
            self.assertFalse(ex_clean.sensitive_acknowledged)
            start_application_execution(clean_prep)
            self.assertEqual(clean_prep.execution.status, ApplicationExecution.STATUS_QUEUED)

    def test_submission_verifier_strict_confirmation_redirects_conflicts_and_server_errors(self):
        # 1. Generic HTTP 200 or confirmation URL alone without application proof -> UNCERTAIN
        url_only = verify_submission_outcome(
            {
                "submit_clicked": True,
                "final_url": "https://company.com/careers/thank-you",
                "http_status": 200,
                "page_text_excerpt": "Thanks for visiting! Subscribe for alerts.",
            },
            connector="company_portal",
        )
        self.assertEqual(url_only["status"], ApplicationExecution.STATUS_UNCERTAIN)
        self.assertTrue(url_only["retry_blocked"])

        # 2. Generic unrelated DOM .confirmation-message on company portal without application context -> UNCERTAIN
        generic_dom = verify_submission_outcome(
            {
                "submit_clicked": True,
                "final_url": "https://company.com/profile/confirmation",
                "http_status": 200,
                "confirmation_signals": ["dom:Preferences saved successfully!"],
                "page_text_excerpt": "Preferences saved successfully!",
            },
            connector="company_portal",
        )
        self.assertEqual(generic_dom["status"], ApplicationExecution.STATUS_UNCERTAIN)

        # 3. Redirect to login page (even with ?next=/confirmation) -> UNCERTAIN, NEVER confirmed!
        login_redir = verify_submission_outcome(
            {
                "submit_clicked": True,
                "final_url": "https://portal.example.com/login?next=/apply/confirmation",
                "http_status": 200,
                "page_text_excerpt": "Please log in to continue. Thank you for applying.",
            }
        )
        self.assertEqual(login_redir["status"], ApplicationExecution.STATUS_UNCERTAIN)
        self.assertEqual(login_redir["failure_category"], "login_redirect_after_submit")

        # 4. Redirect to generic dashboard -> UNCERTAIN
        dash_redir = verify_submission_outcome(
            {
                "submit_clicked": True,
                "final_url": "https://portal.example.com/dashboard",
                "http_status": 200,
                "page_text_excerpt": "Welcome to your dashboard.",
            }
        )
        self.assertEqual(dash_redir["status"], ApplicationExecution.STATUS_UNCERTAIN)
        self.assertEqual(dash_redir["failure_category"], "dashboard_redirect_after_submit")

        # 5. Navigation to another job listing with open form -> UNCERTAIN
        other_job = verify_submission_outcome(
            {
                "submit_clicked": True,
                "initial_url": "https://boards.greenhouse.io/acme/jobs/101",
                "final_url": "https://boards.greenhouse.io/acme/jobs/202",
                "http_status": 200,
                "had_form_after_submit": True,
                "page_text_excerpt": "Apply for this job - Staff Designer",
            }
        )
        self.assertEqual(other_job["status"], ApplicationExecution.STATUS_UNCERTAIN)

        # 6. Pre-submit HTTP 500 or 404 -> definitive FAILED (retryable)
        pre_500 = verify_submission_outcome(
            {"submit_clicked": False, "http_status": 500, "page_text_excerpt": "Service error"}
        )
        self.assertEqual(pre_500["status"], ApplicationExecution.STATUS_FAILED)
        self.assertFalse(pre_500["retry_blocked"])

        # 7. Post-submit HTTP 500 -> MUST be UNCERTAIN (not failed, not confirmed!)
        post_500 = verify_submission_outcome(
            {
                "submit_clicked": True,
                "final_url": "https://boards.greenhouse.io/acme/jobs/1/confirmation",
                "http_status": 500,
                "page_text_excerpt": "Internal Server Error while rendering confirmation.",
            },
            connector="greenhouse",
        )
        self.assertEqual(post_500["status"], ApplicationExecution.STATUS_UNCERTAIN)
        self.assertTrue(post_500["retry_blocked"])
        self.assertEqual(post_500["failure_category"], "post_submit_server_error")

        # 8. Post-submit HTTP 408 timeout -> UNCERTAIN
        post_408 = verify_submission_outcome({"submit_clicked": True, "http_status": 408})
        self.assertEqual(post_408["status"], ApplicationExecution.STATUS_UNCERTAIN)
        self.assertTrue(post_408["retry_blocked"])

        # 9. Conflicting success & explicit validation failure -> FAILED (explicit error wins!)
        conflict_err = verify_submission_outcome(
            {
                "submit_clicked": True,
                "http_status": 200,
                "confirmation_signals": ["dom:Thank you for applying"],
                "page_text_excerpt": "Thank you for applying! Please fix the errors below: this field is required.",
            },
            connector="greenhouse",
        )
        self.assertEqual(conflict_err["status"], ApplicationExecution.STATUS_FAILED)
        self.assertFalse(conflict_err["retry_blocked"])

        # 10. Non-reference words like "Job Reference ID: REQUIRED" never count as confirmation IDs!
        self.assertEqual(extract_confirmation_reference("Job Reference ID: REQ-2026 Application ID: REQUIRED"), "")
        self.assertEqual(extract_confirmation_reference("Confirmation ID: LEV-88120"), "LEV-88120")

        # 11. Valid Lever & company portal application confirmations -> CONFIRMED
        lever_ok = verify_submission_outcome(
            {
                "submit_clicked": True,
                "final_url": "https://jobs.lever.co/acme/123/thanks",
                "http_status": 200,
                "confirmation_signals": ["dom:Thank you for applying!"],
                "page_text_excerpt": "Thank you for applying! Reference ID: LEV-88120",
            },
            connector="lever",
        )
        self.assertEqual(lever_ok["status"], ApplicationExecution.STATUS_CONFIRMED)
        self.assertEqual(lever_ok["confirmation_reference"], "LEV-88120")

    def test_worker_crash_stages_stale_recovery_race_guards_and_retry_lifecycle(self):
        with override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name):
            prep = _prepare_ready_package(self.user, self.job, resume=self.resume, storage_root=self.tmp_dir.name)

            # 1. Stage-file subprocess crash discrimination: pre_submit crash vs post_submit crash / timeout
            stage_path = f"{self.tmp_dir.name}/stage.json"
            with open(stage_path, "w", encoding="utf-8") as fh:
                fh.write('{"stage": "filling_form", "submit_clicked": false}')

            class _FakeCrashProc:
                pid = 99999
                returncode = -9

                def communicate(self, input=None, timeout=None):
                    return "", ""

                def kill(self):
                    pass

                def wait(self, timeout=None):
                    return self.returncode

            with patch("apps.jobs.execution_connectors.Path.is_file", return_value=True), \
                 patch("apps.jobs.execution_connectors.subprocess.Popen", return_value=_FakeCrashProc()), \
                 patch("apps.jobs.execution_connectors.os.killpg"):
                pre_res = run_browser_worker_subprocess({"mode": "submit", "stage_file": stage_path})
            self.assertFalse(pre_res["submit_clicked"])
            self.assertEqual(pre_res["error_category"], "browser_crash")

            # After submit_initiated recorded in stage file, subprocess timeout/crash MUST mark submit_clicked=True!
            class _FakeTimeoutProc:
                pid = 99999
                returncode = -9

                def communicate(self, input=None, timeout=None):
                    raise __import__("subprocess").TimeoutExpired("cmd", timeout or 65)

                def kill(self):
                    pass

                def wait(self, timeout=None):
                    return -9

            with open(stage_path, "w", encoding="utf-8") as fh:
                fh.write('{"stage": "submit_initiated", "submit_clicked": true, "final_url": "https://boards.greenhouse.io/acme/jobs/1"}')
            with patch("apps.jobs.execution_connectors.Path.is_file", return_value=True), \
                 patch("apps.jobs.execution_connectors.subprocess.Popen", return_value=_FakeTimeoutProc()), \
                 patch("apps.jobs.execution_connectors.os.killpg") as mock_killpg:
                post_res = run_browser_worker_subprocess({"mode": "submit", "stage_file": stage_path})
            mock_killpg.assert_called_once()
            self.assertTrue(post_res["submit_clicked"])
            self.assertEqual(post_res["execution_stage"], "post_submit")
            self.assertEqual(post_res["error_category"], "timeout")

            # 2. Pre-submit failure preserves evidence across re-authorization and supports full retry to CONFIRMED
            ex = authorize_preparation_execution(prep)
            start_application_execution(prep)
            with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
                failed_ex = run_application_execution(
                    str(ex.id),
                    runner=lambda p: {"submit_clicked": False, "error_category": "form_validation_error", "error_message": "Email format invalid."},
                )
            self.assertEqual(failed_ex.status, ApplicationExecution.STATUS_FAILED)
            self.assertFalse(failed_ex.retry_blocked)
            self.assertEqual(failed_ex.execution_attempt_count, 1)

            # Re-authorizing retains prior_attempt summary inside temporary evidence while clearing error gate
            reauth_ex = authorize_preparation_execution(prep)
            self.assertEqual(reauth_ex.submission_evidence.get("prior_attempt", {}).get("failure_category"), "form_validation_error")

            # 3. Worker claim consumes single-use authorization; stale EXECUTING NEVER blind-reruns & recovers safely!
            start_application_execution(prep)
            ApplicationExecution.objects.filter(pk=ex.id).update(
                status=ApplicationExecution.STATUS_EXECUTING,
                execution_stage="browser_running",
                started_at=timezone.now() - timedelta(seconds=300),
                is_authorized=False,
            )
            # Calling run_application_execution on stale EXECUTING recovers to UNCERTAIN without invoking runner!
            called = {"count": 0}
            recovered = run_application_execution(
                str(ex.id),
                runner=lambda p: (called.__setitem__("count", called["count"] + 1) or {"submit_clicked": True}),
            )
            self.assertEqual(called["count"], 0)
            self.assertEqual(recovered.status, ApplicationExecution.STATUS_UNCERTAIN)
            self.assertTrue(recovered.retry_blocked)
            self.assertIsNone(recovered.expires_at)

            # Concurrent second recovery MUST NOT alter state
            self.assertEqual(recover_stale_application_executions(execution_id=str(ex.id)), 0)

            # Pre-browser crash recovers cleanly to retryable FAILED
            resolve_uncertain_execution(recovered, action="allow_retry", notes="Verified clean.")
            authorize_preparation_execution(prep)
            start_application_execution(prep)
            ApplicationExecution.objects.filter(pk=ex.id).update(
                status=ApplicationExecution.STATUS_EXECUTING,
                execution_stage="pre_browser",
                started_at=timezone.now() - timedelta(seconds=300),
            )
            self.assertEqual(recover_stale_application_executions(execution_id=str(ex.id)), 1)
            ex.refresh_from_db()
            self.assertEqual(ex.status, ApplicationExecution.STATUS_FAILED)
            self.assertEqual(ex.failure_category, "worker_aborted_pre_submit")
            self.assertFalse(ex.retry_blocked)

            # 4. Recovery abort NEVER overwrites an already-CONFIRMED terminal record!
            authorize_preparation_execution(prep)
            start_application_execution(prep)
            with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
                conf = run_application_execution(
                    str(ex.id),
                    runner=lambda p: {
                        "submit_clicked": True,
                        "final_url": "https://boards.greenhouse.io/acme/jobs/1/confirmation",
                        "http_status": 200,
                        "page_text_excerpt": "Thank you for applying! Confirmation ID: GH-SAFE-1",
                    },
                )
            self.assertEqual(conf.status, ApplicationExecution.STATUS_CONFIRMED)
            self.assertEqual(recover_execution_abort(str(ex.id), "Late abort"), ApplicationExecution.STATUS_CONFIRMED)
            conf.refresh_from_db()
            self.assertEqual(conf.status, ApplicationExecution.STATUS_CONFIRMED)

    def test_cleanup_retention_protection_delete_guards_and_already_applied_resolution(self):
        with override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name):
            prep = _prepare_ready_package(self.user, self.job, resume=self.resume, storage_root=self.tmp_dir.name)
            self.client.force_authenticate(user=self.user)
            detail_url = reverse("application-execution-detail", args=[prep.id])
            resolve_url = reverse("application-execution-resolve-uncertain", args=[prep.id])
            auth_url = reverse("application-execution-authorize", args=[prep.id])

            # 1. Create UNCERTAIN outcome (even if expires_at somehow backdated, cleanup MUST keep it!)
            ex = authorize_preparation_execution(prep)
            start_application_execution(prep)
            with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
                ex = run_application_execution(
                    str(ex.id),
                    runner=lambda p: {"submit_clicked": True, "http_status": 500, "page_text_excerpt": "500 Error"},
                )
            self.assertEqual(ex.status, ApplicationExecution.STATUS_UNCERTAIN)
            self.assertIsNone(ex.expires_at)

            # Force a past expires_at artificially: cleanup MUST refuse to delete uncertain/retry_blocked!
            ApplicationExecution.objects.filter(pk=ex.id).update(expires_at=timezone.now() - timedelta(minutes=5))
            self.assertEqual(cleanup_expired_application_executions(user=self.user), 0)
            self.assertTrue(ApplicationExecution.objects.filter(pk=ex.id).exists())

            # Active QUEUED/EXECUTING MUST also survive cleanup even with past expires_at!
            resolve_uncertain_execution(ex, action="allow_retry", notes="Clean.")
            authorize_preparation_execution(prep)
            start_application_execution(prep)
            ApplicationExecution.objects.filter(pk=ex.id).update(
                status=ApplicationExecution.STATUS_EXECUTING,
                execution_stage="browser_running",
                started_at=timezone.now(),
                expires_at=timezone.now() - timedelta(minutes=5),
            )
            self.assertEqual(cleanup_expired_application_executions(user=self.user), 0)
            self.assertTrue(ApplicationExecution.objects.filter(pk=ex.id).exists())

            # Resolve back to UNCERTAIN, then verify read-only check_destination confirms "already applied"
            recover_execution_abort(str(ex.id), "Interrupted after submit")
            with patch.object(
                GreenhouseSubmissionConnector,
                "inspect_uncertain",
                return_value={
                    "submit_clicked": False,
                    "final_url": self.job.application_url,
                    "http_status": 200,
                    "page_text_excerpt": "You have already applied for this position.",
                },
            ):
                r_chk = self.client.post(resolve_url, {"action": "check_destination"}, format="json")
            self.assertEqual(r_chk.status_code, status.HTTP_200_OK)
            self.assertEqual(r_chk.json()["status"], ApplicationExecution.STATUS_CONFIRMED)
            self.assertFalse(r_chk.json()["retry_blocked"])

            # 2. User-requested DELETE /execution/ CANNOT bypass CONFIRMED duplicate guard!
            self.assertEqual(self.client.delete(detail_url).status_code, status.HTTP_409_CONFLICT)
            self.assertEqual(self.client.post(auth_url, {}, format="json").status_code, status.HTTP_409_CONFLICT)

            # 3. Once CONFIRMED expires via TTL cleanup, preparation becomes STALE (cannot blindly resubmit!)
            ApplicationExecution.objects.filter(pk=ex.id).update(expires_at=timezone.now() - timedelta(seconds=5))
            self.assertEqual(cleanup_expired_application_executions(user=self.user), 1)
            self.assertFalse(ApplicationExecution.objects.filter(pk=ex.id).exists())
            prep.refresh_from_db()
            self.assertEqual(prep.status, ApplicationPreparation.STATUS_STALE)
            with self.assertRaises(ExecutionPreconditionError) as ctx_stale:
                authorize_preparation_execution(prep)
            self.assertEqual(ctx_stale.exception.code, "stale_preparation")

    def test_concurrent_writeback_guard_worker_exceptions_and_confirmation_negatives(self):
        with override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name):
            prep = _prepare_ready_package(self.user, self.job, resume=self.resume, storage_root=self.tmp_dir.name)
            ex = authorize_preparation_execution(prep)
            start_application_execution(prep)

            # Simulate recovery occurring concurrently while worker runner is still executing outside row lock!
            def _race_runner(_payload):
                ApplicationExecution.objects.filter(pk=ex.id).update(
                    status=ApplicationExecution.STATUS_CONFIRMED,
                    confirmation_reference="RACE-KEEP-1",
                    is_authorized=False,
                )
                return {"submit_clicked": False, "error_category": "browser_crash", "error_message": "Late crash"}

            with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
                race_out = run_application_execution(str(ex.id), runner=_race_runner)
            # Late failure MUST NOT overwrite newer terminal CONFIRMED result!
            self.assertEqual(race_out.status, ApplicationExecution.STATUS_CONFIRMED)
            ex.refresh_from_db()
            self.assertEqual(ex.status, ApplicationExecution.STATUS_CONFIRMED)
            self.assertEqual(ex.confirmation_reference, "RACE-KEEP-1")

            # Test execute_application_task unhandled exception returns 'uncertain' when EXECUTING browser_running
            ex2_prep = _prepare_ready_package(
                self.user,
                _create_job(self.user, title="Worker Abort Role", location="Hyderabad"),
                resume=self.resume,
                storage_root=self.tmp_dir.name,
            )
            ex2 = authorize_preparation_execution(ex2_prep)
            start_application_execution(ex2_prep)
            ApplicationExecution.objects.filter(pk=ex2.id).update(
                status=ApplicationExecution.STATUS_EXECUTING,
                execution_stage="browser_running",
                started_at=timezone.now(),
            )
            with patch("apps.jobs.execution.run_application_execution", side_effect=RuntimeError("Worker killed")):
                abort_status = execute_application_task(str(ex2.id))
            self.assertEqual(abort_status, ApplicationExecution.STATUS_UNCERTAIN)
            ex2.refresh_from_db()
            self.assertTrue(ex2.retry_blocked)
            self.assertIsNone(ex2.expires_at)

            # Unrelated success / closed / post-submit security gate verifier assertions
            unrelated = verify_submission_outcome(
                {
                    "submit_clicked": True,
                    "final_url": "https://careers.example.com/settings/updated",
                    "http_status": 200,
                    "page_text_excerpt": "Preferences saved! Profile updated.",
                },
                connector="company_portal",
            )
            self.assertEqual(unrelated["status"], ApplicationExecution.STATUS_UNCERTAIN)

            post_gate = verify_submission_outcome(
                {"submit_clicked": True, "security_gate": "captcha_required", "http_status": 200}
            )
            self.assertEqual(post_gate["status"], ApplicationExecution.STATUS_UNCERTAIN)
            self.assertTrue(post_gate["retry_blocked"])
            self.assertEqual(post_gate["intervention_reason"], "captcha_required")
