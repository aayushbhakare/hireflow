from datetime import timedelta
import logging
from typing import Any, Callable

from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Case, F, Q, When
from django.utils import timezone

from .discovery import (
    STALE_DISCOVERY_SECONDS,
    create_discovery_run,
    finalize_run_if_complete,
    run_source_discovery,
)
from .evaluation import is_evaluation_stale, request_job_evaluation, run_job_evaluation
from .execution import (
    run_application_execution,
    skip_application_execution,
    start_application_execution,
)
from .execution_auth import (
    ExecutionPreconditionError,
    authorize_preparation_execution,
    cleanup_expired_application_executions,
    default_execution_expiry,
    recover_stale_application_executions,
    resolve_destination_connector_info,
    revalidate_execution_readiness_and_auth,
)
from .execution_connectors import check_portal_connection_health, resolve_submission_connection
from .models import (
    ApplicationBatch,
    ApplicationBatchItem,
    ApplicationExecution,
    ApplicationPreparation,
    BatchAutomationRule,
    CanonicalJob,
    DailyBatchQuota,
    DiscoveryRun,
    DiscoverySourceResult,
    JobEvaluation,
)
from .preparation import run_application_preparation, safe_request_application_preparation

logger = logging.getLogger(__name__)
User = get_user_model()

STALE_BATCH_SECONDS = 600
PRIORITY_RANK = {"high": 3, "medium": 2, "low": 1, "not_actionable": 0}
RECOVERABLE_APPROVAL_CODES = {
    "authorization_required",
    "authorization_invalidated",
    "sensitive_acknowledgment_required",
    "sensitive_declaration_unapproved",
    "stale_preparation",
    "preparation_not_ready",
    "portal_session_expired",
    "content_hash_mismatch",
}


class BatchError(Exception):
    """Domain error with explicit machine code and HTTP status for batch endpoints."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "batch_error",
        http_status: int = 400,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.details = details or {}


def get_or_create_batch_rule(user) -> BatchAutomationRule:
    """Return or initialize the per-user batch automation ruleset."""
    rule, _ = BatchAutomationRule.objects.get_or_create(user=user)
    return rule


def serialize_rule_snapshot(rule: BatchAutomationRule) -> dict[str, Any]:
    """Capture immutable rule thresholds for a specific batch run."""
    return {
        "min_suitability_score": float(rule.min_suitability_score),
        "allowed_priorities": list(rule.allowed_priorities or ["high"]),
        "max_applications_per_batch": int(rule.max_applications_per_batch),
        "max_applications_per_day": int(rule.max_applications_per_day),
        "max_concurrent_executions": int(rule.max_concurrent_executions),
        "allowed_destinations": list(rule.allowed_destinations or ["greenhouse", "lever"]),
        "require_user_authorization": bool(rule.require_user_authorization),
        "enabled_sources": list(rule.enabled_sources or []),
        "run_ai_evaluation": bool(rule.run_ai_evaluation),
        "run_ai_answers": bool(rule.run_ai_answers),
    }


def get_daily_quota_status(user, *, rule: BatchAutomationRule | None = None) -> dict[str, Any]:
    """Return today's IST quota consumption without exposing historical job details."""
    active_rule = rule or get_or_create_batch_rule(user)
    today = timezone.localdate()
    quota = DailyBatchQuota.objects.filter(user=user, quota_date=today).first()
    used = quota.attempts_count if quota is not None else 0
    limit = int(active_rule.max_applications_per_day)
    return {
        "quota_date": today.isoformat(),
        "used_today": used,
        "max_per_day": limit,
        "remaining_today": max(0, limit - used),
    }


def record_batch_discovery_sighting(run_id: str, canonical_job: CanonicalJob, action: str) -> None:
    """Attach each deduplicated job seen during discovery to its owning batch without double-counting."""
    batch = ApplicationBatch.objects.filter(discovery_run_id=run_id).only("id", "user_id").first()
    if batch is None:
        return

    outcome_map = {
        "created": ApplicationBatchItem.DISCOVERY_NEW,
        "updated": ApplicationBatchItem.DISCOVERY_UPDATED,
        "duplicate": ApplicationBatchItem.DISCOVERY_DUPLICATE,
    }
    outcome = outcome_map.get(action, ApplicationBatchItem.DISCOVERY_NEW)

    with transaction.atomic():
        item, created = ApplicationBatchItem.objects.get_or_create(
            batch=batch,
            canonical_job=canonical_job,
            defaults={
                "user_id": batch.user_id,
                "discovery_outcome": outcome,
                "sightings_count": 1,
                "state": ApplicationBatchItem.STATE_DISCOVERED,
            },
        )
        if not created:
            ApplicationBatchItem.objects.filter(pk=item.pk).update(
                sightings_count=F("sightings_count") + 1,
                updated_at=timezone.now(),
            )


def _release_reserved_quota_if_unused(
    item: ApplicationBatchItem,
    ex: ApplicationExecution | None,
) -> bool:
    """Release reserved daily quota if execution aborted pre-submit without touching Submit."""
    if not item.daily_quota_reserved:
        return False
    pre_submit_stages = {"", "queued", "pre_browser", "pre_submit"}
    submit_clicked = bool(((ex.submission_evidence or {}).get("submit_clicked")) if ex is not None else False)
    unused = ex is None or (
        ex.status
        in {
            ApplicationExecution.STATUS_FAILED,
            ApplicationExecution.STATUS_PENDING_APPROVAL,
            ApplicationExecution.STATUS_SKIPPED,
            ApplicationExecution.STATUS_AWAITING_AUTHORIZATION,
        }
        and (ex.execution_stage or "") in pre_submit_stages
        and not submit_clicked
    )
    if not unused:
        return False

    quota_date = timezone.localdate(item.created_at) if item.created_at else timezone.localdate()
    DailyBatchQuota.objects.filter(user_id=item.user_id, quota_date=quota_date).update(
        attempts_count=Case(
            When(attempts_count__gt=0, then=F("attempts_count") - 1),
            default=0,
        ),
        updated_at=timezone.now(),
    )
    item.daily_quota_reserved = False
    return True


