from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import tempfile
from unittest.mock import patch

from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connections
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from apps.portals.crypto import encrypt_session_payload
from apps.portals.models import PortalConnection

from .analyzer import hash_job_description, validate_job_description_text
from .batch import (
    BatchError,
    apply_remaining_jobs,
    build_batch_report,
    cleanup_expired_batches,
    create_batch,
    get_daily_quota_status,
    get_or_create_batch_rule,
    recover_stale_batches,
    run_batch_stage_1,
)
from .connectors.base import BaseJobConnector, ConnectorCapabilities, ConnectorError, DiscoveryPage, RawDiscoveredJob
from .evaluation import request_job_evaluation, run_job_evaluation
from .execution import resolve_uncertain_execution, run_application_execution, start_application_execution
from .execution_auth import ExecutionPreconditionError, authorize_preparation_execution, compute_execution_payload_hash
from .execution_connectors import GreenhouseSubmissionConnector, LeverSubmissionConnector
from .models import (
    ApplicationBatch,
    ApplicationBatchItem,
    ApplicationExecution,
    ApplicationPreparation,
    BatchAutomationRule,
    CanonicalJob,
    DailyBatchQuota,
    DiscoverySchedule,
    JobDescriptionAnalysis,
)
from .normalization import upsert_normalized_job
from .tasks import (
    cleanup_expired_executions_task,
    dispatch_due_batch_runs_task,
    execute_batch_item_task,
    run_batch_pipeline_task,
)
from .tests_execution import _prepare_ready_package
from .tests_preparation import _create_job, _create_resume, _create_verified_profile

User = get_user_model()


class _FakeDiscoveryConnector(BaseJobConnector):
    def __init__(self, key: str, jobs: list[RawDiscoveredJob] | None = None, *, fail: bool = False):
        self.capabilities = ConnectorCapabilities(
            key=key,
            name=key.title(),
            support_level="fully_supported",
            automated_discovery=True,
            official_api=True,
            requires_auth=False,
            supports_pagination=False,
            supports_refresh=False,
        )
        self._jobs = jobs or []
        self._fail = fail

    def discover_jobs(self, criteria, *, connection=None, config=None, page=1, cursor=None):
        if self._fail:
            raise ConnectorError(f"{self.key} source failed cleanly.", code="temporarily_unavailable")
        return DiscoveryPage(jobs=list(self._jobs), page=page, has_next=False)


def _ok_submit_runner(payload: dict) -> dict:
    return {
        "submit_clicked": True,
        "execution_stage": "post_submit",
        "confirmed": True,
        "confirmation_text": f"Application received reference #HF-{payload.get('connector', 'ok').upper()}",
        "confirmation_reference": f"HF-{payload.get('connector', 'OK').upper()}-2026",
        "final_url": payload.get("target_url", ""),
    }


def _uncertain_runner(_payload: dict) -> dict:
    return {
        "submit_clicked": True,
        "execution_stage": "post_submit",
        "confirmed": False,
        "error_category": "browser_timeout",
        "error_message": "Browser timed out after clicking submit.",
    }


def _make_raw_job(
    source: str,
    ext_id: str,
    title: str,
    *,
    company: str = "Acme Cloud",
    app_url: str = "",
    location: str = "Bengaluru",
    experience_text: str = "2+ years experience",
    skills: list[str] | None = None,
    description: str | None = None,
) -> RawDiscoveredJob:
    url = app_url or f"https://boards.greenhouse.io/acme/jobs/{ext_id}"
    return RawDiscoveredJob(
        source=source,
        external_id=ext_id,
        title=title,
        listing_url=f"https://example.org/{source}/{ext_id}",
        application_url=url,
        company_name=company,
        location=location,
        work_arrangement="remote",
        employment_type="full_time",
        experience_text=experience_text,
        salary_text="2500000 - 3500000 INR",
        seniority="senior",
        skills=skills if skills is not None else ["Python", "Django", "PostgreSQL"],
        description=description
        if description is not None
        else (
            f"Hiring {title} at {company} ({ext_id}). Build scalable backend REST APIs and microservices. "
            "Mandatory required skills: Python, Django, PostgreSQL. "
            "Requires Bachelor degree in Computer Science and 2+ years experience. "
            "Salary range 2500000 - 3500000 INR full-time remote."
        ),
    )


def _seed_structured_analysis(user, raw_job: RawDiscoveredJob, *, sensitive_text: bool = False) -> JobDescriptionAnalysis:
    cleaned = validate_job_description_text(raw_job.description)
    desc_hash = hash_job_description(cleaned)
    extra_conds = []
    if sensitive_text:
        extra_conds.append(
            {"text": "Work authorization and visa sponsorship declaration required", "classification": "mandatory", "evidence": "work authorization"}
        )
    return JobDescriptionAnalysis.objects.create(
        user=user,
        source_type=JobDescriptionAnalysis.SOURCE_CONNECTOR,
        raw_description=cleaned,
        description_hash=desc_hash,
        status=JobDescriptionAnalysis.STATUS_COMPLETED,
        title_hint=raw_job.title,
        company_hint=raw_job.company_name,
        analyzed_at=timezone.now(),
        structured_data={
            "job_info": {
                "job_title": raw_job.title,
                "company_name": raw_job.company_name,
                "description_summary": cleaned,
                "location": raw_job.location,
                "salary_range": {"text": "2500000 - 3500000 INR", "status": "stated", "evidence": "2500000 - 3500000 INR"},
                "employment_type": {"value": "full_time", "evidence": "full-time"},
                "work_arrangement": {"value": "remote", "evidence": "remote"},
                "experience_requirement": {"summary": "2+ years experience", "classification": "mandatory", "evidence": "2+ years"},
                "education_requirements": [
                    {"requirement": "Bachelor degree in Computer Science", "classification": "mandatory", "evidence": "Computer Science"}
                ],
            },
            "technical_requirements": {
                "programming_languages": [{"name": "Python", "classification": "mandatory", "evidence": "Python"}],
                "frameworks": [{"name": "Django", "classification": "mandatory", "evidence": "Django"}],
                "databases": [{"name": "PostgreSQL", "classification": "mandatory", "evidence": "PostgreSQL"}],
                "tools": [],
                "required_skills": [{"name": s, "evidence": s} for s in (raw_job.skills or ["Python", "Django", "PostgreSQL"])],
                "preferred_skills": [],
            },
            "other_requirements": {
                "responsibilities": [
                    {"text": f"Build scalable APIs and microservices for {raw_job.company_name}", "classification": "mandatory", "evidence": "scalable"}
                ],
                "required_qualifications": [],
                "preferred_qualifications": [],
                "certifications": [],
                "domain_industry": "SaaS",
                "seniority_level": "senior",
                "additional_conditions": extra_conds,
            },
            "unknown_fields": [],
        },
    )


def _seed_ready_discovered_job(
    user,
    raw_job: RawDiscoveredJob,
    *,
    resume,
    storage_root: str,
) -> CanonicalJob:
    """Create canonical job + analyzed JD + user-approved ready ApplicationPreparation before discovery."""
    analysis = _seed_structured_analysis(user, raw_job)
    _action, job, _needs = upsert_normalized_job(user, raw_job)
    job.analysis = analysis
    job.save(update_fields=["analysis", "updated_at"])
    _prepare_ready_package(user, job, resume=resume, storage_root=storage_root)
    return job


