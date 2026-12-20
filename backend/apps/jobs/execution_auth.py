import logging
from typing import Any
import urllib.parse

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_delete, post_save
from django.utils import timezone

from apps.candidates.models import (
    CandidateProfile,
    Certification,
    Education,
    Experience,
    Internship,
    Language,
    Project,
    Skill,
)
from apps.portals.models import PortalConnection, PortalResumeState
from apps.resumes.models import Resume
from apps.resumes.storage import ResumeStorageError, get_resume_storage

from .application_answers import compute_answer_text_hash
from .connectors.company_portal import _detect_board_provider
from .evaluation_evidence import _sha256_json
from .models import (
    ApplicationAnswer,
    ApplicationExecution,
    ApplicationFieldMapping,
    ApplicationPreparation,
    CanonicalJob,
    JobEvaluation,
    TailoredResume,
)
from .network import UnsafeURLError, host_matches_domain, validate_public_https_url
from .preparation import (
    compute_portal_state_hash,
    compute_preparation_input_state,
    compute_preparation_profile_hash,
    compute_preparation_readiness,
    resolve_portal_connection_for_job,
)

logger = logging.getLogger(__name__)

UNSUPPORTED_ATS_HOSTS = {
    "ashby",
    "workday",
    "smartrecruiters",
    "icims",
    "workable",
    "breezy",
}
UNSUPPORTED_PORTALS = {"naukri", "wellfound", "instahyre", "linkedin", "indeed"}
EXECUTION_LOCK_STALE_SECONDS = 180