def _apply_execution_to_item(item: ApplicationBatchItem, ex: ApplicationExecution) -> bool:
    """Synchronize an ApplicationBatchItem snapshot with its linked ApplicationExecution."""
    status_map = {
        ApplicationExecution.STATUS_AWAITING_AUTHORIZATION: ApplicationBatchItem.STATE_PENDING_APPROVAL,
        ApplicationExecution.STATUS_QUEUED: ApplicationBatchItem.STATE_QUEUED,
        ApplicationExecution.STATUS_EXECUTING: ApplicationBatchItem.STATE_EXECUTING,
        ApplicationExecution.STATUS_CONFIRMED: ApplicationBatchItem.STATE_CONFIRMED,
        ApplicationExecution.STATUS_UNCERTAIN: ApplicationBatchItem.STATE_UNCERTAIN,
        ApplicationExecution.STATUS_FAILED: ApplicationBatchItem.STATE_FAILED,
        ApplicationExecution.STATUS_PENDING_APPROVAL: ApplicationBatchItem.STATE_PENDING_APPROVAL,
        ApplicationExecution.STATUS_SKIPPED: ApplicationBatchItem.STATE_SKIPPED,
    }
    target_state = status_map.get(ex.status)
    if target_state is None:
        return False

    dirty_fields: list[str] = []
    if _release_reserved_quota_if_unused(item, ex):
        dirty_fields.append("daily_quota_reserved")
    if item.execution_id != ex.id:
        item.execution = ex
        dirty_fields.append("execution")
    if item.state != target_state:
        item.state = target_state
        dirty_fields.append("state")
    if item.execution_stage != (ex.execution_stage or ""):
        item.execution_stage = ex.execution_stage or ""
        dirty_fields.append("execution_stage")
    if item.confirmation_reference != (ex.confirmation_reference or ""):
        item.confirmation_reference = ex.confirmation_reference or ""
        dirty_fields.append("confirmation_reference")
    if item.retry_blocked != bool(ex.retry_blocked):
        item.retry_blocked = bool(ex.retry_blocked)
        dirty_fields.append("retry_blocked")

    if ex.status == ApplicationExecution.STATUS_AWAITING_AUTHORIZATION:
        reason = "user_authorization_required"
        detail = "Execution unlocked for re-authorization; explicitly authorize updated package before resubmitting."
    else:
        reason = (
            ex.intervention_reason
            if target_state == ApplicationBatchItem.STATE_PENDING_APPROVAL
            else ex.failure_category
        ) or item.skip_reason
        detail = (
            (ex.intervention_details or {}).get("message")
            if target_state in {ApplicationBatchItem.STATE_PENDING_APPROVAL, ApplicationBatchItem.STATE_UNCERTAIN}
            else ""
        ) or ex.failure_message or item.skip_detail

    if target_state in {
        ApplicationBatchItem.STATE_PENDING_APPROVAL,
        ApplicationBatchItem.STATE_UNCERTAIN,
        ApplicationBatchItem.STATE_FAILED,
        ApplicationBatchItem.STATE_SKIPPED,
    }:
        trimmed_reason = (reason or "")[:64]
        trimmed_detail = (detail or "")[:255]
        if item.skip_reason != trimmed_reason:
            item.skip_reason = trimmed_reason
            dirty_fields.append("skip_reason")
        if item.skip_detail != trimmed_detail:
            item.skip_detail = trimmed_detail
            dirty_fields.append("skip_detail")
    elif target_state == ApplicationBatchItem.STATE_CONFIRMED:
        if item.skip_reason:
            item.skip_reason = ""
            dirty_fields.append("skip_reason")
        if item.skip_detail:
            item.skip_detail = ""
            dirty_fields.append("skip_detail")

    if dirty_fields:
        item.save(update_fields=[*dirty_fields, "updated_at"])
    return bool(dirty_fields)


def sync_batch_items_from_executions(*, user=None, batch: ApplicationBatch | None = None) -> int:
    """Keep batch item snapshots aligned with live Phase 10 executions and recoveries."""
    qs = ApplicationBatchItem.objects.select_related("execution").filter(execution__isnull=False)
    if user is not None:
        qs = qs.filter(user=user)
    if batch is not None:
        qs = qs.filter(batch=batch)

    updated = 0
    for item in qs:
        if item.execution is not None and _apply_execution_to_item(item, item.execution):
            updated += 1
    return updated


def _batch_has_protected_state(batch: ApplicationBatch) -> bool:
    return ApplicationBatchItem.objects.filter(
        batch=batch,
    ).filter(
        Q(state__in=ApplicationBatchItem.PROTECTED_ITEM_STATES)
        | Q(retry_blocked=True)
        | Q(execution__status__in={
            ApplicationExecution.STATUS_QUEUED,
            ApplicationExecution.STATUS_EXECUTING,
            ApplicationExecution.STATUS_UNCERTAIN,
        })
        | Q(execution__retry_blocked=True)
    ).exists()


def _finalize_batch_status_if_idle(batch: ApplicationBatch) -> ApplicationBatch:
    """Transition executing/cancelled batches once no active queued/executing items remain."""
    sync_batch_items_from_executions(batch=batch)
    items = list(batch.items.all())
    active_count = sum(1 for it in items if it.state in ApplicationBatchItem.ACTIVE_ITEM_STATES)
    if active_count > 0:
        return batch

    now = timezone.now()
    remaining_count = sum(1 for it in items if it.state == ApplicationBatchItem.STATE_REMAINING)
    has_protected = _batch_has_protected_state(batch)

    if batch.cancel_requested:
        batch.status = ApplicationBatch.STATUS_CANCELLED
        batch.cancelled_at = batch.cancelled_at or now
        batch.completed_at = batch.completed_at or now
        batch.expires_at = None if has_protected else (batch.expires_at or default_execution_expiry())
        batch.save(update_fields=["status", "cancelled_at", "completed_at", "expires_at", "updated_at"])
        return batch

    if batch.status == ApplicationBatch.STATUS_EXECUTING_STAGE_1:
        batch.stage_1_completed_at = batch.stage_1_completed_at or now
        if remaining_count > 0:
            batch.status = ApplicationBatch.STATUS_STAGE_2_READY
            batch.expires_at = None
            batch.save(update_fields=["status", "stage_1_completed_at", "expires_at", "updated_at"])
            return batch

    if batch.status in {
        ApplicationBatch.STATUS_EXECUTING_STAGE_1,
        ApplicationBatch.STATUS_EXECUTING_STAGE_2,
    } or (batch.status == ApplicationBatch.STATUS_STAGE_2_READY and batch.stage_2_decision in {
        ApplicationBatch.DECISION_SKIP,
        ApplicationBatch.DECISION_APPLY_ALL,
        ApplicationBatch.DECISION_APPLY_SELECTED,
    } and remaining_count == 0):
        has_warnings = any(
            it.state in {
                ApplicationBatchItem.STATE_FAILED,
                ApplicationBatchItem.STATE_UNCERTAIN,
                ApplicationBatchItem.STATE_PENDING_APPROVAL,
            }
            for it in items
        )
        all_sources_failed = (
            len(items) == 0
            and batch.discovery_run is not None
            and batch.discovery_run.status == DiscoveryRun.STATUS_FAILED
        )
        if all_sources_failed:
            batch.status = ApplicationBatch.STATUS_FAILED
            if not batch.error_message:
                batch.error_message = "All discovery sources failed during batch discovery."
        else:
            batch.status = ApplicationBatch.STATUS_PARTIAL if has_warnings else ApplicationBatch.STATUS_COMPLETED
        batch.completed_at = batch.completed_at or now
        batch.expires_at = None if has_protected else (batch.expires_at or default_execution_expiry())
        batch.save(
            update_fields=[
                "status",
                "error_message",
                "stage_1_completed_at",
                "completed_at",
                "expires_at",
                "updated_at",
            ]
        )
    elif batch.status in ApplicationBatch.TERMINAL_STATUSES and batch.expires_at is None and not has_protected:
        batch.expires_at = default_execution_expiry()
        batch.save(update_fields=["expires_at", "updated_at"])
    return batch