@override_settings(GEMINI_API_KEY="", GROQ_API_KEY="")
class Phase11BatchWorkflowTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.storage_patch = override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name)
        self.storage_patch.enable()

        self.user = User.objects.create_user(email="batch@example.com", password="StrongPassword!1", is_email_verified=True)
        self.other = User.objects.create_user(email="batch.other@example.com", password="StrongPassword!1", is_email_verified=True)
        _create_verified_profile(self.user)
        DiscoverySchedule.objects.create(user=self.user, run_ai_analysis=True)
        self.resume = _create_resume(
            self.user,
            title="Primary Backend Resume",
            raw_text="Aayush Engineer Python Django PostgreSQL FinScale Corp B.Tech Computer Science",
            skills=["Python", "Django", "PostgreSQL", "Docker"],
            is_preferred=True,
        )
        from apps.resumes.storage import LocalResumeStorage

        LocalResumeStorage(self.tmp_dir.name).save(
            self.resume.storage_key,
            b"%PDF-1.4\nValid verified PDF resume bytes for batch tests",
            "application/pdf",
        )
        self.client.force_authenticate(user=self.user)

    def tearDown(self):
        self.storage_patch.disable()
        self.tmp_dir.cleanup()

    def test_rules_validation_and_secret_rejection(self):
        res = self.client.get("/api/jobs/batches/rules/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertTrue(res.data["rules"]["require_user_authorization"])

        bad_dest = self.client.patch(
            "/api/jobs/batches/rules/",
            {"allowed_destinations": ["linkedin"]},
            format="json",
        )
        self.assertEqual(bad_dest.status_code, status.HTTP_400_BAD_REQUEST)

        bad_prio = self.client.patch(
            "/api/jobs/batches/rules/",
            {"allowed_priorities": ["not_actionable"]},
            format="json",
        )
        self.assertEqual(bad_prio.status_code, status.HTTP_400_BAD_REQUEST)

        secret_res = self.client.patch(
            "/api/jobs/batches/rules/",
            {"password": "leaked", "max_applications_per_batch": 3},
            format="json",
        )
        self.assertEqual(secret_res.status_code, status.HTTP_400_BAD_REQUEST)

        ok_res = self.client.patch(
            "/api/jobs/batches/rules/",
            {
                "min_suitability_score": 65,
                "allowed_priorities": ["high"],
                "max_applications_per_batch": 2,
                "max_applications_per_day": 5,
                "max_concurrent_executions": 2,
                "allowed_destinations": ["greenhouse", "lever"],
                "require_user_authorization": False,
                "schedule_enabled": True,
                "schedule_interval_minutes": 120,
            },
            format="json",
        )
        self.assertEqual(ok_res.status_code, status.HTTP_200_OK)
        self.assertEqual(ok_res.data["rules"]["max_applications_per_batch"], 2)
        self.assertIsNotNone(ok_res.data["rules"]["next_batch_at"])

    def test_api_permissions_and_ownership_isolation(self):
        unauth = APIClient()
        self.assertIn(
            unauth.get("/api/jobs/batches/").status_code,
            {status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN},
        )
        self.assertIn(
            unauth.post("/api/jobs/batches/", {}).status_code,
            {status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN},
        )

        with patch("apps.jobs.batch_views.enqueue_batch_pipeline") as enq_mock:
            create_res = self.client.post("/api/jobs/batches/", {"sources": ["remotive"]}, format="json")
            self.assertEqual(create_res.status_code, status.HTTP_202_ACCEPTED)
            enq_mock.assert_called_once()
        batch_id = create_res.data["batch"]["id"]

        other_client = APIClient()
        other_client.force_authenticate(user=self.other)
        for method, url in (
            ("get", f"/api/jobs/batches/{batch_id}/"),
            ("get", f"/api/jobs/batches/{batch_id}/report/"),
            ("get", f"/api/jobs/batches/{batch_id}/remaining/"),
            ("post", f"/api/jobs/batches/{batch_id}/apply-all/"),
            ("post", f"/api/jobs/batches/{batch_id}/apply-selected/"),
            ("post", f"/api/jobs/batches/{batch_id}/skip-remaining/"),
            ("post", f"/api/jobs/batches/{batch_id}/cancel/"),
            ("delete", f"/api/jobs/batches/{batch_id}/"),
        ):
            r = getattr(other_client, method)(url, {}, format="json")
            self.assertEqual(r.status_code, status.HTTP_404_NOT_FOUND, msg=f"Ownership leak at {url}")

        self.assertEqual(self.client.get("/api/jobs/applications/history/").status_code, status.HTTP_404_NOT_FOUND)

    def test_discovery_deduplication_portal_isolation_and_stage_1_filtering(self):
        rule = get_or_create_batch_rule(self.user)
        rule.allowed_priorities = ["high"]
        rule.min_suitability_score = 50.0
        rule.max_applications_per_batch = 1
        rule.max_applications_per_day = 5
        rule.allowed_destinations = ["greenhouse", "lever"]
        rule.require_user_authorization = False
        rule.save()

        gh_high_1 = _make_raw_job(
            "company_portal",
            "gh-101",
            "Senior Backend Engineer",
            company="Alpha Labs",
            app_url="https://boards.greenhouse.io/alphalabs/jobs/101",
        )
        _seed_ready_discovered_job(self.user, gh_high_1, resume=self.resume, storage_root=self.tmp_dir.name)

        # Cross-source duplicate of gh_high_1 -> collapses into the SAME CanonicalJob!
        dup_from_remotive = _make_raw_job(
            "remotive",
            "rem-999",
            "Senior Backend Engineer",
            company="Alpha Labs",
            app_url="https://boards.greenhouse.io/alphalabs/jobs/101",
            description=gh_high_1.description,
        )

        # High match 2 -> overflows max_applications_per_batch=1 -> held in remaining!
        gh_high_2 = _make_raw_job(
            "company_portal",
            "gh-102",
            "Senior Backend Engineer",
            company="Beta Labs",
            app_url="https://jobs.lever.co/betalabs/102",
        )
        _seed_ready_discovered_job(self.user, gh_high_2, resume=self.resume, storage_root=self.tmp_dir.name)

        # Medium match (different role) -> eligible but below Stage 1 priority -> remaining!
        med_role = _make_raw_job(
            "company_portal",
            "gh-103",
            "Solutions Consultant",
            company="Gamma Inc",
            app_url="https://boards.greenhouse.io/gammainc/jobs/103",
            description="Hiring Solutions Consultant. Python preferred. Good communication skills.",
        )

        # Ineligible job (requires Ph.D + 12+ years experience) -> excluded!
        ineligible_job = _make_raw_job(
            "company_portal",
            "gh-104",
            "Principal Medical AI Director",
            company="Delta Med",
            app_url="https://boards.greenhouse.io/deltamed/jobs/104",
            experience_text="12+ years experience",
            skills=["Rust", "Go"],
            description="Mandatory requires Ph.D degree and 12+ years experience. Mandatory Go and Rust.",
        )
        cleaned_inel = validate_job_description_text(ineligible_job.description)
        JobDescriptionAnalysis.objects.create(
            user=self.user,
            source_type=JobDescriptionAnalysis.SOURCE_CONNECTOR,
            raw_description=cleaned_inel,
            description_hash=hash_job_description(cleaned_inel),
            status=JobDescriptionAnalysis.STATUS_COMPLETED,
            analyzed_at=timezone.now(),
            structured_data={
                "job_info": {
                    "experience_requirement": {"summary": "12+ years experience", "classification": "mandatory", "evidence": "12+ years"},
                    "education_requirements": [{"requirement": "Ph.D degree", "classification": "mandatory", "evidence": "Ph.D"}],
                },
                "technical_requirements": {
                    "programming_languages": [{"name": "Go", "classification": "mandatory", "evidence": "Go"}],
                    "frameworks": [],
                    "databases": [],
                    "tools": [],
                    "required_skills": [{"name": "Rust", "evidence": "Rust"}],
                    "preferred_skills": [],
                },
                "other_requirements": {"responsibilities": [], "additional_conditions": []},
                "unknown_fields": [],
            },
        )

        # Unknown eligibility job (missing description and missing structured requirements) -> excluded!
        unknown_job = _make_raw_job(
            "company_portal",
            "gh-105",
            "Mystery Systems Role",
            company="Epsilon Ltd",
            app_url="https://boards.greenhouse.io/epsilon/jobs/105",
            experience_text="",
            skills=[],
            description="",
        )
        unknown_job.salary_text = ""

        # Unsupported portal destination -> skipped with explicit reason!
        unsupported_job = _make_raw_job(
            "linkedin",
            "li-106",
            "Senior Backend Engineer",
            company="Zeta LinkedIn",
            app_url="https://www.linkedin.com/jobs/view/12345",
        )
        _seed_ready_discovered_job(self.user, unsupported_job, resume=self.resume, storage_root=self.tmp_dir.name)

        connectors = {
            "company_portal": _FakeDiscoveryConnector(
                "company_portal",
                [gh_high_1, gh_high_2, med_role, ineligible_job, unknown_job],
            ),
            "linkedin": _FakeDiscoveryConnector("linkedin", [unsupported_job]),
            "remotive": _FakeDiscoveryConnector("remotive", [dup_from_remotive]),
            "naukri": _FakeDiscoveryConnector("naukri", fail=True),
        }

        with (
            patch("apps.jobs.discovery.get_connector", side_effect=lambda k: connectors[k]),
            patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")),
            patch.object(LeverSubmissionConnector, "check_job_availability", return_value=(True, "")),
        ):
            batch = create_batch(self.user, sources=["company_portal", "remotive", "linkedin", "naukri"])
            run_batch_stage_1(str(batch.id), runner=_ok_submit_runner)

        batch.refresh_from_db()
        report = build_batch_report(batch)

        self.assertEqual(batch.status, ApplicationBatch.STATUS_STAGE_2_READY)
        self.assertEqual(report["total_jobs_discovered"], 6)
        self.assertEqual(report["total_listings_retrieved"], 7)
        self.assertEqual(report["duplicate_jobs"], 4)  # 3 pre-seeded known jobs + 1 cross-source duplicate collapsed
        self.assertEqual(report["within_run_duplicates_collapsed"], 1)
        self.assertEqual(report["applications_confirmed"], 1)
        self.assertEqual(report["ineligible_jobs"], 1)
        self.assertEqual(report["unknown_eligibility"], 1)
        self.assertGreaterEqual(report["remaining_eligible_count"], 2)
        self.assertIn("unsupported_destination", report["skipped_reason_counts"])

        accounted = (
            report["applications_confirmed"]
            + report["applications_failed"]
            + report["applications_uncertain"]
            + report["applications_pending_approval"]
            + report["applications_in_progress"]
            + report["remaining_eligible_count"]
            + report["jobs_skipped"]
        )
        self.assertEqual(accounted, report["total_jobs_discovered"])

        naukri_src = next(sr for sr in report["source_results"] if sr["source"] == "naukri")
        self.assertEqual(naukri_src["status"], "failed")

    def test_location_invariance_during_batch_selection(self):
        job_blr = _create_job(self.user, title="Senior Backend Engineer", company="LocOne", location="Bengaluru")
        job_nyc = _create_job(self.user, title="Senior Backend Engineer", company="LocTwo", location="New York")
        ev1, _ = request_job_evaluation(user=self.user, job=job_blr)
        run_job_evaluation(ev1)
        ev2, _ = request_job_evaluation(user=self.user, job=job_nyc)
        run_job_evaluation(ev2)
        self.assertEqual(ev1.suitability_score, ev2.suitability_score)
        self.assertEqual(ev1.priority_category, ev2.priority_category)

    def test_individual_sensitive_approval_cannot_be_bypassed_by_batch(self):
        rule = get_or_create_batch_rule(self.user)
        rule.require_user_authorization = False
        rule.save()

        sens_raw = _make_raw_job(
            "remotive",
            "sens-1",
            "Senior Backend Engineer",
            company="Compliance Co",
            description=(
                "Hiring Senior Backend Engineer at Compliance Co. Build scalable APIs and services. "
                "Mandatory required skills: Python, Django, PostgreSQL. Requires Bachelor degree in Computer Science and 2+ years experience. "
                "Salary range 2500000 - 3500000 INR full-time remote. "
                "Applicants must complete visa sponsorship and background check consent prompts during application."
            ),
        )
        _seed_structured_analysis(self.user, sens_raw, sensitive_text=False)
        conn = _FakeDiscoveryConnector("remotive", [sens_raw])
        with patch("apps.jobs.discovery.get_connector", return_value=conn):
            batch = create_batch(self.user, sources=["remotive"], auto_authorize_stage_1=True)
            run_batch_stage_1(str(batch.id), runner=_ok_submit_runner)

        report = build_batch_report(batch)
        self.assertEqual(report["applications_confirmed"], 0)
        self.assertEqual(report["applications_pending_approval"], 1)
        self.assertIn(
            report["pending_approval_jobs"][0]["reason"],
            {"sensitive_declaration_unapproved", "sensitive_acknowledgment_required"},
        )

    def test_stage_1_respects_require_user_authorization_true(self):
        raw = _make_raw_job("remotive", "auth-1", "Senior Backend Engineer", company="Gate Co")
        _seed_ready_discovered_job(self.user, raw, resume=self.resume, storage_root=self.tmp_dir.name)
        conn = _FakeDiscoveryConnector("remotive", [raw])
        with patch("apps.jobs.discovery.get_connector", return_value=conn):
            batch = create_batch(self.user, sources=["remotive"], auto_authorize_stage_1=False)
            run_batch_stage_1(str(batch.id), runner=_ok_submit_runner)

        report = build_batch_report(batch)
        self.assertEqual(report["applications_confirmed"], 0)
        self.assertEqual(report["applications_pending_approval"], 1)
        self.assertEqual(report["pending_approval_jobs"][0]["reason"], "user_authorization_required")

        # Freshly discovered unapproved job also safely enters pending_approval instead of blind auto-submit.
        raw_unreviewed = _make_raw_job("remotive", "auth-2", "Senior Backend Engineer", company="Unreviewed Co")
        _seed_structured_analysis(self.user, raw_unreviewed)
        rule = get_or_create_batch_rule(self.user)
        rule.require_user_authorization = False
        rule.save()
        conn2 = _FakeDiscoveryConnector("remotive", [raw_unreviewed])
        with patch("apps.jobs.discovery.get_connector", return_value=conn2):
            batch.status = ApplicationBatch.STATUS_COMPLETED
            batch.expires_at = timezone.now() - timedelta(minutes=1)
            batch.save(update_fields=["status", "expires_at"])
            batch2 = create_batch(self.user, sources=["remotive"], auto_authorize_stage_1=True)
            run_batch_stage_1(str(batch2.id), runner=_ok_submit_runner)
        report2 = build_batch_report(batch2)
        self.assertEqual(report2["applications_confirmed"], 0)
        self.assertEqual(report2["applications_pending_approval"], 1)
        self.assertEqual(report2["pending_approval_jobs"][0]["reason"], "preparation_not_ready")

    def test_stage_2_apply_selected_apply_all_skip_and_revalidation(self):
        rule = get_or_create_batch_rule(self.user)
        rule.max_applications_per_batch = 1
        rule.max_applications_per_day = 10
        rule.require_user_authorization = False
        rule.save()

        jobs = [
            _make_raw_job("remotive", "r1", "Senior Backend Engineer", company="One Corp", app_url="https://boards.greenhouse.io/one/jobs/1"),
            _make_raw_job("remotive", "r2", "Senior Backend Engineer", company="Two Corp", app_url="https://boards.greenhouse.io/two/jobs/2"),
            _make_raw_job("remotive", "r3", "Senior Backend Engineer", company="Three Corp", app_url="https://boards.greenhouse.io/three/jobs/3"),
        ]
        for rj in jobs:
            _seed_ready_discovered_job(self.user, rj, resume=self.resume, storage_root=self.tmp_dir.name)

        conn = _FakeDiscoveryConnector("remotive", jobs)
        with (
            patch("apps.jobs.discovery.get_connector", return_value=conn),
            patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")),
        ):
            batch = create_batch(self.user, sources=["remotive"])
            run_batch_stage_1(str(batch.id), runner=_ok_submit_runner)

            report1 = build_batch_report(batch)
            self.assertEqual(report1["applications_confirmed"], 1)
            self.assertEqual(report1["remaining_eligible_count"], 2)

            rem_items = report1["remaining_eligible_jobs"]
            expired_item_id = rem_items[0]["item_id"]
            valid_item_id = rem_items[1]["item_id"]
            CanonicalJob.objects.filter(pk=rem_items[0]["canonical_job_id"]).update(
                application_deadline=timezone.now() - timedelta(days=1)
            )

            # Selection above max_applications_per_batch rejected cleanly.
            over_res = self.client.post(
                f"/api/jobs/batches/{batch.id}/apply-selected/",
                {"item_ids": [expired_item_id, valid_item_id], "confirm_execution": True},
                format="json",
            )
            self.assertEqual(over_res.status_code, status.HTTP_400_BAD_REQUEST)

            # Valid Stage 2 item executes cleanly; remaining unchosen item becomes skipped.
            res_apply = apply_remaining_jobs(
                batch,
                decision=ApplicationBatch.DECISION_APPLY_SELECTED,
                item_ids=[valid_item_id],
                confirm_execution=True,
                runner=_ok_submit_runner,
            )
            self.assertEqual(res_apply["executed_count"], 1)

        batch.refresh_from_db()
        report2 = build_batch_report(batch)
        self.assertEqual(report2["applications_confirmed"], 2)
        self.assertEqual(report2["remaining_eligible_count"], 0)
        self.assertEqual(batch.status, ApplicationBatch.STATUS_COMPLETED)

        # Batch 2: verify expired item blocks execution + skip remaining finalizes cleanly!
        batch2_job1 = _make_raw_job("remotive", "r4", "Senior Backend Engineer", company="Four Corp", app_url="https://boards.greenhouse.io/four/jobs/4")
        batch2_job2 = _make_raw_job("remotive", "r5", "Senior Backend Engineer", company="Five Corp", app_url="https://boards.greenhouse.io/five/jobs/5")
        _seed_ready_discovered_job(self.user, batch2_job1, resume=self.resume, storage_root=self.tmp_dir.name)
        _seed_ready_discovered_job(self.user, batch2_job2, resume=self.resume, storage_root=self.tmp_dir.name)
        conn2 = _FakeDiscoveryConnector("remotive", [batch2_job1, batch2_job2])
        with (
            patch("apps.jobs.discovery.get_connector", return_value=conn2),
            patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")),
        ):
            batch2 = create_batch(self.user, sources=["remotive"])
            run_batch_stage_1(str(batch2.id), runner=_ok_submit_runner)

        rem2 = build_batch_report(batch2)["remaining_eligible_jobs"]
        self.assertEqual(len(rem2), 1)
        skip_res = self.client.post(f"/api/jobs/batches/{batch2.id}/skip-remaining/", {}, format="json")
        self.assertEqual(skip_res.status_code, status.HTTP_200_OK)
        self.assertEqual(skip_res.data["batch"]["status"], ApplicationBatch.STATUS_COMPLETED)
        self.assertIn("user_skipped_remaining", skip_res.data["report"]["skipped_reason_counts"])

    def test_stage_2_revalidation_blocks_expired_portal_session_and_stale_auth_hash(self):
        rule = get_or_create_batch_rule(self.user)
        rule.allowed_destinations = ["company_portal"]
        rule.require_user_authorization = True
        rule.save()

        PortalConnection.objects.create(
            user=self.user,
            portal="company_portal",
            portal_url="https://careers.example.com/apply",
            status=PortalConnection.STATUS_CONNECTED,
            encrypted_session_data=encrypt_session_payload({"cookies": [{"name": "sid", "value": "x", "domain": "careers.example.com"}]}),
            session_expires_at=timezone.now() + timedelta(hours=4),
        )

        cp_job = _create_job(
            self.user,
            title="Senior Backend Engineer",
            company="Example Corp",
            location="Remote",
            primary_source="company_portal",
            destination_type=CanonicalJob.DEST_EMPLOYER_CAREER,
            destination_source="company_portal",
            destination_connector="company_portal",
        )
        cp_job.application_url = "https://careers.example.com/apply/1"
        cp_job.save(update_fields=["application_url"])

        batch = ApplicationBatch.objects.create(
            user=self.user,
            status=ApplicationBatch.STATUS_STAGE_2_READY,
            rules_snapshot={
                "min_suitability_score": 0.0,
                "allowed_priorities": ["high", "medium", "low"],
                "max_applications_per_batch": 5,
                "max_applications_per_day": 10,
                "max_concurrent_executions": 2,
                "allowed_destinations": ["company_portal"],
                "require_user_authorization": False,
            },
        )
        ev, _ = request_job_evaluation(user=self.user, job=cp_job)
        run_job_evaluation(ev)
        prep = _prepare_ready_package(self.user, cp_job, resume=self.resume, storage_root=self.tmp_dir.name)
        item = ApplicationBatchItem.objects.create(
            batch=batch,
            user=self.user,
            canonical_job=cp_job,
            evaluation=ev,
            preparation=prep,
            eligibility_status=ev.eligibility_status,
            suitability_score=ev.suitability_score,
            priority_category=ev.priority_category,
            state=ApplicationBatchItem.STATE_REMAINING,
        )

        # Mismatched expected hash in Stage 2 must NOT auto-authorize!
        with patch(
            "apps.jobs.network._resolve_public_targets",
            return_value=("https://careers.example.com/apply/1", "careers.example.com", [("93.184.215.14", 2)]),
        ):
            res_stale = apply_remaining_jobs(
                batch,
                decision=ApplicationBatch.DECISION_APPLY_SELECTED,
                item_ids=[str(item.id)],
                confirm_execution=True,
                expected_hashes={str(item.id): "0" * 64},
                runner=_ok_submit_runner,
            )
            self.assertEqual(res_stale["executed_count"], 0)
            item.refresh_from_db()
            self.assertEqual(item.state, ApplicationBatchItem.STATE_PENDING_APPROVAL)
            self.assertEqual(item.skip_reason, "content_hash_mismatch")

            # Expire portal connection -> reset item back to remaining and attempt Stage 2 apply_all -> blocked!
            item.state = ApplicationBatchItem.STATE_REMAINING
            item.skip_reason = ""
            item.save(update_fields=["state", "skip_reason"])
            batch.status = ApplicationBatch.STATUS_STAGE_2_READY
            batch.save(update_fields=["status"])

            PortalConnection.objects.filter(user=self.user, portal="company_portal").update(
                status=PortalConnection.STATUS_EXPIRED,
            )
            res_exp = apply_remaining_jobs(
                batch,
                decision=ApplicationBatch.DECISION_APPLY_ALL,
                confirm_execution=True,
                runner=_ok_submit_runner,
            )
            self.assertEqual(res_exp["executed_count"], 0)
            item.refresh_from_db()
            self.assertEqual(item.state, ApplicationBatchItem.STATE_PENDING_APPROVAL)
            self.assertEqual(item.skip_reason, "portal_session_expired")

    def test_daily_application_limit_enforced_across_batches(self):
        rule = get_or_create_batch_rule(self.user)
        rule.max_applications_per_batch = 5
        rule.max_applications_per_day = 1
        rule.require_user_authorization = False
        rule.save()

        jobs = [
            _make_raw_job("remotive", "d1", "Senior Backend Engineer", company="DailyOne"),
            _make_raw_job("remotive", "d2", "Senior Backend Engineer", company="DailyTwo"),
        ]
        for rj in jobs:
            _seed_ready_discovered_job(self.user, rj, resume=self.resume, storage_root=self.tmp_dir.name)

        conn = _FakeDiscoveryConnector("remotive", jobs)
        with (
            patch("apps.jobs.discovery.get_connector", return_value=conn),
            patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")),
        ):
            batch = create_batch(self.user, sources=["remotive"])
            run_batch_stage_1(str(batch.id), runner=_ok_submit_runner)

        report = build_batch_report(batch)
        self.assertEqual(report["applications_confirmed"], 1)
        self.assertEqual(report["remaining_eligible_count"], 1)
        self.assertEqual(get_daily_quota_status(self.user)["remaining_today"], 0)

    def test_uncertain_protection_new_batch_block_recovery_and_cleanup_retention(self):
        rule = get_or_create_batch_rule(self.user)
        rule.require_user_authorization = False
        rule.save()

        raw = _make_raw_job("remotive", "u1", "Senior Backend Engineer", company="Timeout Corp")
        _seed_ready_discovered_job(self.user, raw, resume=self.resume, storage_root=self.tmp_dir.name)
        conn = _FakeDiscoveryConnector("remotive", [raw])
        with (
            patch("apps.jobs.discovery.get_connector", return_value=conn),
            patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")),
        ):
            batch = create_batch(self.user, sources=["remotive"])
            run_batch_stage_1(str(batch.id), runner=_uncertain_runner)

        batch.refresh_from_db()
        item = batch.items.get()
        self.assertEqual(item.state, ApplicationBatchItem.STATE_UNCERTAIN)
        self.assertTrue(item.retry_blocked)
        self.assertEqual(batch.status, ApplicationBatch.STATUS_PARTIAL)
        self.assertIsNone(batch.expires_at)

        res_new = self.client.post("/api/jobs/batches/", {"sources": ["remotive"]}, format="json")
        self.assertEqual(res_new.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(res_new.data["code"], "unresolved_executions_exist")

        res_del = self.client.delete(f"/api/jobs/batches/{batch.id}/")
        self.assertEqual(res_del.status_code, status.HTTP_409_CONFLICT)

        # Even if expires_at is artificially backdated, cleanup must protect uncertain submission evidence!
        ApplicationBatch.objects.filter(pk=batch.id).update(expires_at=timezone.now() - timedelta(days=5))
        cleanup_expired_batches(user=self.user)
        self.assertTrue(ApplicationBatch.objects.filter(pk=batch.id).exists())

        # Celery task must NEVER auto-retry uncertain item!
        self.assertEqual(execute_batch_item_task.run(str(batch.id), str(item.id)), ApplicationBatchItem.STATE_UNCERTAIN)

        # Resolve uncertain execution -> batch becomes cleanable once expired!
        resolve_uncertain_execution(item.execution, action="allow_retry", notes="Verified not received.")
        report_after = build_batch_report(batch)
        self.assertEqual(report_after["applications_uncertain"], 0)
        self.assertEqual(report_after["applications_pending_approval"], 1)

        ApplicationBatch.objects.filter(pk=batch.id).update(expires_at=timezone.now() - timedelta(minutes=1))
        DailyBatchQuota.objects.create(user=self.user, quota_date=timezone.localdate() - timedelta(days=5), attempts_count=3)
        cleaned = cleanup_expired_executions_task.run()
        self.assertGreaterEqual(cleaned, 1)
        self.assertFalse(ApplicationBatch.objects.filter(pk=batch.id).exists())
        self.assertFalse(DailyBatchQuota.objects.filter(user=self.user, quota_date__lt=timezone.localdate() - timedelta(days=2)).exists())

    def test_stage_2_apply_all_and_duplicate_submission_protection_on_rediscovery(self):
        rule = get_or_create_batch_rule(self.user)
        rule.max_applications_per_batch = 1
        rule.max_applications_per_day = 5
        rule.require_user_authorization = False
        rule.save()

        jobs = [
            _make_raw_job("remotive", "a1", "Senior Backend Engineer", company="ApplyOne", app_url="https://boards.greenhouse.io/applyone/jobs/1"),
            _make_raw_job("remotive", "a2", "Senior Backend Engineer", company="ApplyTwo", app_url="https://boards.greenhouse.io/applytwo/jobs/2"),
        ]
        for rj in jobs:
            _seed_ready_discovered_job(self.user, rj, resume=self.resume, storage_root=self.tmp_dir.name)

        conn = _FakeDiscoveryConnector("remotive", jobs)
        with (
            patch("apps.jobs.discovery.get_connector", return_value=conn),
            patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")),
        ):
            b1 = create_batch(self.user, sources=["remotive"])
            run_batch_stage_1(str(b1.id), runner=_ok_submit_runner)
            rep1 = build_batch_report(b1)
            self.assertEqual(rep1["applications_confirmed"], 1)
            self.assertEqual(rep1["remaining_eligible_count"], 1)

            res_all = apply_remaining_jobs(
                b1,
                decision=ApplicationBatch.DECISION_APPLY_ALL,
                confirm_execution=True,
                runner=_ok_submit_runner,
            )
            self.assertEqual(res_all["executed_count"], 1)
            rep2 = build_batch_report(b1)
            b1.refresh_from_db()
            self.assertEqual(rep2["applications_confirmed"], 2)
            self.assertEqual(rep2["remaining_eligible_count"], 0)
            self.assertEqual(b1.status, ApplicationBatch.STATUS_COMPLETED)

            # Re-discovering already-confirmed jobs in a new batch must skip them as already_confirmed!
            ApplicationBatch.objects.filter(pk=b1.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
            b2 = create_batch(self.user, sources=["remotive"])
            run_batch_stage_1(str(b2.id), runner=_ok_submit_runner)
            rep_b2 = build_batch_report(b2)
            self.assertEqual(rep_b2["applications_confirmed"], 0)
            self.assertEqual(rep_b2["skipped_reason_counts"].get("already_confirmed"), 2)

    def test_worker_crash_recovery_and_scheduled_batch_trigger(self):
        job = _create_job(self.user, title="Senior Backend Engineer", company="Crash Co", location="CrashCity")
        prep = _prepare_ready_package(self.user, job, resume=self.resume, storage_root=self.tmp_dir.name)
        live_hash = compute_execution_payload_hash(prep)
        ex = authorize_preparation_execution(prep, expected_content_hash=live_hash)
        ex.status = ApplicationExecution.STATUS_EXECUTING
        ex.execution_stage = "browser_running"
        ex.started_at = timezone.now() - timedelta(minutes=10)
        ex.save()
        ApplicationExecution.objects.filter(pk=ex.pk).update(updated_at=timezone.now() - timedelta(minutes=10))

        batch = ApplicationBatch.objects.create(
            user=self.user,
            status=ApplicationBatch.STATUS_EXECUTING_STAGE_1,
            started_at=timezone.now() - timedelta(minutes=15),
        )
        ApplicationBatch.objects.filter(pk=batch.pk).update(updated_at=timezone.now() - timedelta(minutes=15))
        ApplicationBatchItem.objects.create(
            batch=batch,
            user=self.user,
            canonical_job=job,
            preparation=prep,
            execution=ex,
            eligibility_status="eligible",
            priority_category="high",
            state=ApplicationBatchItem.STATE_EXECUTING,
        )

        recovered = recover_stale_batches(user=self.user)
        self.assertGreaterEqual(recovered, 1)
        batch.refresh_from_db()
        ex.refresh_from_db()
        self.assertEqual(ex.status, ApplicationExecution.STATUS_UNCERTAIN)
        self.assertEqual(batch.status, ApplicationBatch.STATUS_PARTIAL)
        self.assertIsNone(batch.expires_at)

        resolve_uncertain_execution(ex, action="allow_retry", notes="Verified.")
        rule_other = BatchAutomationRule.objects.create(
            user=self.other,
            schedule_enabled=True,
            schedule_interval_minutes=120,
            enabled_sources=["remotive"],
            next_batch_at=timezone.now() - timedelta(minutes=5),
        )
        with patch("apps.jobs.tasks.enqueue_batch_pipeline") as enq_mock:
            count = dispatch_due_batch_runs_task.run()
            self.assertEqual(count, 1)
            enq_mock.assert_called_once()
        rule_other.refresh_from_db()
        self.assertGreater(rule_other.next_batch_at, timezone.now())

        with patch("apps.jobs.batch.run_batch_stage_1", side_effect=SoftTimeLimitExceeded()):
            scheduled_batch = ApplicationBatch.objects.get(user=self.other)
            st = run_batch_pipeline_task.run(str(scheduled_batch.id))
            self.assertEqual(st, ApplicationBatch.STATUS_FAILED)

        # Verify execute_batch_item_task invokes Celery retry only on safe pre-submit concurrency_limit_reached.
        b_retry = ApplicationBatch.objects.create(user=self.other, status=ApplicationBatch.STATUS_EXECUTING_STAGE_2)
        it_retry = ApplicationBatchItem.objects.create(
            batch=b_retry,
            user=self.other,
            canonical_job=_create_job(self.other, title="Senior Backend Engineer", company="RetryCo", location="RetryCity"),
            eligibility_status="eligible",
            state=ApplicationBatchItem.STATE_EVALUATED,
        )
        with (
            patch("apps.jobs.batch.execute_batch_item", return_value=(it_retry, "concurrency_limit_reached")),
            patch.object(execute_batch_item_task, "retry", side_effect=RuntimeError("celery_retry_triggered")) as retry_mock,
        ):
            with self.assertRaises(RuntimeError):
                execute_batch_item_task.run(str(b_retry.id), str(it_retry.id))
            retry_mock.assert_called_once()

    def test_batch_cancellation_protects_live_execution_and_skips_unstarted(self):
        job_running = _create_job(self.user, title="Senior Backend Engineer", company="LiveOne", location="CityA")
        job_rem = _create_job(self.user, title="Senior Backend Engineer", company="WaitTwo", location="CityB")
        prep = _prepare_ready_package(self.user, job_running, resume=self.resume, storage_root=self.tmp_dir.name)
        live_hash = compute_execution_payload_hash(prep)
        ex = authorize_preparation_execution(prep, expected_content_hash=live_hash)
        ex.status = ApplicationExecution.STATUS_EXECUTING
        ex.execution_stage = "browser_running"
        ex.started_at = timezone.now()
        ex.save()

        batch = ApplicationBatch.objects.create(
            user=self.user,
            status=ApplicationBatch.STATUS_EXECUTING_STAGE_1,
            started_at=timezone.now(),
        )
        live_item = ApplicationBatchItem.objects.create(
            batch=batch,
            user=self.user,
            canonical_job=job_running,
            preparation=prep,
            execution=ex,
            eligibility_status="eligible",
            state=ApplicationBatchItem.STATE_EXECUTING,
        )
        rem_item = ApplicationBatchItem.objects.create(
            batch=batch,
            user=self.user,
            canonical_job=job_rem,
            eligibility_status="eligible",
            state=ApplicationBatchItem.STATE_REMAINING,
        )

        res = self.client.post(f"/api/jobs/batches/{batch.id}/cancel/", {}, format="json")
        self.assertEqual(res.status_code, status.HTTP_202_ACCEPTED)
        live_item.refresh_from_db()
        rem_item.refresh_from_db()
        self.assertEqual(live_item.state, ApplicationBatchItem.STATE_EXECUTING)
        self.assertEqual(rem_item.state, ApplicationBatchItem.STATE_SKIPPED)
        self.assertEqual(rem_item.skip_reason, "batch_cancelled")


@override_settings(GEMINI_API_KEY="", GROQ_API_KEY="")
class Phase11ConcurrencySafetyTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.storage_patch = override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name)
        self.storage_patch.enable()
        self.user = User.objects.create_user(email="conc@example.com", password="StrongPassword!1", is_email_verified=True)
        _create_verified_profile(self.user)
        self.resume = _create_resume(
            self.user,
            title="Concurrency Resume",
            raw_text="Aayush Engineer Python Django PostgreSQL",
            skills=["Python", "Django", "PostgreSQL"],
            is_preferred=True,
        )
        from apps.resumes.storage import LocalResumeStorage

        LocalResumeStorage(self.tmp_dir.name).save(
            self.resume.storage_key,
            b"%PDF-1.4\nResume bytes",
            "application/pdf",
        )

    def tearDown(self):
        self.storage_patch.disable()
        self.tmp_dir.cleanup()

    def test_concurrent_batch_creation_only_allows_one(self):
        def _attempt_create(_):
            try:
                batch = create_batch(self.user, sources=["remotive"])
                return ("ok", str(batch.id))
            except BatchError as exc:
                return ("conflict", exc.code)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_attempt_create, range(4)))

        ok_results = [r for r in results if r[0] == "ok"]
        conflict_results = [r for r in results if r[0] == "conflict"]
        self.assertEqual(len(ok_results), 1)
        self.assertEqual(len(conflict_results), 3)
        self.assertEqual(ApplicationBatch.objects.filter(user=self.user).count(), 1)

    def test_concurrent_execution_respects_daily_and_concurrency_limits(self):
        rule = get_or_create_batch_rule(self.user)
        rule.max_applications_per_batch = 5
        rule.max_applications_per_day = 2
        rule.max_concurrent_executions = 1
        rule.require_user_authorization = False
        rule.save()

        batch = ApplicationBatch.objects.create(
            user=self.user,
            status=ApplicationBatch.STATUS_STAGE_2_READY,
            rules_snapshot={
                "min_suitability_score": 0.0,
                "allowed_priorities": ["high", "medium", "low"],
                "max_applications_per_batch": 5,
                "max_applications_per_day": 2,
                "max_concurrent_executions": 1,
                "allowed_destinations": ["greenhouse", "lever"],
                "require_user_authorization": False,
            },
        )
        items = []
        for idx in range(4):
            job = _create_job(self.user, title="Senior Backend Engineer", company=f"ConcCorp{idx}", location=f"City{idx}")
            ev, _ = request_job_evaluation(user=self.user, job=job)
            run_job_evaluation(ev)
            prep = _prepare_ready_package(self.user, job, resume=self.resume, storage_root=self.tmp_dir.name)
            it = ApplicationBatchItem.objects.create(
                batch=batch,
                user=self.user,
                canonical_job=job,
                evaluation=ev,
                preparation=prep,
                eligibility_status="eligible",
                suitability_score=ev.suitability_score,
                priority_category="high",
                state=ApplicationBatchItem.STATE_REMAINING,
            )
            items.append(it)

        def _dispatch(it):
            from .batch import execute_batch_item

            try:
                return execute_batch_item(
                    batch,
                    it,
                    allow_auto_authorize=True,
                    runner=_ok_submit_runner,
                )[1]
            finally:
                connections.close_all()

        with (
            patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")),
            ThreadPoolExecutor(max_workers=4) as pool,
        ):
            _ = list(pool.map(_dispatch, items))

        quota = get_daily_quota_status(self.user, rule=rule)
        self.assertLessEqual(quota["used_today"], 2)
        confirmed_cnt = ApplicationBatchItem.objects.filter(
            batch=batch,
            state=ApplicationBatchItem.STATE_CONFIRMED,
        ).count()
        self.assertLessEqual(confirmed_cnt, 2)