class ExecutionPreconditionError(Exception):
    def __init__(
        self,
        message: str,
        *,
        code: str = "precondition_failed",
        http_status: int = 409,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.details = details or {}


def resolve_destination_connector_info(job: CanonicalJob) -> dict[str, str]:
    """Determine submission connector honestly from destination metadata (never assumption from discovery source)."""
    target_url = (job.application_url or job.canonical_url or "").strip()
    dest_source = (job.destination_source or "").strip().lower()
    dest_type = (job.destination_type or CanonicalJob.DEST_UNKNOWN).strip().lower()
    dest_conn = (job.destination_connector or "").strip().lower()

    if not target_url:
        return {
            "connector": "unsupported",
            "support_level": ApplicationExecution.SUPPORT_UNSUPPORTED,
            "target_url": "",
            "reason": "Job has no verified application URL.",
        }

    try:
        validate_public_https_url(target_url)
    except UnsafeURLError as exc:
        return {
            "connector": "unsupported",
            "support_level": ApplicationExecution.SUPPORT_UNSUPPORTED,
            "target_url": target_url,
            "reason": f"Application destination URL failed security validation: {exc}",
        }

    provider, _slug, _region = _detect_board_provider(target_url)
    if provider == "greenhouse" or dest_source == "greenhouse":
        return {
            "connector": "greenhouse",
            "support_level": ApplicationExecution.SUPPORT_SUPPORTED,
            "target_url": target_url,
            "reason": "Greenhouse hosted application form supported via isolated browser worker.",
        }
    if provider == "lever" or dest_source == "lever":
        return {
            "connector": "lever",
            "support_level": ApplicationExecution.SUPPORT_SUPPORTED,
            "target_url": target_url,
            "reason": "Lever hosted application form supported via isolated browser worker.",
        }

    if dest_source in UNSUPPORTED_PORTALS or (
        dest_type == CanonicalJob.DEST_SAME_PORTAL and (job.primary_source or "").lower() in UNSUPPORTED_PORTALS
    ):
        portal_name = (dest_source or job.primary_source or "portal").title()
        return {
            "connector": dest_source or (job.primary_source or "unsupported").lower(),
            "support_level": ApplicationExecution.SUPPORT_UNSUPPORTED,
            "target_url": target_url,
            "reason": (
                f"{portal_name} native submission automation is unsupported due to portal access controls, "
                "CAPTCHA/MFA gates, and Terms of Service restrictions. Apply manually using your prepared package."
            ),
        }

    if dest_source in UNSUPPORTED_ATS_HOSTS:
        return {
            "connector": dest_source,
            "support_level": ApplicationExecution.SUPPORT_UNSUPPORTED,
            "target_url": target_url,
            "reason": (
                f"{dest_source.title()} external ATS workflow is not verified for unattended automation yet. "
                "Use your downloaded tailored resume and drafted answers directly on the employer page."
            ),
        }

    if dest_type == CanonicalJob.DEST_EMPLOYER_CAREER or dest_conn == "company_portal":
        return {
            "connector": "company_portal",
            "support_level": ApplicationExecution.SUPPORT_ASSISTED,
            "target_url": target_url,
            "reason": (
                "Employer career portal supports Playwright form inspection and standard field filling; "
                "pauses automatically for CAPTCHA, login walls, or unfamiliar mandatory controls."
            ),
        }

    return {
        "connector": dest_source or "unsupported",
        "support_level": ApplicationExecution.SUPPORT_UNSUPPORTED,
        "target_url": target_url,
        "reason": "Destination platform does not have a verified application connector.",
    }


def destination_matches_url(job: CanonicalJob, actual_url: str) -> bool:
    expected = (job.application_url or job.canonical_url or "").strip()
    if not expected or not actual_url:
        return False
    expected_info = resolve_destination_connector_info(job)
    exp_host = (urllib.parse.urlsplit(expected).hostname or "").lower()
    act_host = (urllib.parse.urlsplit(actual_url).hostname or "").lower()
    if not exp_host or not act_host:
        return False
    if exp_host == act_host:
        return True
    exp_connector = expected_info["connector"]
    if exp_connector == "greenhouse" and host_matches_domain(act_host, ("greenhouse.io",)):
        return True
    if exp_connector == "lever" and host_matches_domain(act_host, ("lever.co",)):
        return True
    return False


def compute_execution_payload_hash(preparation: ApplicationPreparation) -> str:
    """Compute a deterministic hash over every material item submitted in this application."""
    job = preparation.canonical_job
    profile_hash = compute_preparation_profile_hash(preparation.user)
    conn = preparation.portal_connection or resolve_portal_connection_for_job(preparation.user, job)
    portal_hash = compute_portal_state_hash(conn)

    tailored = preparation.tailored_resume
    selected_resume = preparation.selected_resume
    if preparation.use_tailored_resume and tailored is not None:
        resume_sig = {
            "mode": "tailored",
            "tailored_id": str(tailored.id),
            "source_resume_id": str(tailored.source_resume_id) if tailored.source_resume_id else "",
            "is_approved": bool(tailored.is_approved),
            "content_hash": tailored.content_hash,
            "approved_content_hash": tailored.approved_content_hash,
            "storage_key": tailored.storage_key,
        }
    elif selected_resume is not None:
        resume_sig = {
            "mode": "library",
            "resume_id": str(selected_resume.id),
            "title": selected_resume.title,
            "file_format": selected_resume.file_format,
            "file_size": selected_resume.file_size,
            "storage_key": selected_resume.storage_key,
            "processing_status": selected_resume.processing_status,
        }
    else:
        resume_sig = {"mode": "none"}

    mappings_sig = [
        {
            "field_key": m.field_key,
            "display_value": (m.display_value or "").strip(),
            "is_required": bool(m.is_required),
            "is_sensitive": bool(m.is_sensitive),
            "is_approved": bool(m.is_approved),
            "verification_status": m.verification_status,
        }
        for m in ApplicationFieldMapping.objects.filter(preparation=preparation).order_by(
            "display_order", "field_key", "id"
        )
    ]

    answers_sig = [
        {
            "question_key": a.question_key,
            "question_text": (a.question_text or "").strip(),
            "effective_answer": a.effective_answer,
            "status": a.status,
            "is_sensitive": bool(a.is_sensitive),
            "is_approved": bool(a.is_approved),
            "approved_text_hash": a.approved_text_hash,
        }
        for a in ApplicationAnswer.objects.filter(preparation=preparation).order_by(
            "display_order", "created_at", "id"
        )
    ]

    dest_info = resolve_destination_connector_info(job)
    return _sha256_json(
        {
            "job_id": str(job.id),
            "application_url": (job.application_url or job.canonical_url or "").strip(),
            "destination_type": job.destination_type,
            "destination_source": job.destination_source,
            "destination_connector": dest_info["connector"],
            "description_hash": job.description_hash,
            "profile_hash": profile_hash,
            "portal_hash": portal_hash,
            "resume": resume_sig,
            "field_mappings": mappings_sig,
            "answers": answers_sig,
        }
    )


def preparation_requires_sensitive_ack(preparation: ApplicationPreparation) -> bool:
    has_sens_field = ApplicationFieldMapping.objects.filter(
        preparation=preparation,
        is_sensitive=True,
    ).filter(is_required=True).exists() or any(
        bool((m.display_value or "").strip())
        for m in ApplicationFieldMapping.objects.filter(preparation=preparation, is_sensitive=True)
    )
    if has_sens_field:
        return True
    return ApplicationAnswer.objects.filter(preparation=preparation, is_sensitive=True).exists()


def _assert_individual_sensitive_approvals(preparation: ApplicationPreparation) -> None:
    """Enforce Phase 9 per-declaration approvals so general acknowledgment can never replace them."""
    for mapping in ApplicationFieldMapping.objects.filter(
        preparation=preparation,
        is_sensitive=True,
    ).order_by("display_order", "field_key"):
        val = (mapping.display_value or "").strip()
        if not mapping.is_required and not val:
            continue
        if not val:
            raise ExecutionPreconditionError(
                f"Provide sensitive declaration '{mapping.field_label}' before execution.",
                code="sensitive_declaration_unapproved",
            )
        if not mapping.is_approved:
            raise ExecutionPreconditionError(
                f"Approve sensitive declaration '{mapping.field_label}' explicitly before execution.",
                code="sensitive_declaration_unapproved",
            )

    for ans in ApplicationAnswer.objects.filter(
        preparation=preparation,
        is_sensitive=True,
    ).order_by("display_order", "created_at"):
        text_val = ans.effective_answer
        hash_mismatch = bool(
            ans.approved_text_hash and ans.approved_text_hash != compute_answer_text_hash(text_val)
        )
        if not text_val or not ans.is_approved or hash_mismatch:
            raise ExecutionPreconditionError(
                f"Approve sensitive answer '{ans.question_text[:60]}' explicitly before execution.",
                code="sensitive_declaration_unapproved",
            )


def read_approved_resume_bytes(preparation: ApplicationPreparation) -> tuple[bytes, str, str]:
    """Read approved resume artifact bytes cleanly for submission without touching Resume Library originals."""
    if preparation.use_tailored_resume and preparation.tailored_resume is not None:
        tailored = preparation.tailored_resume
        if (
            not tailored.is_approved
            or not tailored.approved_content_hash
            or tailored.content_hash != tailored.approved_content_hash
        ):
            raise ExecutionPreconditionError(
                "Selected tailored resume approval is missing or invalidated after edits.",
                code="invalid_resume_approval",
            )
        if tailored.storage_key:
            try:
                content = get_resume_storage(tailored.storage_backend or None).read(tailored.storage_key)
                fmt = "pdf" if tailored.storage_key.lower().endswith(".pdf") else "docx"
                return content, f"tailored_resume_v{tailored.version_number}.{fmt}", fmt
            except ResumeStorageError as exc:
                raise ExecutionPreconditionError(
                    "Approved tailored resume file is unavailable in private storage.",
                    code="missing_resume_file",
                ) from exc
        raise ExecutionPreconditionError(
            "Approved tailored resume has no stored export file.",
            code="missing_resume_file",
        )

    resume = preparation.selected_resume
    if resume is None:
        raise ExecutionPreconditionError("No resume is selected for this preparation.", code="missing_resume")
    if resume.processing_status != Resume.STATUS_COMPLETED:
        raise ExecutionPreconditionError("Selected resume has not finished processing.", code="resume_not_ready")

    try:
        content = get_resume_storage(resume.storage_backend or None).read(resume.storage_key)
    except ResumeStorageError as exc:
        raise ExecutionPreconditionError(
            "Selected resume file could not be read from private storage.",
            code="missing_resume_file",
        ) from exc

    safe_ext = "pdf" if resume.file_format == Resume.FORMAT_PDF else "docx"
    return content, resume.original_filename or f"resume.{safe_ext}", safe_ext


def revalidate_execution_readiness_and_auth(
    preparation: ApplicationPreparation,
    execution: ApplicationExecution | None = None,
    *,
    require_authorization: bool = True,
    verify_resume_bytes: bool = False,
    persist_readiness: bool = True,
) -> dict[str, Any]:
    """Strictly verify all Phase 9 readiness gates, job validity, and exact payload authorization."""
    job = CanonicalJob.objects.select_related("analysis").filter(pk=preparation.canonical_job_id).first()
    if job is None:
        raise ExecutionPreconditionError("Target job record no longer exists.", code="job_missing")
    preparation.canonical_job = job

    now = timezone.now()
    if job.application_deadline is not None and job.application_deadline <= now:
        raise ExecutionPreconditionError(
            "Application deadline for this job has passed.",
            code="job_expired",
        )

    current_inputs = compute_preparation_input_state(preparation.user, job)
    is_stale = preparation.status == ApplicationPreparation.STATUS_STALE or (
        bool(preparation.input_signature) and preparation.input_signature != current_inputs["input_signature"]
    )
    if is_stale:
        raise ExecutionPreconditionError(
            "Application preparation is stale after profile, resume, job, or portal changes. Refresh preparation first.",
            code="stale_preparation",
        )

    compute_preparation_readiness(preparation, persist=persist_readiness)
    if persist_readiness:
        preparation.refresh_from_db()

    if (
        preparation.evaluation is None
        or preparation.evaluation.status != JobEvaluation.STATUS_COMPLETED
        or preparation.evaluation.eligibility_status != JobEvaluation.ELIGIBILITY_ELIGIBLE
    ):
        raise ExecutionPreconditionError(
            "Job eligibility must be 'eligible' before submission execution.",
            code="ineligible_job",
        )

    _assert_individual_sensitive_approvals(preparation)

    if preparation.status != ApplicationPreparation.STATUS_READY:
        reasons = (
            (preparation.blockers or [])
            + (preparation.conflicts or [])
            + (preparation.missing_items or [])
            + (preparation.required_approvals or [])
        )
        raise ExecutionPreconditionError(
            reasons[0] if reasons else f"Preparation status is '{preparation.status}', expected 'ready'.",
            code="preparation_not_ready",
            details={
                "status": preparation.status,
                "blockers": preparation.blockers,
                "conflicts": preparation.conflicts,
                "missing_items": preparation.missing_items,
                "required_approvals": preparation.required_approvals,
            },
        )

    dest_info = resolve_destination_connector_info(job)
    if not dest_info["target_url"]:
        raise ExecutionPreconditionError("Job has no valid HTTPS application destination URL.", code="invalid_destination")
    try:
        validate_public_https_url(dest_info["target_url"])
    except UnsafeURLError as exc:
        raise ExecutionPreconditionError(str(exc), code="unsafe_destination") from exc

    if verify_resume_bytes:
        read_approved_resume_bytes(preparation)

    payload_hash = compute_execution_payload_hash(preparation)
    if require_authorization:
        if execution is not None and not execution.is_authorized and execution.failure_category == "authorization_invalidated":
            raise ExecutionPreconditionError(
                "Application content changed after authorization. Review and authorize the updated package.",
                code="authorization_invalidated",
                details={"payload_hash": payload_hash},
            )
        if execution is None or not execution.is_authorized or not execution.authorized_payload_hash:
            raise ExecutionPreconditionError(
                "Explicit submission authorization is required before execution.",
                code="authorization_required",
                details={"payload_hash": payload_hash},
            )
        if execution.authorized_payload_hash != payload_hash:
            raise ExecutionPreconditionError(
                "Application content changed after authorization. Review and authorize the updated package.",
                code="authorization_invalidated",
                details={"payload_hash": payload_hash},
            )
        if preparation_requires_sensitive_ack(preparation) and not execution.sensitive_acknowledged:
            raise ExecutionPreconditionError(
                "Sensitive declaration acknowledgment is required.",
                code="sensitive_acknowledgment_required",
            )

    return {
        "payload_hash": payload_hash,
        "destination": dest_info,
        "requires_sensitive_ack": preparation_requires_sensitive_ack(preparation),
    }


@transaction.atomic
def recover_stale_application_executions(
    *,
    execution_id: str | None = None,
    user=None,
    stale_seconds: int = EXECUTION_LOCK_STALE_SECONDS,
) -> int:
    """Recover stale EXECUTING rows safely without ever overwriting newer terminal results."""
    now = timezone.now()
    stale_cutoff = now - timezone.timedelta(seconds=stale_seconds)
    qs = (
        ApplicationExecution.objects.select_for_update(of=("self",), skip_locked=True)
        .filter(status=ApplicationExecution.STATUS_EXECUTING)
        .filter(Q(started_at__lte=stale_cutoff) | Q(started_at__isnull=True, updated_at__lte=stale_cutoff))
    )
    if execution_id is not None:
        qs = qs.filter(pk=execution_id)
    if user is not None:
        qs = qs.filter(user=user)

    recovered = 0
    for ex in qs:
        if ex.status != ApplicationExecution.STATUS_EXECUTING:
            continue
        ev = dict(ex.submission_evidence or {})
        ev["recovered_at"] = now.isoformat()
        ev["recovered_from_stage"] = ex.execution_stage or "unknown"
        pre_browser = ex.execution_stage == "pre_browser"

        ex.is_authorized = False
        ex.authorized_payload_hash = ""
        ex.authorized_at = None
        ex.sensitive_acknowledged = False
        ex.submission_evidence = ev
        if pre_browser:
            ex.status = ApplicationExecution.STATUS_FAILED
            ex.retry_blocked = False
            ex.failure_category = "worker_aborted_pre_submit"
            ex.failure_message = "Execution worker stopped before browser navigation started; safe to retry."
            ex.expires_at = default_execution_expiry()
        else:
            ex.status = ApplicationExecution.STATUS_UNCERTAIN
            ex.retry_blocked = True
            ex.intervention_reason = "uncertain_outcome"
            ex.intervention_details = {
                "message": (
                    "Execution worker timed out or crashed after opening the destination. "
                    "Verify on the portal or inbox before retrying."
                ),
            }
            ex.failure_category = "worker_timeout_or_abort"
            ex.failure_message = "Worker process interrupted or timed out before returning verification result."
            ex.expires_at = None
        ex.save()
        recovered += 1
    return recovered


@transaction.atomic
def cleanup_expired_application_executions(*, user=None) -> int:
    """Remove expired terminal execution results while protecting active/uncertain rows and duplicate guards."""
    recover_stale_application_executions(user=user)
    now = timezone.now()
    qs = (
        ApplicationExecution.objects.select_for_update(of=("self",), skip_locked=True)
        .filter(
            expires_at__isnull=False,
            expires_at__lte=now,
            status__in=[
                ApplicationExecution.STATUS_FAILED,
                ApplicationExecution.STATUS_SKIPPED,
                ApplicationExecution.STATUS_CONFIRMED,
            ],
            retry_blocked=False,
        )
    )
    if user is not None:
        qs = qs.filter(user=user)
    expired_rows = list(qs.values("id", "status", "preparation_id"))
    if not expired_rows:
        return 0
    confirmed_prep_ids = [
        r["preparation_id"]
        for r in expired_rows
        if r["status"] == ApplicationExecution.STATUS_CONFIRMED and r["preparation_id"]
    ]
    if confirmed_prep_ids:
        ApplicationPreparation.objects.filter(pk__in=confirmed_prep_ids).exclude(
            status=ApplicationPreparation.STATUS_PROCESSING
        ).update(
            status=ApplicationPreparation.STATUS_STALE,
            updated_at=now,
        )
    deleted, _ = ApplicationExecution.objects.filter(pk__in=[r["id"] for r in expired_rows]).delete()
    return deleted


def default_execution_expiry():
    from datetime import timedelta

    ttl = max(300, int(getattr(settings, "EXECUTION_RESULT_TTL_SECONDS", 86400)))
    return timezone.now() + timedelta(seconds=ttl)


@transaction.atomic
def authorize_preparation_execution(
    preparation: ApplicationPreparation,
    *,
    expected_content_hash: str = "",
    sensitive_acknowledged: bool = False,
) -> ApplicationExecution:
    ApplicationPreparation.objects.select_for_update().get(pk=preparation.pk)
    cleanup_expired_application_executions(user=preparation.user)

    existing = (
        ApplicationExecution.objects.select_for_update(of=("self",))
        .filter(preparation=preparation)
        .first()
    )
    if existing is not None:
        if existing.status in {ApplicationExecution.STATUS_QUEUED, ApplicationExecution.STATUS_EXECUTING}:
            raise ExecutionPreconditionError("Application execution is already in progress.", code="already_executing")
        if existing.status == ApplicationExecution.STATUS_CONFIRMED:
            raise ExecutionPreconditionError(
                "Application submission is already confirmed in this active session.",
                code="already_confirmed",
            )
        if existing.retry_blocked or existing.status == ApplicationExecution.STATUS_UNCERTAIN:
            raise ExecutionPreconditionError(
                "Previous submission outcome is uncertain. Inspect destination or resolve uncertain status first.",
                code="uncertain_retry_blocked",
            )

    check = revalidate_execution_readiness_and_auth(
        preparation,
        require_authorization=False,
        verify_resume_bytes=False,
    )
    live_hash = check["payload_hash"]
    if expected_content_hash and expected_content_hash.strip() != live_hash:
        raise ExecutionPreconditionError(
            "Reviewed package content hash no longer matches current preparation data. Refresh before authorizing.",
            code="content_hash_mismatch",
            details={"expected": expected_content_hash.strip(), "current": live_hash},
        )

    if check["requires_sensitive_ack"] and not sensitive_acknowledged:
        raise ExecutionPreconditionError(
            "Confirm explicit review of sensitive/legal declarations before authorizing execution.",
            code="sensitive_acknowledgment_required",
            http_status=400,
        )

    prior_evidence: dict[str, Any] = {}
    if existing is not None and existing.status in {
        ApplicationExecution.STATUS_FAILED,
        ApplicationExecution.STATUS_PENDING_APPROVAL,
        ApplicationExecution.STATUS_SKIPPED,
    }:
        prior_evidence = dict(existing.submission_evidence or {})
        if existing.failure_category or existing.failure_message:
            prior_evidence["prior_attempt"] = {
                "status": existing.status,
                "attempt_number": existing.execution_attempt_count,
                "failure_category": existing.failure_category,
                "failure_message": existing.failure_message,
                "last_attempt_hash": existing.last_attempt_hash,
            }

    dest = check["destination"]
    now = timezone.now()
    execution, _ = ApplicationExecution.objects.update_or_create(
        preparation=preparation,
        defaults={
            "user": preparation.user,
            "canonical_job": preparation.canonical_job,
            "status": ApplicationExecution.STATUS_AWAITING_AUTHORIZATION,
            "destination_connector": dest["connector"],
            "destination_support": dest["support_level"],
            "target_url": dest["target_url"][:500],
            "prepared_payload_hash": live_hash,
            "authorized_payload_hash": live_hash,
            "is_authorized": True,
            "authorized_at": now,
            "sensitive_acknowledged": bool(sensitive_acknowledged) if check["requires_sensitive_ack"] else False,
            "execution_stage": "",
            "started_at": None,
            "intervention_reason": "",
            "intervention_details": {},
            "failure_category": "",
            "failure_message": "",
            "submission_evidence": prior_evidence,
            "expires_at": None,
        },
    )
    return execution


def _execution_invalidation_queryset():
    return ApplicationExecution.objects.select_related(
        "preparation",
        "preparation__canonical_job",
        "preparation__selected_resume",
        "preparation__tailored_resume",
        "preparation__portal_connection",
    )


def _invalidate_executions_for_user(user_id: int | None) -> None:
    if not user_id:
        return
    _check_and_invalidate(_execution_invalidation_queryset().filter(user_id=user_id))


def _check_and_invalidate(executions) -> None:
    exec_ids = [ex.pk for ex in executions]
    for ex_id in exec_ids:
        with transaction.atomic():
            ex = (
                _execution_invalidation_queryset()
                .select_for_update(of=("self",))
                .filter(pk=ex_id)
                .first()
            )
            if ex is None or ex.status in {
                ApplicationExecution.STATUS_EXECUTING,
                ApplicationExecution.STATUS_QUEUED,
                ApplicationExecution.STATUS_CONFIRMED,
                ApplicationExecution.STATUS_UNCERTAIN,
            }:
                continue
            live_hash = compute_execution_payload_hash(ex.preparation)
            if ex.prepared_payload_hash != live_hash or (ex.is_authorized and ex.authorized_payload_hash != live_hash):
                updates = {"prepared_payload_hash": live_hash}
                if ex.is_authorized:
                    updates.update(
                        {
                            "is_authorized": False,
                            "authorized_payload_hash": "",
                            "authorized_at": None,
                            "sensitive_acknowledged": False,
                            "failure_category": "authorization_invalidated",
                            "failure_message": "Application content changed after authorization.",
                            "status": ApplicationExecution.STATUS_AWAITING_AUTHORIZATION,
                        }
                    )
                ApplicationExecution.objects.filter(pk=ex.pk, status=ex.status).update(**updates)


def _on_execution_material_change(sender, instance, **kwargs) -> None:
    if isinstance(instance, ApplicationExecution):
        return
    if hasattr(instance, "preparation_id") and instance.preparation_id:
        _check_and_invalidate(_execution_invalidation_queryset().filter(preparation_id=instance.preparation_id))
        return
    if isinstance(instance, ApplicationPreparation):
        _check_and_invalidate(_execution_invalidation_queryset().filter(preparation_id=instance.pk))
        return
    if isinstance(instance, CanonicalJob):
        _check_and_invalidate(_execution_invalidation_queryset().filter(canonical_job_id=instance.pk))
        return

    user_id = getattr(instance, "user_id", None)
    if not user_id and hasattr(instance, "profile_id") and instance.profile_id:
        user_id = getattr(instance.profile, "user_id", None)
    if not user_id and hasattr(instance, "connection_id") and instance.connection_id:
        user_id = getattr(instance.connection, "user_id", None)
    _invalidate_executions_for_user(user_id)


_EXEC_SIGNALS_REGISTERED = False


def register_execution_signals() -> None:
    global _EXEC_SIGNALS_REGISTERED
    if _EXEC_SIGNALS_REGISTERED:
        return
    for model in (
        ApplicationPreparation,
        ApplicationFieldMapping,
        ApplicationAnswer,
        TailoredResume,
        Resume,
        CanonicalJob,
        CandidateProfile,
        Education,
        Skill,
        Experience,
        Internship,
        Project,
        Certification,
        Language,
        PortalConnection,
        PortalResumeState,
    ):
        post_save.connect(_on_execution_material_change, sender=model, weak=False)
        post_delete.connect(_on_execution_material_change, sender=model, weak=False)
    _EXEC_SIGNALS_REGISTERED = True