def recover_stale_batches(*, user=None) -> int:
    """Recover timed-out executions and stalled batch orchestrations safely without retrying uncertain items."""
    recover_stale_application_executions(user=user)
    sync_batch_items_from_executions(user=user)

    stale_cutoff = timezone.now() - timedelta(seconds=STALE_BATCH_SECONDS)
    recovered = 0

    with transaction.atomic():
        qs = ApplicationBatch.objects.select_for_update(of=("self",), skip_locked=True).filter(
            status__in=ApplicationBatch.ACTIVE_STATUSES,
            updated_at__lt=stale_cutoff,
        )
        if user is not None:
            qs = qs.filter(user=user)

        for batch in qs:
            items = list(batch.items.select_related("execution"))
            has_live_exec = any(
                it.state in ApplicationBatchItem.ACTIVE_ITEM_STATES
                for it in items
            )
            if has_live_exec:
                continue

            now = timezone.now()
            remaining = [it for it in items if it.state == ApplicationBatchItem.STATE_REMAINING]
            has_protected = _batch_has_protected_state(batch)
            if remaining and not batch.cancel_requested:
                batch.status = ApplicationBatch.STATUS_STAGE_2_READY
                batch.stage_1_completed_at = batch.stage_1_completed_at or now
                batch.error_message = "Stage 1 worker interrupted; remaining eligible jobs are preserved safely."
                batch.expires_at = None
            elif batch.cancel_requested:
                batch.status = ApplicationBatch.STATUS_CANCELLED
                batch.cancelled_at = batch.cancelled_at or now
                batch.completed_at = now
                batch.expires_at = None if has_protected else default_execution_expiry()
            elif any(it.state == ApplicationBatchItem.STATE_CONFIRMED for it in items) or has_protected:
                batch.status = ApplicationBatch.STATUS_PARTIAL
                batch.completed_at = now
                batch.error_message = "Batch worker interrupted after partial execution; inspect uncertain or incomplete items."
                batch.expires_at = None if has_protected else default_execution_expiry()
            else:
                batch.status = ApplicationBatch.STATUS_FAILED
                batch.completed_at = now
                batch.error_message = "Batch worker timed out or crashed before completing execution."
                batch.expires_at = default_execution_expiry()
            batch.save()
            recovered += 1

    return recovered


@transaction.atomic
def cleanup_expired_batches(*, user=None) -> int:
    """Clean expired temporary batch and execution records while strictly protecting active/uncertain rows."""
    recover_stale_batches(user=user)
    exec_cleaned = cleanup_expired_application_executions(user=user)

    today = timezone.localdate()
    quota_qs = DailyBatchQuota.objects.filter(quota_date__lt=today - timedelta(days=2))
    if user is not None:
        quota_qs = quota_qs.filter(user=user)
    quota_qs.delete()

    now = timezone.now()
    batch_qs = (
        ApplicationBatch.objects.select_for_update(of=("self",), skip_locked=True)
        .filter(
            expires_at__isnull=False,
            expires_at__lte=now,
            status__in=ApplicationBatch.TERMINAL_STATUSES,
        )
    )
    if user is not None:
        batch_qs = batch_qs.filter(user=user)

    deletable_ids: list = []
    for batch in batch_qs:
        if not _batch_has_protected_state(batch):
            deletable_ids.append(batch.id)

    batch_deleted = 0
    if deletable_ids:
        batch_deleted, _ = ApplicationBatch.objects.filter(pk__in=deletable_ids).delete()
    return exec_cleaned + batch_deleted


def _check_portal_session_for_job(user, job: CanonicalJob) -> None:
    """Verify the destination's PortalConnection is not expired or errored when one governs it."""
    conn = resolve_submission_connection(user, job)
    _payload, err_code, err_msg = check_portal_connection_health(
        conn,
        expire_reason="Portal session expired before batch submission.",
    )
    if err_code:
        raise ExecutionPreconditionError(err_msg, code="portal_session_expired")


def create_batch(
    user,
    *,
    sources: list[str] | None = None,
    trigger_type: str = ApplicationBatch.TRIGGER_MANUAL,
    auto_authorize_stage_1: bool = False,
) -> ApplicationBatch:
    """Create a pending batch atomically while guarding concurrent runs and unresolved outcomes."""
    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)
        cleanup_expired_batches(user=user)
        rule = get_or_create_batch_rule(user)

        active_batch = ApplicationBatch.objects.filter(
            user=user,
            status__in=ApplicationBatch.ACTIVE_STATUSES,
        ).first()
        if active_batch is not None:
            raise BatchError(
                "A batch automation run is already active.",
                code="batch_already_running",
                http_status=409,
                details={"batch_id": str(active_batch.id)},
            )

        unresolved_exec = ApplicationExecution.objects.filter(user=user).filter(
            Q(
                status__in={
                    ApplicationExecution.STATUS_QUEUED,
                    ApplicationExecution.STATUS_EXECUTING,
                    ApplicationExecution.STATUS_UNCERTAIN,
                }
            )
            | Q(retry_blocked=True)
        ).first()
        if unresolved_exec is not None:
            raise BatchError(
                "Unresolved or active application executions exist. Resolve uncertain outcomes or wait for active submissions first.",
                code="unresolved_executions_exist",
                http_status=409,
                details={"execution_id": str(unresolved_exec.id), "status": unresolved_exec.status},
            )

        pending_stage_2 = ApplicationBatch.objects.filter(
            user=user,
            status=ApplicationBatch.STATUS_STAGE_2_READY,
        ).first()
        if pending_stage_2 is not None:
            raise BatchError(
                "Current batch still awaits your Stage 2 decision on remaining eligible jobs.",
                code="stage_2_decision_pending",
                http_status=409,
                details={"batch_id": str(pending_stage_2.id)},
            )

        stale_discovery_cutoff = timezone.now() - timedelta(seconds=STALE_DISCOVERY_SECONDS)
        active_discovery = DiscoveryRun.objects.filter(
            user=user,
            status__in={DiscoveryRun.STATUS_PENDING, DiscoveryRun.STATUS_RUNNING},
            updated_at__gte=stale_discovery_cutoff,
        ).first()
        if active_discovery is not None:
            raise BatchError(
                "A standalone discovery run is currently active. Wait for it to finish before starting a batch.",
                code="discovery_already_running",
                http_status=409,
                details={"discovery_run_id": str(active_discovery.id)},
            )

        selected_sources = sources if sources is not None else (list(rule.enabled_sources or []) or None)
        try:
            run, run_created = create_discovery_run(
                user,
                sources=selected_sources,
                trigger_type=(
                    DiscoveryRun.TRIGGER_SCHEDULED
                    if trigger_type == ApplicationBatch.TRIGGER_SCHEDULED
                    else DiscoveryRun.TRIGGER_MANUAL
                ),
            )
        except ValueError as exc:
            raise BatchError(str(exc), code="invalid_sources", http_status=400) from exc

        if not run_created or ApplicationBatch.objects.filter(discovery_run=run).exists():
            raise BatchError(
                "Discovery run conflict detected; retry once the active discovery finishes.",
                code="discovery_already_running",
                http_status=409,
            )

        now = timezone.now()
        batch = ApplicationBatch.objects.create(
            user=user,
            discovery_run=run,
            trigger_type=trigger_type,
            status=ApplicationBatch.STATUS_PENDING,
            sources_requested=list(run.sources_requested),
            rules_snapshot=serialize_rule_snapshot(rule),
            stage_1_auto_authorized=bool(auto_authorize_stage_1),
            started_at=now,
        )
        rule.last_batch_at = now
        if rule.schedule_enabled:
            rule.next_batch_at = now + timedelta(minutes=rule.schedule_interval_minutes)
        rule.save(update_fields=["last_batch_at", "next_batch_at", "updated_at"])
        return batch


