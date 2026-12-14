import logging
import os
from pathlib import Path
import tempfile
from typing import Any, Callable

from django.db import transaction
from django.utils import timezone

from .execution_auth import (
    ExecutionPreconditionError,
    cleanup_expired_application_executions,
    compute_execution_payload_hash,
    default_execution_expiry,
    read_approved_resume_bytes,
    resolve_destination_connector_info,
    revalidate_execution_readiness_and_auth,
)
from .execution_connectors import get_submission_connector, resolve_submission_connection
from .execution_mapping import build_execution_form_bundle
from .models import ApplicationExecution, ApplicationPreparation
from .submission_verifier import sanitize_evidence_text, verify_submission_outcome

logger = logging.getLogger(__name__)

STALE_EXECUTING_SECONDS = 180


def _fail_safe_result(execution: ApplicationExecution, *, status: str, category: str, message: str) -> ApplicationExecution:
    execution.status = status
    execution.failure_category = category[:64]
    execution.failure_message = sanitize_evidence_text(message, max_len=255)
    execution.is_authorized = False
    if status in {ApplicationExecution.STATUS_FAILED, ApplicationExecution.STATUS_SKIPPED}:
        execution.expires_at = default_execution_expiry()
    execution.save()
    return execution


@transaction.atomic
def start_application_execution(
    preparation: ApplicationPreparation,
    *,
    expected_content_hash: str = "",
) -> ApplicationExecution:
    """Validate readiness + authorization hash under row lock and queue execution."""
    cleanup_expired_application_executions(user=preparation.user)
    now = timezone.now()

    execution = (
        ApplicationExecution.objects.select_for_update(of=("self",))
        .filter(preparation=preparation)
        .first()
    )
    if execution is None:
        raise ExecutionPreconditionError(
            "Authorize the exact application package before starting execution.",
            code="authorization_required",
        )

    if execution.status == ApplicationExecution.STATUS_CONFIRMED:
        raise ExecutionPreconditionError(
            "Submission for this application is already confirmed in the current session.",
            code="already_confirmed",
        )
    if execution.retry_blocked or execution.status == ApplicationExecution.STATUS_UNCERTAIN:
        raise ExecutionPreconditionError(
            "Previous submission outcome is uncertain. Inspect destination or resolve before retrying.",
            code="uncertain_retry_blocked",
        )
    if execution.status in {ApplicationExecution.STATUS_QUEUED, ApplicationExecution.STATUS_EXECUTING}:
        stale_cutoff = now - timezone.timedelta(seconds=STALE_EXECUTING_SECONDS)
        if execution.updated_at >= stale_cutoff:
            raise ExecutionPreconditionError(
                "Application execution is already running for this job.",
                code="already_executing",
            )

    check = revalidate_execution_readiness_and_auth(
        preparation,
        execution,
        require_authorization=True,
        verify_resume_bytes=True,
    )
    live_hash = check["payload_hash"]
    if expected_content_hash and expected_content_hash.strip() != live_hash:
        raise ExecutionPreconditionError(
            "Application content hash changed since UI review. Refresh and re-authorize.",
            code="content_hash_mismatch",
            details={"current": live_hash},
        )

    dest = check["destination"]
    execution.status = ApplicationExecution.STATUS_QUEUED
    execution.destination_connector = dest["connector"]
    execution.destination_support = dest["support_level"]
    execution.target_url = dest["target_url"][:500]
    execution.prepared_payload_hash = live_hash
    execution.intervention_reason = ""
    execution.intervention_details = {}
    execution.failure_category = ""
    execution.failure_message = ""
    execution.expires_at = None
    execution.save()
    return execution