@override_settings(GEMINI_API_KEY="", GROQ_API_KEY="")
class Phase11ScheduledStage1AuthTests(APITestCase):
    """Focused verification of scheduled Stage 1 authorization modes (Mode A vs Mode B)."""

    def setUp(self):
        cache.clear()
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.storage_patch = override_settings(PRIVATE_STORAGE_ROOT=self.tmp_dir.name)
        self.storage_patch.enable()

        self.user = User.objects.create_user(email="sched.batch@example.com", password="StrongPassword!1", is_email_verified=True)
        _create_verified_profile(self.user)
        DiscoverySchedule.objects.create(user=self.user, run_ai_analysis=True)
        self.resume = _create_resume(
            self.user,
            title="Scheduled Verified Resume",
            raw_text="Aayush Engineer Python Django PostgreSQL FinScale Corp B.Tech Computer Science",
            skills=["Python", "Django", "PostgreSQL", "Docker"],
            is_preferred=True,
        )
        from apps.resumes.storage import LocalResumeStorage

        LocalResumeStorage(self.tmp_dir.name).save(
            self.resume.storage_key,
            b"%PDF-1.4\nValid verified PDF resume bytes",
            "application/pdf",
        )

    def tearDown(self):
        self.storage_patch.disable()
        self.tmp_dir.cleanup()

    def test_mode_a_scheduled_requires_explicit_user_authorization(self):
        raw_ready = _make_raw_job("remotive", "sched-a-1", "Senior Backend Engineer", company="SchedAuthCo")
        job_ready = _seed_ready_discovered_job(self.user, raw_ready, resume=self.resume, storage_root=self.tmp_dir.name)
        BatchAutomationRule.objects.create(
            user=self.user,
            schedule_enabled=True,
            schedule_interval_minutes=120,
            enabled_sources=["remotive"],
            require_user_authorization=True,
            next_batch_at=timezone.now() - timedelta(minutes=2),
        )
        conn = _FakeDiscoveryConnector("remotive", [raw_ready])

        with (
            patch("apps.jobs.tasks.enqueue_batch_pipeline") as enq_mock,
            patch("apps.jobs.discovery.get_connector", return_value=conn),
        ):
            dispatched = dispatch_due_batch_runs_task.run()
            self.assertEqual(dispatched, 1)
            enq_mock.assert_called_once()
            batch = ApplicationBatch.objects.get(user=self.user)
            self.assertEqual(batch.trigger_type, ApplicationBatch.TRIGGER_SCHEDULED)
            self.assertFalse(batch.stage_1_auto_authorized)
            run_batch_stage_1(str(batch.id), runner=_ok_submit_runner)

        report = build_batch_report(batch)
        self.assertEqual(report["applications_confirmed"], 0)
        self.assertEqual(report["applications_pending_approval"], 1)
        self.assertEqual(report["pending_approval_jobs"][0]["reason"], "user_authorization_required")
        self.assertEqual(ApplicationExecution.objects.filter(canonical_job=job_ready).count(), 0)

        # After user explicitly authorizes on Preparation page, next execution succeeds!
        prep = ApplicationPreparation.objects.get(user=self.user, canonical_job=job_ready)
        live_hash = compute_execution_payload_hash(prep)
        ex = authorize_preparation_execution(prep, expected_content_hash=live_hash)
        from .execution import start_application_execution

        start_application_execution(prep, expected_content_hash=live_hash)
        with patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")):
            run_application_execution(str(ex.id), runner=_ok_submit_runner)
        ex.refresh_from_db()
        self.assertEqual(ex.status, ApplicationExecution.STATUS_CONFIRMED)
        self.assertFalse(ex.is_authorized)
        self.assertEqual(ex.authorized_payload_hash, "")

    def test_mode_b_unattended_scheduled_safety_and_fresh_hash_auth(self):
        rule = BatchAutomationRule.objects.create(
            user=self.user,
            schedule_enabled=True,
            schedule_interval_minutes=120,
            enabled_sources=["remotive", "linkedin"],
            allowed_destinations=["greenhouse", "lever", "company_portal"],
            max_applications_per_batch=5,
            max_applications_per_day=5,
            max_concurrent_executions=2,
            require_user_authorization=False,
            next_batch_at=timezone.now() - timedelta(minutes=2),
        )

        # 1. Valid non-sensitive READY high-priority job -> must obtain fresh single-use auth & confirm
        raw_ok = _make_raw_job("remotive", "sb-ok", "Senior Backend Engineer", company="AutoOkCo")
        job_ok = _seed_ready_discovered_job(self.user, raw_ok, resume=self.resume, storage_root=self.tmp_dir.name)

        # 2. Brand-new unreviewed job (drafted answers unapproved) -> MUST pause pending_approval
        raw_new = _make_raw_job("remotive", "sb-new", "Senior Backend Engineer", company="AutoNewCo")
        _seed_structured_analysis(self.user, raw_new)

        # 3. Individually approved sensitive job WITHOUT Phase 10 sensitive_acknowledged -> MUST pause
        raw_sens = _make_raw_job(
            "remotive",
            "sb-sens",
            "Senior Backend Engineer",
            company="AutoSensCo",
            description=(
                "Hiring Senior Backend Engineer at AutoSensCo. Build APIs and services. "
                "Mandatory required skills: Python, Django, PostgreSQL. Requires Bachelor CS and 2+ yrs exp. "
                "Requires visa sponsorship confirmation."
            ),
        )
        job_sens = _seed_ready_discovered_job(self.user, raw_sens, resume=self.resume, storage_root=self.tmp_dir.name)

        # 4. Pre-authorized job whose authorized_payload_hash drifted without signal -> MUST invalidate & pause
        raw_drift = _make_raw_job("remotive", "sb-drift", "Senior Backend Engineer", company="AutoDriftCo")
        job_drift = _seed_ready_discovered_job(self.user, raw_drift, resume=self.resume, storage_root=self.tmp_dir.name)
        prep_drift = ApplicationPreparation.objects.get(user=self.user, canonical_job=job_drift)
        live_drift_hash = compute_execution_payload_hash(prep_drift)
        ex_drift = authorize_preparation_execution(prep_drift, expected_content_hash=live_drift_hash)
        # Simulate direct DB drift in authorized_payload_hash (bypassing signal)
        ApplicationExecution.objects.filter(pk=ex_drift.pk).update(authorized_payload_hash="f" * 64)

        # 5. Expired portal session on company_portal -> MUST pause cleanly
        PortalConnection.objects.create(
            user=self.user,
            portal="company_portal",
            portal_url="https://careers.example.com/apply",
            status=PortalConnection.STATUS_EXPIRED,
        )
        raw_exp = _make_raw_job(
            "remotive",
            "sb-exp",
            "Senior Backend Engineer",
            company="AutoExpCo",
            app_url="https://careers.example.com/apply/77",
        )
        CanonicalJob_exp = _seed_ready_discovered_job(self.user, raw_exp, resume=self.resume, storage_root=self.tmp_dir.name)
        CanonicalJob.objects.filter(pk=CanonicalJob_exp.pk).update(
            destination_type=CanonicalJob.DEST_EMPLOYER_CAREER,
            destination_source="company_portal",
            destination_connector="company_portal",
        )

        # 6. Unsupported LinkedIn job -> MUST skip cleanly
        raw_unsupp = _make_raw_job(
            "linkedin",
            "sb-li",
            "Senior Backend Engineer",
            company="AutoUnsuppCo",
            app_url="https://www.linkedin.com/jobs/view/9876",
        )
        _seed_ready_discovered_job(self.user, raw_unsupp, resume=self.resume, storage_root=self.tmp_dir.name)

        connectors = {
            "remotive": _FakeDiscoveryConnector("remotive", [raw_ok, raw_new, raw_sens, raw_drift, raw_exp]),
            "linkedin": _FakeDiscoveryConnector("linkedin", [raw_unsupp]),
        }

        with (
            patch("apps.jobs.tasks.enqueue_batch_pipeline"),
            patch("apps.jobs.discovery.get_connector", side_effect=lambda k: connectors[k]),
            patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")),
            patch(
                "apps.jobs.network._resolve_public_targets",
                side_effect=lambda u: (u, __import__("urllib.parse").parse.urlsplit(u).hostname or "example.com", [("93.184.215.14", 2)]),
            ),
        ):
            self.assertEqual(dispatch_due_batch_runs_task.run(), 1)
            batch = ApplicationBatch.objects.get(user=self.user)
            run_batch_stage_1(str(batch.id), runner=_ok_submit_runner)

        report = build_batch_report(batch)
        self.assertEqual(report["applications_confirmed"], 1)
        self.assertEqual(report["confirmed_jobs"][0]["canonical_job_id"], str(job_ok.id))

        # Verify single-use authorization on confirmed job was consumed and cannot be reused!
        ex_ok = ApplicationExecution.objects.get(canonical_job=job_ok)
        self.assertFalse(ex_ok.is_authorized)
        self.assertEqual(ex_ok.authorized_payload_hash, "")
        self.assertEqual(ex_ok.execution_attempt_count, 1)
        with self.assertRaises(ExecutionPreconditionError):
            start_application_execution(ex_ok.preparation)

        # Verify sensitive, new/unreviewed, hash-drifted, and expired portal session ALL paused in pending_approval
        pending_by_job = {p["canonical_job_id"]: p["reason"] for p in report["pending_approval_jobs"]}
        self.assertEqual(pending_by_job[str(job_sens.id)], "sensitive_acknowledgment_required")
        self.assertEqual(pending_by_job[str(job_drift.id)], "authorization_invalidated")
        self.assertEqual(pending_by_job[str(CanonicalJob_exp.id)], "portal_session_expired")
        self.assertEqual(report["applications_pending_approval"], 4)  # + AutoNewCo (preparation_not_ready)
        ex_drift.refresh_from_db()
        self.assertFalse(ex_drift.is_authorized)
        self.assertEqual(ex_drift.failure_category, "authorization_invalidated")

        # Unsupported destination skipped honestly
        self.assertEqual(report["skipped_reason_counts"].get("unsupported_destination"), 1)

        # Daily quota & concurrency check on a second scheduled dispatch + uncertain protection:
        # First mark AutoOkCo uncertain manually to test scheduled uncertain protection!
        ApplicationExecution.objects.filter(pk=ex_ok.pk).update(
            status=ApplicationExecution.STATUS_UNCERTAIN,
            retry_blocked=True,
            expires_at=None,
        )
        rule.refresh_from_db()
        rule.next_batch_at = timezone.now() - timedelta(minutes=1)
        rule.save(update_fields=["next_batch_at"])
        self.assertEqual(dispatch_due_batch_runs_task.run(), 0)

    def test_mode_b_scheduled_respects_daily_quota_and_active_concurrency_slot(self):
        rule = BatchAutomationRule.objects.create(
            user=self.user,
            schedule_enabled=True,
            schedule_interval_minutes=120,
            enabled_sources=["remotive"],
            max_applications_per_batch=5,
            max_applications_per_day=2,
            max_concurrent_executions=1,
            require_user_authorization=False,
            next_batch_at=timezone.now() - timedelta(minutes=2),
        )
        r1 = _make_raw_job("remotive", "cap-1", "Senior Backend Engineer", company="CapOne")
        r2 = _make_raw_job("remotive", "cap-2", "Senior Backend Engineer", company="CapTwo")
        r3 = _make_raw_job("remotive", "cap-3", "Senior Backend Engineer", company="CapThree")
        j1 = _seed_ready_discovered_job(self.user, r1, resume=self.resume, storage_root=self.tmp_dir.name)
        j2 = _seed_ready_discovered_job(self.user, r2, resume=self.resume, storage_root=self.tmp_dir.name)
        j3 = _seed_ready_discovered_job(self.user, r3, resume=self.resume, storage_root=self.tmp_dir.name)

        # Consume 1 daily slot beforehand AND simulate 1 active slot blocking j2 initially
        DailyBatchQuota.objects.create(user=self.user, quota_date=timezone.localdate(), attempts_count=1)
        prep_other = ApplicationPreparation.objects.get(user=self.user, canonical_job=j2)
        h2 = compute_execution_payload_hash(prep_other)
        ex_busy = authorize_preparation_execution(prep_other, expected_content_hash=h2)
        ex_busy.status = ApplicationExecution.STATUS_EXECUTING
        ex_busy.started_at = timezone.now()
        ex_busy.save()

        # When ex_busy is EXECUTING, create_batch itself refuses overwriting live executions!
        self.assertEqual(dispatch_due_batch_runs_task.run(), 0)
        # Clear ex_busy -> only 1 daily slot left -> batch confirms 1 and leaves remaining cleanly
        ex_busy.delete()
        rule.refresh_from_db()
        rule.next_batch_at = timezone.now() - timedelta(minutes=1)
        rule.save(update_fields=["next_batch_at"])

        conn = _FakeDiscoveryConnector("remotive", [r1, r2, r3])
        with (
            patch("apps.jobs.tasks.enqueue_batch_pipeline"),
            patch("apps.jobs.discovery.get_connector", return_value=conn),
            patch.object(GreenhouseSubmissionConnector, "check_job_availability", return_value=(True, "")),
        ):
            self.assertEqual(dispatch_due_batch_runs_task.run(), 1)
            batch = ApplicationBatch.objects.get(user=self.user)
            run_batch_stage_1(str(batch.id), runner=_ok_submit_runner)

        report = build_batch_report(batch)
        self.assertEqual(report["applications_confirmed"], 1)
        self.assertEqual(report["remaining_eligible_count"], 2)
        self.assertEqual(get_daily_quota_status(self.user)["used_today"], 2)
        self.assertEqual(get_daily_quota_status(self.user)["remaining_today"], 0)
        self.assertEqual(ApplicationExecution.objects.filter(canonical_job__in=[j1, j2, j3]).count(), 1)