def _set_item_outcome(
    item: ApplicationBatchItem,
    *,
    state: str,
    reason: str = "",
    detail: str = "",
    stage_bucket: str | None = None,
) -> ApplicationBatchItem:
    item.state = state
    if stage_bucket is not None:
        item.stage_bucket = stage_bucket
    item.skip_reason = reason[:64]
    item.skip_detail = detail[:255]
    item.save()
    return item


def _outcome_from_precondition(item: ApplicationBatchItem, exc: ExecutionPreconditionError) -> tuple[ApplicationBatchItem, str]:
    target_state = (
        ApplicationBatchItem.STATE_PENDING_APPROVAL
        if exc.code in RECOVERABLE_APPROVAL_CODES
        else ApplicationBatchItem.STATE_SKIPPED
    )
    _set_item_outcome(item, state=target_state, reason=exc.code, detail=str(exc))
    return item, target_state


def _check_prior_job_execution(user, item: ApplicationBatchItem) -> bool:
    """Return True if a prior/active ApplicationExecution already locks or resolves this job."""
    prior = (
        ApplicationExecution.objects.filter(user=user, canonical_job=item.canonical_job)
        .order_by("-updated_at")
        .first()
    )
    if prior is None:
        return False

    if prior.status == ApplicationExecution.STATUS_CONFIRMED:
        _set_item_outcome(
            item,
            state=ApplicationBatchItem.STATE_SKIPPED,
            reason="already_confirmed",
            detail="Application was already confirmed for this job in the current session.",
        )
        return True
    if prior.retry_blocked or prior.status == ApplicationExecution.STATUS_UNCERTAIN:
        item.execution = prior
        item.retry_blocked = True
        item.confirmation_reference = prior.confirmation_reference
        item.execution_stage = prior.execution_stage
        _set_item_outcome(
            item,
            state=ApplicationBatchItem.STATE_UNCERTAIN,
            reason="uncertain_retry_blocked",
            detail=prior.failure_message or "Previous submission outcome is uncertain and retry-blocked.",
        )
        return True
    if prior.status in {ApplicationExecution.STATUS_QUEUED, ApplicationExecution.STATUS_EXECUTING}:
        item.execution = prior
        _set_item_outcome(
            item,
            state=ApplicationBatchItem.STATE_SKIPPED,
            reason="already_executing",
            detail="Submission execution is already in progress for this job.",
        )
        return True
    return False


def _evaluate_and_snapshot_item(batch: ApplicationBatch, item: ApplicationBatchItem, *, use_ai: bool) -> JobEvaluation:
    """Ensure Phase 8 evaluation exists and is fresh, updating batch item snapshots."""
    ev, _ = request_job_evaluation(user=batch.user, job=item.canonical_job, refresh=False)
    if ev.status in {
        JobEvaluation.STATUS_PENDING,
        JobEvaluation.STATUS_PROCESSING,
        JobEvaluation.STATUS_STALE,
    } or is_evaluation_stale(ev):
        if ev.status == JobEvaluation.STATUS_COMPLETED:
            ev.status = JobEvaluation.STATUS_STALE
            ev.save(update_fields=["status", "updated_at"])
        ev = run_job_evaluation(ev, use_ai=use_ai)

    item.evaluation = ev
    item.eligibility_status = ev.eligibility_status
    item.suitability_score = ev.suitability_score
    item.priority_category = ev.priority_category
    item.save(update_fields=["evaluation", "eligibility_status", "suitability_score", "priority_category", "updated_at"])
    return ev


def _validate_item_destination_and_deadline(
    batch: ApplicationBatch,
    item: ApplicationBatchItem,
    rules: dict[str, Any],
) -> tuple[bool, str, str]:
    job = item.canonical_job
    if job.application_deadline is not None and job.application_deadline <= timezone.now():
        return False, "job_expired", "Job application deadline has passed."

    dest = resolve_destination_connector_info(job)
    if dest["support_level"] == ApplicationExecution.SUPPORT_UNSUPPORTED:
        return False, "unsupported_destination", dest["reason"]

    allowed_dests = set(rules.get("allowed_destinations") or [])
    if dest["connector"] not in allowed_dests:
        return (
            False,
            "destination_not_allowed_by_rule",
            f"Destination '{dest['connector']}' is excluded by batch configuration.",
        )
    return True, dest["connector"], ""