def run_application_execution(
    execution_id: str,
    *,
    runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> ApplicationExecution | None:
    """Execute one authorized application inside a worker lock and record verified temporary outcome."""
    now = timezone.now()
    stale_cutoff = now - timezone.timedelta(seconds=STALE_EXECUTING_SECONDS)

    with transaction.atomic():
        execution = (
            ApplicationExecution.objects.select_for_update(of=("self",))
            .select_related(
                "user",
                "preparation",
                "preparation__canonical_job",
                "preparation__selected_resume",
                "preparation__tailored_resume",
                "preparation__portal_connection",
                "canonical_job",
            )
            .filter(pk=execution_id)
            .first()
        )
        if execution is None:
            return None

        if execution.status == ApplicationExecution.STATUS_CONFIRMED or execution.retry_blocked or execution.status == ApplicationExecution.STATUS_UNCERTAIN:
            return execution
        if execution.status == ApplicationExecution.STATUS_EXECUTING and execution.updated_at >= stale_cutoff:
            return execution

        prep = execution.preparation
        try:
            check = revalidate_execution_readiness_and_auth(
                prep,
                execution,
                require_authorization=True,
                verify_resume_bytes=True,
            )
        except ExecutionPreconditionError as exc:
            target_status = (
                ApplicationExecution.STATUS_PENDING_APPROVAL
                if exc.code in {
                    "authorization_required",
                    "authorization_invalidated",
                    "sensitive_acknowledgment_required",
                    "stale_preparation",
                    "preparation_not_ready",
                }
                else ApplicationExecution.STATUS_FAILED
            )
            return _fail_safe_result(execution, status=target_status, category=exc.code, message=str(exc))

        execution.status = ApplicationExecution.STATUS_EXECUTING
        execution.execution_attempt_count += 1
        execution.last_attempt_hash = check["payload_hash"]
        execution.prepared_payload_hash = check["payload_hash"]
        execution.destination_connector = check["destination"]["connector"]
        execution.destination_support = check["destination"]["support_level"]
        execution.target_url = check["destination"]["target_url"][:500]
        execution.save(
            update_fields=[
                "status",
                "execution_attempt_count",
                "last_attempt_hash",
                "prepared_payload_hash",
                "destination_connector",
                "destination_support",
                "target_url",
                "updated_at",
            ]
        )

    # Read resume artifact & build sanitized payload outside DB row lock
    job = execution.canonical_job
    prep = execution.preparation
    connector = get_submission_connector(job)
    dest_conn = resolve_submission_connection(execution.user, job)
    bundle = build_execution_form_bundle(prep)

    try:
        resume_bytes, filename, ext = read_approved_resume_bytes(prep)
    except ExecutionPreconditionError as exc:
        with transaction.atomic():
            locked = ApplicationExecution.objects.select_for_update(of=("self",)).get(pk=execution.pk)
            return _fail_safe_result(locked, status=ApplicationExecution.STATUS_FAILED, category=exc.code, message=str(exc))

    raw_result: dict[str, Any]
    with tempfile.TemporaryDirectory(prefix="hf_exec_") as tmp_dir:
        os.chmod(tmp_dir, 0o700)
        safe_name = f"resume.{ext}"
        tmp_path = Path(tmp_dir) / safe_name
        tmp_path.write_bytes(resume_bytes)
        os.chmod(tmp_path, 0o600)
        try:
            raw_result = connector.execute(
                job,
                bundle=bundle,
                resume_file_path=str(tmp_path),
                connection=dest_conn,
                mode="submit",
                runner=runner,
            )
        except Exception:
            logger.exception("Unhandled connector execution exception execution_id=%s", execution.pk)
            raw_result = {
                "submit_clicked": False,
                "error_category": "browser_crash",
                "error_message": "Unexpected error executing destination connector.",
            }

    verified = verify_submission_outcome(raw_result)
    verified["evidence"]["connector"] = connector.capabilities.key
    verified["evidence"]["support_level"] = connector.capabilities.support_level
    verified["evidence"]["attempt_number"] = execution.execution_attempt_count
    verified["evidence"]["resume_filename"] = filename

    finished_at = timezone.now()
    with transaction.atomic():
        locked = ApplicationExecution.objects.select_for_update(of=("self",)).get(pk=execution.pk)
        locked.status = verified["status"]
        locked.retry_blocked = verified["retry_blocked"]
        locked.intervention_reason = verified["intervention_reason"][:64]
        locked.intervention_details = verified["intervention_details"]
        locked.failure_category = verified["failure_category"][:64]
        locked.failure_message = verified["failure_message"][:255]
        locked.confirmation_reference = verified["confirmation_reference"][:120]
        locked.submission_evidence = verified["evidence"]
        locked.executed_at = finished_at
        # Single-use authorization: require fresh explicit review before any subsequent attempt.
        locked.is_authorized = False
        locked.authorized_payload_hash = ""
        locked.authorized_at = None
        locked.sensitive_acknowledged = False
        locked.expires_at = default_execution_expiry()
        locked.save()

    logger.info(
        "Application execution finished execution_id=%s connector=%s outcome=%s category=%s ref=%s",
        locked.id,
        locked.destination_connector,
        locked.status,
        locked.failure_category or "none",
        bool(locked.confirmation_reference),
    )
    return locked


@transaction.atomic
def skip_application_execution(preparation: ApplicationPreparation, *, reason: str = "") -> ApplicationExecution:
    cleanup_expired_application_executions(user=preparation.user)
    existing = (
        ApplicationExecution.objects.select_for_update(of=("self",))
        .filter(preparation=preparation)
        .first()
    )
    if existing is not None:
        if existing.status in {ApplicationExecution.STATUS_QUEUED, ApplicationExecution.STATUS_EXECUTING}:
            raise ExecutionPreconditionError("Cannot skip while execution is currently running.", code="already_executing")
        if existing.status == ApplicationExecution.STATUS_CONFIRMED:
            raise ExecutionPreconditionError("Application submission is already confirmed.", code="already_confirmed")
        if existing.retry_blocked or existing.status == ApplicationExecution.STATUS_UNCERTAIN:
            raise ExecutionPreconditionError(
                "Resolve the uncertain submission outcome instead of blindly skipping.",
                code="uncertain_retry_blocked",
            )

    dest = resolve_destination_connector_info(preparation.canonical_job)
    payload_hash = compute_execution_payload_hash(preparation)
    execution, _ = ApplicationExecution.objects.update_or_create(
        preparation=preparation,
        defaults={
            "user": preparation.user,
            "canonical_job": preparation.canonical_job,
            "status": ApplicationExecution.STATUS_SKIPPED,
            "destination_connector": dest["connector"],
            "destination_support": dest["support_level"],
            "target_url": dest["target_url"][:500],
            "prepared_payload_hash": payload_hash,
            "authorized_payload_hash": "",
            "is_authorized": False,
            "authorized_at": None,
            "sensitive_acknowledged": False,
            "retry_blocked": False,
            "intervention_reason": "",
            "intervention_details": {},
            "failure_category": "user_skipped",
            "failure_message": sanitize_evidence_text(reason, max_len=255) or "Intentionally skipped by user.",
            "submission_evidence": {"outcome": "skipped", "verified_at": timezone.now().isoformat()},
            "executed_at": timezone.now(),
            "expires_at": default_execution_expiry(),
        },
    )
    return execution


def resolve_uncertain_execution(
    execution: ApplicationExecution,
    *,
    action: str,
    confirmation_reference: str = "",
    notes: str = "",
    runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> ApplicationExecution:
    """Safely check destination or apply user verification to unlock/resolve an uncertain outcome."""
    clean_action = (action or "").strip().lower()
    if clean_action not in {"check_destination", "confirm_submitted", "allow_retry", "mark_skipped"}:
        raise ExecutionPreconditionError(
            "Supported resolution actions are 'check_destination', 'confirm_submitted', 'allow_retry', and 'mark_skipped'.",
            code="invalid_action",
            http_status=400,
        )

    if execution.status != ApplicationExecution.STATUS_UNCERTAIN:
        raise ExecutionPreconditionError(
            "Resolution action is only valid when execution status is 'uncertain'.",
            code="not_uncertain",
        )

    if clean_action == "check_destination":
        job = execution.canonical_job
        connector = get_submission_connector(job)
        dest_conn = resolve_submission_connection(execution.user, job)
        if connector.capabilities.support_level == ApplicationExecution.SUPPORT_UNSUPPORTED:
            return execution
        raw_check = connector.inspect_uncertain(job, connection=dest_conn, runner=runner)
        # Inspect ONLY checks destination read-only; treat as already_applied if explicit confirmation signals appear.
        if raw_check.get("error_category") == "job_closed":
            with transaction.atomic():
                locked = ApplicationExecution.objects.select_for_update(of=("self",)).get(pk=execution.pk)
                locked.submission_evidence = {
                    **(locked.submission_evidence or {}),
                    "destination_recheck": sanitize_evidence_text(str(raw_check.get("error_message") or ""), max_len=255),
                    "rechecked_at": timezone.now().isoformat(),
                }
                locked.save(update_fields=["submission_evidence", "updated_at"])
                return locked

        # Check explicit confirmation phrases or reference on inspected page without clicking submit
        check_verified = verify_submission_outcome({**raw_check, "submit_clicked": True})
        with transaction.atomic():
            locked = ApplicationExecution.objects.select_for_update(of=("self",)).get(pk=execution.pk)
            ev = dict(locked.submission_evidence or {})
            ev["destination_recheck_at"] = timezone.now().isoformat()
            ev["recheck_signals"] = check_verified["evidence"].get("matched_signals", [])
            if check_verified["status"] == ApplicationExecution.STATUS_CONFIRMED:
                locked.status = ApplicationExecution.STATUS_CONFIRMED
                locked.retry_blocked = False
                locked.failure_category = ""
                locked.failure_message = ""
                locked.intervention_reason = ""
                locked.intervention_details = {}
                locked.confirmation_reference = check_verified["confirmation_reference"] or locked.confirmation_reference
                locked.expires_at = default_execution_expiry()
            locked.submission_evidence = ev
            locked.save()
            return locked

    with transaction.atomic():
        locked = ApplicationExecution.objects.select_for_update(of=("self",)).get(pk=execution.pk)
        if locked.status != ApplicationExecution.STATUS_UNCERTAIN:
            raise ExecutionPreconditionError("Execution outcome changed concurrently.", code="conflict")

        ev = dict(locked.submission_evidence or {})
        clean_note = sanitize_evidence_text(notes, max_len=255)
        if clean_action == "confirm_submitted":
            locked.status = ApplicationExecution.STATUS_CONFIRMED
            locked.retry_blocked = False
            locked.intervention_reason = ""
            locked.intervention_details = {}
            locked.failure_category = ""
            locked.failure_message = ""
            if confirmation_reference:
                locked.confirmation_reference = sanitize_evidence_text(confirmation_reference, max_len=120)
            ev["user_resolved"] = "confirm_submitted"
            ev["user_resolution_note"] = clean_note
            ev["user_resolved_at"] = timezone.now().isoformat()
            locked.submission_evidence = ev
            locked.expires_at = default_execution_expiry()
            locked.save()
            return locked

        if clean_action == "mark_skipped":
            locked.status = ApplicationExecution.STATUS_SKIPPED
            locked.retry_blocked = False
            locked.intervention_reason = ""
            locked.intervention_details = {}
            locked.failure_category = "user_skipped_after_uncertain"
            locked.failure_message = clean_note or "Skipped by user after uncertain submission."
            ev["user_resolved"] = "mark_skipped"
            ev["user_resolved_at"] = timezone.now().isoformat()
            locked.submission_evidence = ev
            locked.expires_at = default_execution_expiry()
            locked.save()
            return locked

        # allow_retry: unlock ONLY cleanly without retaining old authorization
        locked.status = ApplicationExecution.STATUS_AWAITING_AUTHORIZATION
        locked.retry_blocked = False
        locked.is_authorized = False
        locked.authorized_payload_hash = ""
        locked.authorized_at = None
        locked.sensitive_acknowledged = False
        locked.intervention_reason = ""
        locked.intervention_details = {}
        locked.failure_category = ""
        locked.failure_message = ""
        ev["user_resolved"] = "allow_retry"
        ev["user_resolution_note"] = clean_note
        ev["user_resolved_at"] = timezone.now().isoformat()
        locked.submission_evidence = ev
        locked.expires_at = None
        locked.save()
        return locked