def execute_batch_item(
    batch: ApplicationBatch,
    item: ApplicationBatchItem,
    *,
    allow_auto_authorize: bool,
    expected_hash: str = "",
    require_explicit_reauth_after_invalidation: bool = True,
    runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> tuple[ApplicationBatchItem, str]:
    """Run all safety, readiness, sensitive, authorization, concurrency, and daily quota gates for one item.

    Returns (updated_item, dispatch_outcome), where dispatch_outcome in:
    'executed', 'concurrency_limit_reached', 'daily_limit_reached', 'skipped', 'pending_approval', 'cancelled'.
    """
    batch.refresh_from_db()
    if batch.cancel_requested:
        return (
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_SKIPPED,
                reason="batch_cancelled",
                detail="Batch cancelled before submission.",
            ),
            "cancelled",
        )

    item.canonical_job = CanonicalJob.objects.select_related("analysis").get(pk=item.canonical_job_id)
    if _check_prior_job_execution(batch.user, item):
        return item, "skipped"

    rules = batch.rules_snapshot or {}
    ev = _evaluate_and_snapshot_item(batch, item, use_ai=bool(rules.get("run_ai_evaluation", False)))
    if ev.eligibility_status != JobEvaluation.ELIGIBILITY_ELIGIBLE:
        reason = "ineligible" if ev.eligibility_status == JobEvaluation.ELIGIBILITY_INELIGIBLE else "unknown_eligibility"
        return (
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_EXCLUDED,
                stage_bucket=ApplicationBatchItem.BUCKET_EXCLUDED,
                reason=reason,
                detail=f"Job excluded from submission because eligibility is '{ev.eligibility_status}'.",
            ),
            "skipped",
        )

    ok_dest, reason_or_conn, dest_msg = _validate_item_destination_and_deadline(batch, item, rules)
    if not ok_dest:
        return (
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_SKIPPED,
                reason=reason_or_conn,
                detail=dest_msg,
            ),
            "skipped",
        )

    try:
        _check_portal_session_for_job(batch.user, item.canonical_job)
    except ExecutionPreconditionError as exc:
        return (
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_PENDING_APPROVAL,
                reason=exc.code,
                detail=str(exc),
            ),
            "pending_approval",
        )

    prep, _ = safe_request_application_preparation(user=batch.user, job=item.canonical_job)
    if prep.status in {
        ApplicationPreparation.STATUS_NOT_STARTED,
        ApplicationPreparation.STATUS_PROCESSING,
        ApplicationPreparation.STATUS_STALE,
    }:
        prep = run_application_preparation(prep, use_ai_answers=bool(rules.get("run_ai_answers", False)))
    item.preparation = prep
    item.save(update_fields=["preparation", "updated_at"])

    try:
        check = revalidate_execution_readiness_and_auth(
            prep,
            require_authorization=False,
            verify_resume_bytes=True,
        )
    except ExecutionPreconditionError as exc:
        return _outcome_from_precondition(item, exc)

    live_hash = check["payload_hash"]
    if expected_hash and expected_hash.strip() != live_hash:
        _set_item_outcome(
            item,
            state=ApplicationBatchItem.STATE_PENDING_APPROVAL,
            reason="content_hash_mismatch",
            detail="Reviewed package hash is stale after recent edits. Re-authorize updated content.",
        )
        return item, "pending_approval"

    existing_exec = ApplicationExecution.objects.filter(preparation=prep).first()
    requires_sensitive = bool(check["requires_sensitive_ack"])
    existing_valid_auth = (
        existing_exec is not None
        and existing_exec.is_authorized
        and existing_exec.authorized_payload_hash == live_hash
        and existing_exec.failure_category != "authorization_invalidated"
        and (not requires_sensitive or existing_exec.sensitive_acknowledged)
    )

    if not existing_valid_auth:
        if requires_sensitive:
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_PENDING_APPROVAL,
                reason="sensitive_acknowledgment_required",
                detail="Sensitive declarations require explicit review and authorization on the Preparation page.",
            )
            return item, "pending_approval"

        auth_hash_invalidated = (
            existing_exec is not None
            and (
                existing_exec.failure_category == "authorization_invalidated"
                or (
                    existing_exec.is_authorized
                    and bool(existing_exec.authorized_payload_hash)
                    and existing_exec.authorized_payload_hash != live_hash
                )
            )
        )
        if require_explicit_reauth_after_invalidation and auth_hash_invalidated and expected_hash.strip() != live_hash:
            if existing_exec.is_authorized:
                ApplicationExecution.objects.filter(pk=existing_exec.pk).update(
                    is_authorized=False,
                    authorized_payload_hash="",
                    authorized_at=None,
                    sensitive_acknowledged=False,
                    failure_category="authorization_invalidated",
                    failure_message="Application content changed after prior authorization.",
                    status=ApplicationExecution.STATUS_AWAITING_AUTHORIZATION,
                    updated_at=timezone.now(),
                )
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_PENDING_APPROVAL,
                reason="authorization_invalidated",
                detail="Previous authorization was invalidated by data edits. Explicitly re-authorize updated package.",
            )
            return item, "pending_approval"

        if not allow_auto_authorize:
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_PENDING_APPROVAL,
                reason="user_authorization_required",
                detail="Batch rules require explicit user authorization before submitting.",
            )
            return item, "pending_approval"

    # Atomically claim concurrency slot, daily quota, auto-authorization (only if allowed & slots available), and execution lock together.
    max_concurrent = max(1, int(rules.get("max_concurrent_executions") or 1))
    max_daily = max(1, int(rules.get("max_applications_per_day") or 15))
    today = timezone.localdate()

    with transaction.atomic():
        User.objects.select_for_update().get(pk=batch.user_id)
        locked_batch = ApplicationBatch.objects.select_for_update(of=("self",)).get(pk=batch.pk)
        locked_item = ApplicationBatchItem.objects.select_for_update(of=("self",)).get(pk=item.pk)

        if locked_batch.cancel_requested:
            return (
                _set_item_outcome(
                    locked_item,
                    state=ApplicationBatchItem.STATE_SKIPPED,
                    reason="batch_cancelled",
                    detail="Batch cancelled before queueing execution.",
                ),
                "cancelled",
            )

        recover_stale_application_executions(user=batch.user)
        active_execs = ApplicationExecution.objects.filter(
            user=batch.user,
            status__in={ApplicationExecution.STATUS_QUEUED, ApplicationExecution.STATUS_EXECUTING},
        ).count()
        if active_execs >= max_concurrent:
            return locked_item, "concurrency_limit_reached"

        quota, _ = DailyBatchQuota.objects.select_for_update().get_or_create(
            user=batch.user,
            quota_date=today,
            defaults={"attempts_count": 0},
        )
        if quota.attempts_count >= max_daily:
            return (
                _set_item_outcome(
                    locked_item,
                    state=ApplicationBatchItem.STATE_REMAINING
                    if locked_batch.status == ApplicationBatch.STATUS_EXECUTING_STAGE_1
                    else ApplicationBatchItem.STATE_SKIPPED,
                    reason="daily_limit_reached",
                    detail=f"Daily application limit ({max_daily}) reached.",
                ),
                "daily_limit_reached",
            )

        if not existing_valid_auth:
            try:
                authorize_preparation_execution(
                    prep,
                    expected_content_hash=live_hash,
                    sensitive_acknowledged=False,
                )
            except ExecutionPreconditionError as exc:
                return _outcome_from_precondition(locked_item, exc)

        try:
            execution = start_application_execution(prep, expected_content_hash=live_hash)
        except ExecutionPreconditionError as exc:
            return _outcome_from_precondition(locked_item, exc)

        DailyBatchQuota.objects.filter(pk=quota.pk).update(
            attempts_count=F("attempts_count") + 1,
            updated_at=timezone.now(),
        )
        locked_item.execution = execution
        locked_item.state = ApplicationBatchItem.STATE_QUEUED
        locked_item.execution_stage = "queued"
        locked_item.skip_reason = ""
        locked_item.skip_detail = ""
        locked_item.daily_quota_reserved = True
        locked_item.save()

    run_application_execution(str(execution.id), runner=runner)
    locked_item.refresh_from_db()
    execution.refresh_from_db()
    _apply_execution_to_item(locked_item, execution)
    return locked_item, "executed"


def run_batch_stage_1(
    batch_id: str,
    *,
    enqueue_analysis_fn: Callable[..., None] | None = None,
    runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> ApplicationBatch | None:
    """Execute Stage 1 end-to-end: discovery -> evaluation -> selection -> safe execution -> Stage 2 report."""
    with transaction.atomic():
        batch = (
            ApplicationBatch.objects.select_for_update(of=("self",))
            .select_related("discovery_run", "user")
            .filter(pk=batch_id)
            .first()
        )
        if batch is None:
            return None
        if batch.status != ApplicationBatch.STATUS_PENDING:
            return batch
        if batch.cancel_requested:
            return _finalize_batch_status_if_idle(batch)
        batch.status = ApplicationBatch.STATUS_DISCOVERING
        batch.started_at = batch.started_at or timezone.now()
        batch.save(update_fields=["status", "started_at", "updated_at"])

    rules = batch.rules_snapshot or {}
    run = batch.discovery_run
    if run is not None:
        source_results = list(run.source_results.all())
        noop_analysis = enqueue_analysis_fn or (lambda *_args, **_kwargs: None)
        for sr in source_results:
            batch.refresh_from_db()
            if batch.cancel_requested:
                break
            try:
                run_source_discovery(str(sr.id), enqueue_analysis_fn=noop_analysis)
            except SoftTimeLimitExceeded:
                raise
            except Exception as exc:
                logger.exception("Isolated source failure in batch_id=%s source=%s", batch.id, sr.source)
                DiscoverySourceResult.objects.filter(
                    pk=sr.id,
                    status__in={DiscoverySourceResult.STATUS_PENDING, DiscoverySourceResult.STATUS_RUNNING},
                ).update(
                    status=DiscoverySourceResult.STATUS_FAILED,
                    error_code=getattr(exc, "code", "source_error")[:64],
                    error_message=str(exc)[:255] or "Source discovery failed during batch execution.",
                    completed_at=timezone.now(),
                    updated_at=timezone.now(),
                )

        run = finalize_run_if_complete(str(run.id)) or DiscoveryRun.objects.get(pk=run.id)
        batch.total_listings_retrieved = run.total_retrieved
        batch.duplicate_listings_count = run.duplicate_listings_count
        batch.save(update_fields=["total_listings_retrieved", "duplicate_listings_count", "updated_at"])

    batch.refresh_from_db()
    if batch.cancel_requested:
        for it in batch.items.filter(state=ApplicationBatchItem.STATE_DISCOVERED):
            _set_item_outcome(
                it,
                state=ApplicationBatchItem.STATE_SKIPPED,
                reason="batch_cancelled",
                detail="Batch cancelled during discovery.",
            )
        return _finalize_batch_status_if_idle(batch)

    batch.status = ApplicationBatch.STATUS_EVALUATING
    batch.save(update_fields=["status", "updated_at"])

    use_ai_eval = bool(rules.get("run_ai_evaluation", False))
    items = list(batch.items.select_related("canonical_job", "canonical_job__analysis"))
    stage_1_pool: list[ApplicationBatchItem] = []

    for item in items:
        batch.refresh_from_db()
        if batch.cancel_requested:
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_SKIPPED,
                reason="batch_cancelled",
                detail="Batch cancelled during evaluation.",
            )
            continue

        if _check_prior_job_execution(batch.user, item):
            continue

        ev = _evaluate_and_snapshot_item(batch, item, use_ai=use_ai_eval)
        if ev.eligibility_status == JobEvaluation.ELIGIBILITY_INELIGIBLE:
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_EXCLUDED,
                stage_bucket=ApplicationBatchItem.BUCKET_EXCLUDED,
                reason="ineligible",
                detail="Excluded from automated application because eligibility is ineligible.",
            )
            continue
        if ev.eligibility_status != JobEvaluation.ELIGIBILITY_ELIGIBLE:
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_EXCLUDED,
                stage_bucket=ApplicationBatchItem.BUCKET_EXCLUDED,
                reason="unknown_eligibility",
                detail="Excluded from automated application because eligibility is unknown.",
            )
            continue

        ok_dest, reason_or_conn, dest_msg = _validate_item_destination_and_deadline(batch, item, rules)
        if not ok_dest:
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_SKIPPED,
                stage_bucket=ApplicationBatchItem.BUCKET_EXCLUDED,
                reason=reason_or_conn,
                detail=dest_msg,
            )
            continue

        allowed_priorities = set(rules.get("allowed_priorities") or ["high"])
        min_score = float(rules.get("min_suitability_score") or 0.0)
        score = float(ev.suitability_score) if ev.suitability_score is not None else 0.0

        if ev.priority_category in allowed_priorities and score >= min_score:
            stage_1_pool.append(item)
        else:
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_REMAINING,
                stage_bucket=ApplicationBatchItem.BUCKET_REMAINING,
                reason="below_stage_1_threshold",
                detail="Eligible job held for Stage 2 decision per batch priority/suitability rules.",
            )

    # Order Stage 1 candidates by priority rank and suitability score only (never location).
    stage_1_pool.sort(
        key=lambda it: (
            PRIORITY_RANK.get(it.priority_category, 0),
            float(it.suitability_score or 0.0),
        ),
        reverse=True,
    )
    max_batch = max(1, int(rules.get("max_applications_per_batch") or 10))
    stage_1_selected = stage_1_pool[:max_batch]
    stage_1_overflow = stage_1_pool[max_batch:]

    for item in stage_1_overflow:
        _set_item_outcome(
            item,
            state=ApplicationBatchItem.STATE_REMAINING,
            stage_bucket=ApplicationBatchItem.BUCKET_REMAINING,
            reason="batch_limit_reached",
            detail=f"Eligible job held for Stage 2 because Stage 1 batch limit ({max_batch}) was reached.",
        )

    for item in stage_1_selected:
        item.stage_bucket = ApplicationBatchItem.BUCKET_STAGE_1
        item.state = ApplicationBatchItem.STATE_EVALUATED
        item.save(update_fields=["stage_bucket", "state", "updated_at"])

    batch.refresh_from_db()
    if batch.cancel_requested:
        for item in stage_1_selected:
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_SKIPPED,
                reason="batch_cancelled",
                detail="Batch cancelled prior to Stage 1 execution.",
            )
        return _finalize_batch_status_if_idle(batch)

    batch.status = ApplicationBatch.STATUS_EXECUTING_STAGE_1
    batch.save(update_fields=["status", "updated_at"])

    allow_auto_auth = (not bool(rules.get("require_user_authorization", True))) or bool(batch.stage_1_auto_authorized)
    hit_daily_cap = False
    for item in stage_1_selected:
        batch.refresh_from_db()
        if batch.cancel_requested or hit_daily_cap:
            reason = "daily_limit_reached" if hit_daily_cap else "batch_cancelled"
            state = ApplicationBatchItem.STATE_REMAINING if hit_daily_cap else ApplicationBatchItem.STATE_SKIPPED
            detail = (
                "Held for Stage 2 because daily application limit was reached."
                if hit_daily_cap
                else "Batch cancelled before executing this job."
            )
            _set_item_outcome(item, state=state, reason=reason, detail=detail)
            continue

        _updated_item, outcome = execute_batch_item(
            batch,
            item,
            allow_auto_authorize=allow_auto_auth,
            require_explicit_reauth_after_invalidation=True,
            runner=runner,
        )
        if outcome == "daily_limit_reached":
            hit_daily_cap = True
        elif outcome == "concurrency_limit_reached":
            _set_item_outcome(
                item,
                state=ApplicationBatchItem.STATE_REMAINING,
                stage_bucket=ApplicationBatchItem.BUCKET_REMAINING,
                reason="concurrency_limit_reached",
                detail="Deferred to Stage 2 because maximum concurrent execution limit is active.",
            )

    return _finalize_batch_status_if_idle(batch)


def apply_remaining_jobs(
    batch: ApplicationBatch,
    *,
    decision: str,
    item_ids: list[str] | None = None,
    confirm_execution: bool = False,
    expected_hashes: dict[str, str] | None = None,
    runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    async_dispatch_fn: Callable[[str, str, bool, str], None] | None = None,
) -> dict[str, Any]:
    """Handle Stage 2 remaining job decisions ('apply_all', 'apply_selected', 'skip') with full revalidation."""
    expected_hashes = expected_hashes or {}
    now = timezone.now()

    with transaction.atomic():
        User.objects.select_for_update().get(pk=batch.user_id)
        locked_batch = ApplicationBatch.objects.select_for_update(of=("self",)).get(pk=batch.pk)

        if locked_batch.status != ApplicationBatch.STATUS_STAGE_2_READY:
            raise BatchError(
                f"Stage 2 decision is not available while batch status is '{locked_batch.status}'.",
                code="stage_2_not_ready",
                http_status=409,
            )
        if locked_batch.cancel_requested:
            raise BatchError("Cannot apply after batch cancellation.", code="batch_cancelled", http_status=409)

        sync_batch_items_from_executions(batch=locked_batch)
        remaining_qs = locked_batch.items.select_related("canonical_job").filter(
            state=ApplicationBatchItem.STATE_REMAINING,
        )

        if decision == ApplicationBatch.DECISION_SKIP:
            skipped_count = remaining_qs.update(
                state=ApplicationBatchItem.STATE_SKIPPED,
                skip_reason="user_skipped_remaining",
                skip_detail="Skipped by user in Stage 2.",
                updated_at=now,
            )
            locked_batch.stage_2_decision = ApplicationBatch.DECISION_SKIP
            locked_batch.stage_2_decided_at = now
            locked_batch.save(update_fields=["stage_2_decision", "stage_2_decided_at", "updated_at"])
            _finalize_batch_status_if_idle(locked_batch)
            return {"decision": decision, "skipped_count": skipped_count, "selected_count": 0}

        if decision not in {ApplicationBatch.DECISION_APPLY_ALL, ApplicationBatch.DECISION_APPLY_SELECTED}:
            raise BatchError("Invalid Stage 2 decision.", code="invalid_decision", http_status=400)

        remaining_items = list(remaining_qs)
        if not remaining_items:
            raise BatchError("No remaining eligible jobs exist in this batch.", code="no_remaining_jobs", http_status=409)

        rules = locked_batch.rules_snapshot or {}
        max_batch = max(1, int(rules.get("max_applications_per_batch") or 10))
        daily_status = get_daily_quota_status(locked_batch.user)

        if decision == ApplicationBatch.DECISION_APPLY_SELECTED:
            requested_ids = [str(i) for i in (item_ids or [])]
            if not requested_ids:
                raise BatchError("Select at least one remaining eligible job.", code="empty_selection", http_status=400)
            by_id = {str(it.id): it for it in remaining_items}
            unknown_ids = [rid for rid in requested_ids if rid not in by_id]
            if unknown_ids:
                raise BatchError(
                    "One or more selected items are not remaining eligible jobs in this batch.",
                    code="invalid_selection",
                    http_status=400,
                    details={"invalid_item_ids": unknown_ids},
                )
            if len(requested_ids) > max_batch:
                raise BatchError(
                    f"Selection exceeds maximum applications per batch ({max_batch}).",
                    code="batch_limit_exceeded",
                    http_status=400,
                )
            if daily_status["remaining_today"] <= 0:
                raise BatchError(
                    "Daily application limit reached for today.",
                    code="daily_limit_reached",
                    http_status=409,
                )
            selected_items = [by_id[rid] for rid in requested_ids]
            unselected = [it for it in remaining_items if str(it.id) not in set(requested_ids)]
            for it in unselected:
                _set_item_outcome(
                    it,
                    state=ApplicationBatchItem.STATE_SKIPPED,
                    reason="not_selected_in_stage_2",
                    detail="Not selected during Stage 2 user decision.",
                )
        else:
            remaining_items.sort(
                key=lambda it: (PRIORITY_RANK.get(it.priority_category, 0), float(it.suitability_score or 0.0)),
                reverse=True,
            )
            selected_items = remaining_items[:max_batch]
            overflow = remaining_items[max_batch:]
            for it in overflow:
                _set_item_outcome(
                    it,
                    state=ApplicationBatchItem.STATE_SKIPPED,
                    reason="batch_limit_reached",
                    detail=f"Exceeded Stage 2 batch limit ({max_batch}).",
                )

        for it in selected_items:
            it.stage_bucket = ApplicationBatchItem.BUCKET_STAGE_2
            it.state = ApplicationBatchItem.STATE_EVALUATED
            it.save(update_fields=["stage_bucket", "state", "updated_at"])

        locked_batch.status = ApplicationBatch.STATUS_EXECUTING_STAGE_2
        locked_batch.stage_2_decision = decision
        locked_batch.stage_2_decided_at = now
        locked_batch.save(update_fields=["status", "stage_2_decision", "stage_2_decided_at", "updated_at"])

    allow_auto = bool(confirm_execution) or not bool((locked_batch.rules_snapshot or {}).get("require_user_authorization", True))
    if async_dispatch_fn is not None:
        for it in selected_items:
            async_dispatch_fn(
                str(locked_batch.id),
                str(it.id),
                allow_auto,
                str(expected_hashes.get(str(it.id), "")),
            )
        return {"decision": decision, "selected_count": len(selected_items), "dispatched_async": True}

    executed_count = 0
    for it in selected_items:
        _item, outcome = execute_batch_item(
            locked_batch,
            it,
            allow_auto_authorize=allow_auto,
            expected_hash=str(expected_hashes.get(str(it.id), "")),
            require_explicit_reauth_after_invalidation=True,
            runner=runner,
        )
        if outcome == "executed":
            executed_count += 1
        elif outcome == "concurrency_limit_reached":
            _set_item_outcome(
                it,
                state=ApplicationBatchItem.STATE_SKIPPED,
                reason="concurrency_limit_reached",
                detail="Skipped because concurrency limit was active.",
            )

    _finalize_batch_status_if_idle(locked_batch)
    return {"decision": decision, "selected_count": len(selected_items), "executed_count": executed_count}


@transaction.atomic
def cancel_batch(batch: ApplicationBatch) -> ApplicationBatch:
    """Cancel an active or Stage-2-pending batch safely without aborting live in-flight submissions."""
    locked = ApplicationBatch.objects.select_for_update(of=("self",)).get(pk=batch.pk)
    if locked.status in ApplicationBatch.TERMINAL_STATUSES:
        return locked

    locked.cancel_requested = True
    locked.cancelled_at = locked.cancelled_at or timezone.now()
    locked.save(update_fields=["cancel_requested", "cancelled_at", "updated_at"])

    cancellable = locked.items.select_related("preparation", "execution").filter(
        state__in={
            ApplicationBatchItem.STATE_DISCOVERED,
            ApplicationBatchItem.STATE_EVALUATED,
            ApplicationBatchItem.STATE_REMAINING,
            ApplicationBatchItem.STATE_PENDING_APPROVAL,
        }
    )
    for it in cancellable:
        _set_item_outcome(
            it,
            state=ApplicationBatchItem.STATE_SKIPPED,
            reason="batch_cancelled",
            detail="Cancelled by user.",
        )

    # Cancel QUEUED (not yet EXECUTING) items safely under execution lock.
    for it in locked.items.select_related("preparation", "execution").filter(state=ApplicationBatchItem.STATE_QUEUED):
        if it.execution is not None:
            locked_ex = ApplicationExecution.objects.select_for_update(of=("self",)).filter(pk=it.execution_id).first()
            if locked_ex is not None and locked_ex.status == ApplicationExecution.STATUS_QUEUED:
                skip_application_execution(locked_ex.preparation, reason="Batch cancelled prior to browser start.")
                _apply_execution_to_item(it, locked_ex)

    return _finalize_batch_status_if_idle(locked)


def build_batch_report(batch: ApplicationBatch) -> dict[str, Any]:
    """Derive an exact, non-double-counted Stage 2 operational report from actual batch and execution records."""
    batch = _finalize_batch_status_if_idle(batch)
    items = list(
        batch.items.select_related(
            "canonical_job",
            "evaluation",
            "preparation",
            "execution",
        ).order_by("-suitability_score", "canonical_job__title", "id")
    )

    total_jobs_discovered = len(items)
    sightings_total = sum(it.sightings_count for it in items)
    run_retrieved = batch.discovery_run.total_retrieved if batch.discovery_run else batch.total_listings_retrieved
    run_duplicates = (
        batch.discovery_run.duplicate_listings_count
        if batch.discovery_run
        else batch.duplicate_listings_count
    )

    within_run_duplicates = sum(max(0, it.sightings_count - 1) for it in items)
    known_duplicates = sum(1 for it in items if it.discovery_outcome == ApplicationBatchItem.DISCOVERY_DUPLICATE)

    eligible_jobs = sum(1 for it in items if it.eligibility_status == JobEvaluation.ELIGIBILITY_ELIGIBLE)
    ineligible_jobs = sum(1 for it in items if it.eligibility_status == JobEvaluation.ELIGIBILITY_INELIGIBLE)
    unknown_eligibility = sum(
        1
        for it in items
        if it.eligibility_status not in {JobEvaluation.ELIGIBILITY_ELIGIBLE, JobEvaluation.ELIGIBILITY_INELIGIBLE}
        and it.state != ApplicationBatchItem.STATE_DISCOVERED
    )

    priority_breakdown = {
        "high": sum(1 for it in items if it.priority_category == "high"),
        "medium": sum(1 for it in items if it.priority_category == "medium"),
        "low": sum(1 for it in items if it.priority_category == "low"),
        "not_actionable": sum(1 for it in items if it.priority_category not in {"high", "medium", "low"}),
    }

    confirmed = [it for it in items if it.state == ApplicationBatchItem.STATE_CONFIRMED]
    failed = [it for it in items if it.state == ApplicationBatchItem.STATE_FAILED]
    uncertain = [it for it in items if it.state == ApplicationBatchItem.STATE_UNCERTAIN]
    pending_approval = [it for it in items if it.state == ApplicationBatchItem.STATE_PENDING_APPROVAL]
    in_progress = [it for it in items if it.state in ApplicationBatchItem.ACTIVE_ITEM_STATES]
    remaining = [
        it
        for it in items
        if it.state == ApplicationBatchItem.STATE_REMAINING
        and it.eligibility_status == JobEvaluation.ELIGIBILITY_ELIGIBLE
    ]
    skipped = [it for it in items if it.state in {ApplicationBatchItem.STATE_SKIPPED, ApplicationBatchItem.STATE_EXCLUDED}]

    remaining.sort(
        key=lambda it: (PRIORITY_RANK.get(it.priority_category, 0), float(it.suitability_score or 0.0)),
        reverse=True,
    )

    reason_counts: dict[str, int] = {}
    skipped_rows: list[dict[str, Any]] = []
    for it in skipped:
        reason = it.skip_reason or it.state
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
        skipped_rows.append(
            {
                "item_id": str(it.id),
                "canonical_job_id": str(it.canonical_job_id),
                "title": it.canonical_job.title,
                "company_name": it.canonical_job.company_name,
                "state": it.state,
                "reason": reason,
                "detail": it.skip_detail,
            }
        )

    def _serialize_action_item(it: ApplicationBatchItem) -> dict[str, Any]:
        dest = resolve_destination_connector_info(it.canonical_job)
        prep = it.preparation
        payload_hash = ""
        requires_sensitive = False
        if prep is not None:
            try:
                chk = revalidate_execution_readiness_and_auth(
                    prep,
                    require_authorization=False,
                    verify_resume_bytes=False,
                    persist_readiness=False,
                )
                payload_hash = chk["payload_hash"]
                requires_sensitive = bool(chk["requires_sensitive_ack"])
            except ExecutionPreconditionError:
                payload_hash = ""
        return {
            "item_id": str(it.id),
            "canonical_job_id": str(it.canonical_job_id),
            "preparation_id": str(prep.id) if prep else None,
            "execution_id": str(it.execution_id) if it.execution_id else None,
            "title": it.canonical_job.title,
            "company_name": it.canonical_job.company_name,
            "location": it.canonical_job.location or "Unknown",
            "eligibility_status": it.eligibility_status,
            "suitability_score": it.suitability_score,
            "priority_category": it.priority_category,
            "destination_connector": dest["connector"],
            "destination_support": dest["support_level"],
            "state": it.state,
            "reason": it.skip_reason,
            "detail": it.skip_detail,
            "payload_hash": payload_hash,
            "requires_sensitive_ack": requires_sensitive,
            "confirmation_reference": it.confirmation_reference,
            "retry_blocked": it.retry_blocked,
        }

    source_results = []
    if batch.discovery_run is not None:
        for sr in batch.discovery_run.source_results.all():
            source_results.append(
                {
                    "source": sr.source,
                    "status": sr.status,
                    "retrieved_count": sr.retrieved_count,
                    "new_count": sr.new_count,
                    "updated_count": sr.updated_count,
                    "duplicate_count": sr.duplicate_count,
                    "error_code": sr.error_code,
                    "error_message": sr.error_message,
                }
            )

    return {
        "batch_id": str(batch.id),
        "status": batch.status,
        "trigger_type": batch.trigger_type,
        "stage_2_decision": batch.stage_2_decision,
        "cancel_requested": batch.cancel_requested,
        "total_jobs_discovered": total_jobs_discovered,
        "total_listings_retrieved": max(run_retrieved, sightings_total),
        "duplicate_jobs": run_duplicates,
        "within_run_duplicates_collapsed": within_run_duplicates,
        "previously_known_duplicates": known_duplicates,
        "eligible_jobs": eligible_jobs,
        "ineligible_jobs": ineligible_jobs,
        "unknown_eligibility": unknown_eligibility,
        "priority_breakdown": priority_breakdown,
        "applications_confirmed": len(confirmed),
        "applications_failed": len(failed),
        "applications_uncertain": len(uncertain),
        "applications_pending_approval": len(pending_approval),
        "applications_in_progress": len(in_progress),
        "jobs_skipped": len(skipped),
        "remaining_eligible_count": len(remaining),
        "skipped_reason_counts": reason_counts,
        "jobs_skipped_with_reasons": skipped_rows,
        "remaining_eligible_jobs": [_serialize_action_item(it) for it in remaining],
        "pending_approval_jobs": [_serialize_action_item(it) for it in pending_approval],
        "uncertain_jobs": [_serialize_action_item(it) for it in uncertain],
        "confirmed_jobs": [_serialize_action_item(it) for it in confirmed],
        "failed_jobs": [_serialize_action_item(it) for it in failed],
        "source_results": source_results,
        "daily_quota": get_daily_quota_status(batch.user),
        "expires_at": batch.expires_at.isoformat() if batch.expires_at else None,
    }
