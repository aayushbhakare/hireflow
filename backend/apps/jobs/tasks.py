from datetime import timedelta
import logging

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.db import OperationalError, transaction
from django.db.models import Q
from django.utils import timezone
from kombu.exceptions import OperationalError as KombuOperationalError

_RETRY_DISPATCH_ERRORS = (KombuOperationalError, ConnectionError, OSError)

from apps.ai.types import AIServiceError, safe_ai_error_message

from .analyzer import JobDescriptionInputError, STALE_JOB_TASK_SECONDS, run_job_description_analysis
from .connectors.base import ConnectorError
from .discovery import (
    create_discovery_run,
    finalize_run_if_complete,
    run_source_discovery,
    sync_canonical_job_from_analysis,
)
from .evaluation import STALE_EVAL_TASK_SECONDS, run_job_evaluation
from .evaluation_evidence import build_candidate_evidence_snapshot, build_job_evidence_snapshot
from .models import (
    ApplicationAnswer,
    ApplicationPreparation,
    DiscoveryRun,
    DiscoverySchedule,
    DiscoverySourceResult,
    JobDescriptionAnalysis,
    JobEvaluation,
    ResumeRecommendation,
    TailoredResume,
)
from .preparation import (
    STALE_PREP_TASK_SECONDS,
    compute_preparation_readiness,
    run_application_preparation,
)
from .resume_recommendation import STALE_REC_TASK_SECONDS, run_resume_recommendation
from .resume_tailoring import STALE_TAILOR_TASK_SECONDS, run_resume_tailoring
from .application_answers import regenerate_single_answer

logger = logging.getLogger(__name__)


def _mark_job_analysis_failed(analysis_id: str, reason: str) -> None:
    JobDescriptionAnalysis.objects.filter(pk=analysis_id).update(
        status=JobDescriptionAnalysis.STATUS_FAILED,
        error_message=reason[:255],
        updated_at=timezone.now(),
    )


@shared_task(
    bind=True,
    max_retries=1,
    default_retry_delay=5,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=45,
    time_limit=60,
)
def analyze_job_description_task(self, analysis_id: str, force: bool = False) -> str:
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_JOB_TASK_SECONDS)
    with transaction.atomic():
        analysis = (
            JobDescriptionAnalysis.objects.select_for_update(of=("self",))
            .select_related("user")
            .filter(pk=analysis_id)
            .first()
        )
        if analysis is None:
            return "missing"
        if analysis.status == JobDescriptionAnalysis.STATUS_PROCESSING and analysis.updated_at >= stale_cutoff:
            return "skipped"
        if analysis.status == JobDescriptionAnalysis.STATUS_COMPLETED and not force:
            return "skipped"
        analysis.status = JobDescriptionAnalysis.STATUS_PROCESSING
        analysis.error_message = ""
        analysis.save(update_fields=["status", "error_message", "updated_at"])

    try:
        response = run_job_description_analysis(analysis)
    except SoftTimeLimitExceeded:
        logger.warning("Job analysis timed out for analysis_id=%s", analysis_id)
        _mark_job_analysis_failed(analysis_id, "Job description analysis timed out.")
        return "failed"
    except JobDescriptionInputError as exc:
        logger.info("Job analysis input rejected for analysis_id=%s", analysis_id)
        _mark_job_analysis_failed(analysis_id, str(exc)[:255])
        return "failed"
    except AIServiceError as exc:
        logger.warning("Job analysis AI failure for analysis_id=%s category=%s", analysis_id, exc.category)
        _mark_job_analysis_failed(analysis_id, safe_ai_error_message(exc))
        return "failed"
    except OperationalError as exc:
        logger.warning("Transient database error during job analysis analysis_id=%s", analysis_id)
        if self.request.retries < self.max_retries:
            JobDescriptionAnalysis.objects.filter(pk=analysis_id).update(
                status=JobDescriptionAnalysis.STATUS_PENDING,
                updated_at=timezone.now(),
            )
            try:
                raise self.retry(exc=exc)
            except _RETRY_DISPATCH_ERRORS:
                logger.exception("Retry dispatch failed for analysis_id=%s", analysis_id)
        _mark_job_analysis_failed(analysis_id, "Database error while analyzing job description.")
        return "failed"
    except Exception:
        logger.exception("Unexpected error during job analysis analysis_id=%s", analysis_id)
        _mark_job_analysis_failed(analysis_id, "Unexpected error while analyzing job description.")
        return "failed"

    job_info = response.data.get("job_info") or {}
    inferred_title = str(job_info.get("job_title") or "").strip()[:160]
    inferred_company = str(job_info.get("company_name") or "").strip()[:160]

    update_fields: dict = {
        "status": JobDescriptionAnalysis.STATUS_COMPLETED,
        "error_message": "",
        "prompt_version": response.prompt_version,
        "ai_provider": response.provider,
        "ai_model": response.model_id,
        "cache_hit": response.cache_hit,
        "fallback_used": response.fallback_used,
        "structured_data": response.data,
        "analyzed_at": timezone.now(),
        "updated_at": timezone.now(),
    }
    if not analysis.title_hint and inferred_title:
        update_fields["title_hint"] = inferred_title
    if not analysis.company_hint and inferred_company:
        update_fields["company_hint"] = inferred_company

    try:
        JobDescriptionAnalysis.objects.filter(pk=analysis_id).update(**update_fields)
        updated_analysis = JobDescriptionAnalysis.objects.filter(pk=analysis_id).first()
        if updated_analysis is not None:
            sync_canonical_job_from_analysis(updated_analysis)
    except Exception:
        logger.exception("Failed saving job analysis result analysis_id=%s", analysis_id)
        _mark_job_analysis_failed(analysis_id, "Failed to save job description analysis result.")
        return "failed"
    return "completed"


def enqueue_job_analysis(analysis_id: str, *, force: bool = False) -> None:
    def _dispatch():
        try:
            analyze_job_description_task.delay(analysis_id, force=force)
        except Exception:
            logger.exception("Failed to enqueue job description analysis analysis_id=%s", analysis_id)
            _mark_job_analysis_failed(
                analysis_id,
                "Background processing queue is unavailable. Retry when worker/broker is ready.",
            )

    transaction.on_commit(_dispatch)


def _mark_source_failed(source_result_id: str, code: str, message: str) -> None:
    now = timezone.now()
    sr = DiscoverySourceResult.objects.filter(pk=source_result_id).first()
    if sr is None:
        return
    DiscoverySourceResult.objects.filter(pk=source_result_id).update(
        status=DiscoverySourceResult.STATUS_FAILED,
        error_code=code[:64],
        error_message=message[:255],
        completed_at=now,
        updated_at=now,
    )
    finalize_run_if_complete(str(sr.run_id))


@shared_task(
    bind=True,
    max_retries=2,
    default_retry_delay=15,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=45,
    time_limit=60,
)
def run_source_discovery_task(self, source_result_id: str) -> str:
    try:
        return run_source_discovery(source_result_id, enqueue_analysis_fn=enqueue_job_analysis)
    except ConnectorError as exc:
        if exc.retryable and self.request.retries < self.max_retries:
            DiscoverySourceResult.objects.filter(pk=source_result_id).update(
                status=DiscoverySourceResult.STATUS_PENDING,
                error_code=exc.code[:64],
                error_message=str(exc)[:255],
                updated_at=timezone.now(),
            )
            try:
                raise self.retry(exc=exc)
            except _RETRY_DISPATCH_ERRORS:
                logger.exception("Retry dispatch failed for source_result_id=%s", source_result_id)
        _mark_source_failed(source_result_id, exc.code, str(exc))
        return "failed"
    except SoftTimeLimitExceeded:
        logger.warning("Job discovery timed out for source_result_id=%s", source_result_id)
        _mark_source_failed(source_result_id, "timeout", "Source discovery timed out.")
        return "failed"
    except Exception:
        logger.exception("Unexpected error during job discovery source_result_id=%s", source_result_id)
        _mark_source_failed(source_result_id, "unexpected_error", "Unexpected error while discovering jobs from source.")
        return "failed"


def enqueue_discovery_run(run: DiscoveryRun) -> None:
    source_ids = [str(sr_id) for sr_id in DiscoverySourceResult.objects.filter(run=run).values_list("id", flat=True)]

    def _dispatch():
        for sr_id in source_ids:
            try:
                run_source_discovery_task.delay(sr_id)
            except Exception:
                logger.exception("Failed dispatching source discovery source_result_id=%s", sr_id)
                _mark_source_failed(
                    sr_id,
                    "queue_unavailable",
                    "Background processing queue is unavailable. Retry when worker/broker is ready.",
                )

    transaction.on_commit(_dispatch)


@shared_task(acks_late=True, soft_time_limit=30, time_limit=45)
def dispatch_due_discovery_schedules_task() -> int:
    now = timezone.now()
    due_schedules = (
        DiscoverySchedule.objects.select_related("user")
        .filter(is_enabled=True, user__is_active=True)
        .filter(Q(next_run_at__isnull=True) | Q(next_run_at__lte=now))
    )
    dispatched = 0
    for schedule in due_schedules:
        try:
            run, created = create_discovery_run(
                schedule.user,
                sources=None,
                trigger_type=DiscoveryRun.TRIGGER_SCHEDULED,
            )
            if created:
                enqueue_discovery_run(run)
                dispatched += 1
        except Exception:
            logger.exception("Scheduled discovery dispatch failed for user_id=%s", schedule.user_id)
    return dispatched


def _mark_job_evaluation_failed(evaluation_id: str, reason: str) -> None:
    JobEvaluation.objects.filter(pk=evaluation_id).update(
        status=JobEvaluation.STATUS_FAILED,
        error_message=reason[:255],
        updated_at=timezone.now(),
    )


@shared_task(
    bind=True,
    max_retries=1,
    default_retry_delay=5,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=45,
    time_limit=60,
)
def evaluate_job_task(self, evaluation_id: str, force: bool = False) -> str:
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_EVAL_TASK_SECONDS)
    with transaction.atomic():
        evaluation = (
            JobEvaluation.objects.select_for_update(of=("self",))
            .select_related("user", "canonical_job")
            .filter(pk=evaluation_id)
            .first()
        )
        if evaluation is None:
            return "missing"
        if evaluation.status == JobEvaluation.STATUS_PROCESSING and evaluation.updated_at >= stale_cutoff:
            return "skipped"
        if evaluation.status == JobEvaluation.STATUS_COMPLETED and not force:
            return "skipped"
        evaluation.status = JobEvaluation.STATUS_PROCESSING
        evaluation.error_message = ""
        evaluation.save(update_fields=["status", "error_message", "updated_at"])

    try:
        run_job_evaluation(evaluation)
    except SoftTimeLimitExceeded:
        logger.warning("Job evaluation timed out for evaluation_id=%s", evaluation_id)
        _mark_job_evaluation_failed(evaluation_id, "Job evaluation timed out.")
        return "failed"
    except OperationalError as exc:
        logger.warning("Transient database error during job evaluation evaluation_id=%s", evaluation_id)
        if self.request.retries < self.max_retries:
            JobEvaluation.objects.filter(pk=evaluation_id).update(
                status=JobEvaluation.STATUS_PENDING,
                updated_at=timezone.now(),
            )
            try:
                raise self.retry(exc=exc)
            except _RETRY_DISPATCH_ERRORS:
                logger.exception("Retry dispatch failed for evaluation_id=%s", evaluation_id)
        _mark_job_evaluation_failed(evaluation_id, "Database error while evaluating job.")
        return "failed"
    except Exception:
        logger.exception("Unexpected error during job evaluation evaluation_id=%s", evaluation_id)
        _mark_job_evaluation_failed(evaluation_id, "Unexpected error while evaluating job.")
        return "failed"

    return "completed"


def enqueue_job_evaluation(evaluation_id: str, *, force: bool = False) -> None:
    def _dispatch():
        try:
            evaluate_job_task.delay(evaluation_id, force=force)
        except Exception:
            logger.exception("Failed to enqueue job evaluation evaluation_id=%s", evaluation_id)
            _mark_job_evaluation_failed(
                evaluation_id,
                "Background processing queue is unavailable. Retry when worker/broker is ready.",
            )

    transaction.on_commit(_dispatch)


def _mark_recommendation_failed(rec_id: str, reason: str) -> None:
    ResumeRecommendation.objects.filter(pk=rec_id).update(
        status=ResumeRecommendation.STATUS_FAILED,
        error_message=reason[:255],
        updated_at=timezone.now(),
    )


@shared_task(
    bind=True,
    max_retries=1,
    default_retry_delay=5,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=45,
    time_limit=60,
)
def recommend_resume_task(self, rec_id: str, force: bool = False) -> str:
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_REC_TASK_SECONDS)
    with transaction.atomic():
        rec = (
            ResumeRecommendation.objects.select_for_update(of=("self",))
            .select_related("user", "canonical_job")
            .filter(pk=rec_id)
            .first()
        )
        if rec is None:
            return "missing"
        if rec.status == ResumeRecommendation.STATUS_PROCESSING and rec.updated_at >= stale_cutoff:
            return "skipped"
        if rec.status == ResumeRecommendation.STATUS_COMPLETED and not force:
            return "skipped"
        rec.status = ResumeRecommendation.STATUS_PROCESSING
        rec.error_message = ""
        rec.save(update_fields=["status", "error_message", "updated_at"])

    try:
        run_resume_recommendation(rec)
    except SoftTimeLimitExceeded:
        _mark_recommendation_failed(rec_id, "Resume recommendation timed out.")
        return "failed"
    except OperationalError as exc:
        if self.request.retries < self.max_retries:
            ResumeRecommendation.objects.filter(pk=rec_id).update(
                status=ResumeRecommendation.STATUS_PENDING,
                updated_at=timezone.now(),
            )
            try:
                raise self.retry(exc=exc)
            except _RETRY_DISPATCH_ERRORS:
                logger.exception("Retry dispatch failed for rec_id=%s", rec_id)
        _mark_recommendation_failed(rec_id, "Database error while recommending resume.")
        return "failed"
    except Exception:
        logger.exception("Unexpected error during resume recommendation rec_id=%s", rec_id)
        _mark_recommendation_failed(rec_id, "Unexpected error while evaluating resumes.")
        return "failed"

    return "completed"


def enqueue_resume_recommendation(rec_id: str, *, force: bool = False) -> None:
    def _dispatch():
        try:
            recommend_resume_task.delay(rec_id, force=force)
        except Exception:
            logger.exception("Failed to enqueue resume recommendation rec_id=%s", rec_id)
            _mark_recommendation_failed(
                rec_id,
                "Background processing queue is unavailable. Retry when worker/broker is ready.",
            )

    transaction.on_commit(_dispatch)


def _mark_tailored_failed(tailored_id: str, reason: str) -> None:
    TailoredResume.objects.filter(pk=tailored_id).update(
        status=TailoredResume.STATUS_FAILED,
        error_message=reason[:255],
        updated_at=timezone.now(),
    )


@shared_task(
    bind=True,
    max_retries=1,
    default_retry_delay=5,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=45,
    time_limit=60,
)
def tailor_resume_task(self, tailored_id: str, use_ai: bool = True) -> str:
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_TAILOR_TASK_SECONDS)
    with transaction.atomic():
        tailored = (
            TailoredResume.objects.select_for_update(of=("self",))
            .select_related("user", "canonical_job", "source_resume")
            .filter(pk=tailored_id)
            .first()
        )
        if tailored is None:
            return "missing"
        if tailored.status == TailoredResume.STATUS_PROCESSING and tailored.updated_at >= stale_cutoff:
            return "skipped"
        if tailored.status in {TailoredResume.STATUS_PROPOSED, TailoredResume.STATUS_APPROVED}:
            return "skipped"
        tailored.status = TailoredResume.STATUS_PROCESSING
        tailored.error_message = ""
        tailored.save(update_fields=["status", "error_message", "updated_at"])

    try:
        run_resume_tailoring(tailored, use_ai=use_ai)
    except SoftTimeLimitExceeded:
        _mark_tailored_failed(tailored_id, "Resume tailoring timed out.")
        return "failed"
    except AIServiceError as exc:
        _mark_tailored_failed(tailored_id, safe_ai_error_message(exc))
        return "failed"
    except OperationalError as exc:
        if self.request.retries < self.max_retries:
            TailoredResume.objects.filter(pk=tailored_id).update(
                status=TailoredResume.STATUS_PENDING,
                updated_at=timezone.now(),
            )
            try:
                raise self.retry(exc=exc)
            except _RETRY_DISPATCH_ERRORS:
                logger.exception("Retry dispatch failed for tailored_id=%s", tailored_id)
        _mark_tailored_failed(tailored_id, "Database error while tailoring resume.")
        return "failed"
    except Exception:
        logger.exception("Unexpected error during resume tailoring tailored_id=%s", tailored_id)
        _mark_tailored_failed(tailored_id, "Unexpected error while tailoring resume.")
        return "failed"

    return "completed"


def enqueue_tailor_resume(tailored_id: str, *, use_ai: bool = True) -> None:
    def _dispatch():
        try:
            tailor_resume_task.delay(tailored_id, use_ai=use_ai)
        except Exception:
            logger.exception("Failed to enqueue resume tailoring tailored_id=%s", tailored_id)
            _mark_tailored_failed(
                tailored_id,
                "Background processing queue is unavailable. Retry when worker/broker is ready.",
            )

    transaction.on_commit(_dispatch)


def _mark_preparation_failed(prep_id: str, reason: str) -> None:
    ApplicationPreparation.objects.filter(pk=prep_id).update(
        status=ApplicationPreparation.STATUS_FAILED,
        error_message=reason[:255],
        updated_at=timezone.now(),
    )


@shared_task(
    bind=True,
    max_retries=1,
    default_retry_delay=5,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=60,
    time_limit=75,
)
def prepare_application_task(self, prep_id: str, force: bool = False, use_ai_answers: bool = False) -> str:
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_PREP_TASK_SECONDS)
    with transaction.atomic():
        prep = (
            ApplicationPreparation.objects.select_for_update(of=("self",))
            .select_related("user", "canonical_job", "selected_resume", "tailored_resume", "portal_connection")
            .filter(pk=prep_id)
            .first()
        )
        if prep is None:
            return "missing"
        if prep.status == ApplicationPreparation.STATUS_PROCESSING and prep.updated_at >= stale_cutoff:
            return "skipped"
        if (
            prep.status not in {
                ApplicationPreparation.STATUS_NOT_STARTED,
                ApplicationPreparation.STATUS_STALE,
                ApplicationPreparation.STATUS_FAILED,
                ApplicationPreparation.STATUS_PROCESSING,
            }
            and not force
        ):
            return "skipped"
        prep.status = ApplicationPreparation.STATUS_PROCESSING
        prep.error_message = ""
        prep.save(update_fields=["status", "error_message", "updated_at"])

    try:
        run_application_preparation(prep, use_ai_answers=use_ai_answers)
    except SoftTimeLimitExceeded:
        _mark_preparation_failed(prep_id, "Application preparation timed out.")
        return "failed"
    except OperationalError as exc:
        if self.request.retries < self.max_retries:
            ApplicationPreparation.objects.filter(pk=prep_id).update(
                status=ApplicationPreparation.STATUS_NOT_STARTED,
                updated_at=timezone.now(),
            )
            try:
                raise self.retry(exc=exc)
            except _RETRY_DISPATCH_ERRORS:
                logger.exception("Retry dispatch failed for prep_id=%s", prep_id)
        _mark_preparation_failed(prep_id, "Database error while preparing application.")
        return "failed"
    except Exception:
        logger.exception("Unexpected error during application preparation prep_id=%s", prep_id)
        _mark_preparation_failed(prep_id, "Unexpected error while preparing application.")
        return "failed"

    return "completed"


def enqueue_application_preparation(
    prep_id: str,
    *,
    force: bool = False,
    use_ai_answers: bool = False,
) -> None:
    def _dispatch():
        try:
            prepare_application_task.delay(prep_id, force=force, use_ai_answers=use_ai_answers)
        except Exception:
            logger.exception("Failed to enqueue application preparation prep_id=%s", prep_id)
            _mark_preparation_failed(
                prep_id,
                "Background processing queue is unavailable. Retry when worker/broker is ready.",
            )

    transaction.on_commit(_dispatch)


@shared_task(
    bind=True,
    max_retries=1,
    default_retry_delay=5,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=45,
    time_limit=60,
)
def regenerate_answer_task(self, answer_id: str, use_ai: bool = True) -> str:
    ans = (
        ApplicationAnswer.objects.select_related(
            "user",
            "canonical_job",
            "preparation",
            "preparation__evaluation",
        )
        .filter(pk=answer_id)
        .first()
    )
    if ans is None:
        return "missing"

    try:
        cand = build_candidate_evidence_snapshot(ans.user)
        job_snap = build_job_evidence_snapshot(ans.canonical_job)
        regenerate_single_answer(ans, cand=cand, job_snap=job_snap, use_ai=use_ai)
        compute_preparation_readiness(ans.preparation)
    except SoftTimeLimitExceeded:
        ApplicationAnswer.objects.filter(pk=answer_id).update(status=ApplicationAnswer.STATUS_FAILED)
        return "failed"
    except AIServiceError as exc:
        ApplicationAnswer.objects.filter(pk=answer_id).update(
            status=ApplicationAnswer.STATUS_FAILED,
            clarification_prompt=safe_ai_error_message(exc),
        )
        return "failed"
    except OperationalError as exc:
        if self.request.retries < self.max_retries:
            try:
                raise self.retry(exc=exc)
            except _RETRY_DISPATCH_ERRORS:
                logger.exception("Retry dispatch failed for answer_id=%s", answer_id)
        ApplicationAnswer.objects.filter(pk=answer_id).update(status=ApplicationAnswer.STATUS_FAILED)
        return "failed"
    except Exception:
        logger.exception("Unexpected error regenerating answer_id=%s", answer_id)
        ApplicationAnswer.objects.filter(pk=answer_id).update(status=ApplicationAnswer.STATUS_FAILED)
        return "failed"

    return "completed"


def enqueue_regenerate_answer(answer_id: str, *, use_ai: bool = True) -> None:
    def _dispatch():
        try:
            regenerate_answer_task.delay(answer_id, use_ai=use_ai)
        except Exception:
            logger.exception("Failed to enqueue answer regeneration answer_id=%s", answer_id)
            ApplicationAnswer.objects.filter(pk=answer_id).update(status=ApplicationAnswer.STATUS_FAILED)

    transaction.on_commit(_dispatch)


@shared_task(
    bind=True,
    max_retries=0,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=120,
    time_limit=150,
)
def execute_application_task(self, execution_id: str) -> str:
    from .execution import recover_execution_abort, run_application_execution

    try:
        ex = run_application_execution(execution_id)
        return ex.status if ex is not None else "missing"
    except SoftTimeLimitExceeded:
        return recover_execution_abort(
            execution_id,
            "Submission worker timed out; verify destination status before retrying.",
        )
    except Exception:
        logger.exception("Unexpected error during application execution execution_id=%s", execution_id)
        return recover_execution_abort(
            execution_id,
            "Unexpected execution worker interruption occurred.",
        )


def enqueue_application_execution(execution_id: str) -> None:
    def _dispatch():
        try:
            execute_application_task.delay(execution_id)
        except Exception:
            logger.exception("Failed to enqueue application execution execution_id=%s", execution_id)
            from .execution import recover_execution_abort

            recover_execution_abort(
                execution_id,
                "Background worker queue is unavailable. Verify Redis/Celery and re-authorize.",
            )

    transaction.on_commit(_dispatch)


@shared_task
def cleanup_expired_executions_task() -> int:
    from .batch import cleanup_expired_batches

    return cleanup_expired_batches()


def _fail_safe_batch_abort(batch_id: str, reason: str) -> str:
    from .batch import _finalize_batch_status_if_idle, recover_stale_batches
    from .execution import recover_execution_abort
    from .execution_auth import recover_stale_application_executions
    from .models import ApplicationBatch, ApplicationBatchItem, ApplicationExecution

    active_exec_ids = list(
        ApplicationBatchItem.objects.filter(
            batch_id=batch_id,
            execution_id__isnull=False,
            execution__status__in={ApplicationExecution.STATUS_QUEUED, ApplicationExecution.STATUS_EXECUTING},
        ).values_list("execution_id", flat=True)
    )
    for exec_id in active_exec_ids:
        recover_execution_abort(str(exec_id), reason)

    recover_stale_application_executions()
    recover_stale_batches()
    with transaction.atomic():
        batch = ApplicationBatch.objects.select_for_update(of=("self",)).filter(pk=batch_id).first()
        if batch is None:
            return "missing"
        if batch.status in ApplicationBatch.TERMINAL_STATUSES:
            return batch.status
        remaining = batch.items.filter(state=ApplicationBatchItem.STATE_REMAINING).exists()
        if remaining and not batch.cancel_requested:
            batch.status = ApplicationBatch.STATUS_STAGE_2_READY
            batch.error_message = reason[:255]
            batch.expires_at = None
            batch.save(update_fields=["status", "error_message", "expires_at", "updated_at"])
            return batch.status
        batch.error_message = reason[:255]
        batch.save(update_fields=["error_message", "updated_at"])
        finalized = _finalize_batch_status_if_idle(batch)
        if finalized.status in ApplicationBatch.ACTIVE_STATUSES:
            from .batch import _batch_has_protected_state
            from .execution_auth import default_execution_expiry

            finalized.status = ApplicationBatch.STATUS_FAILED
            finalized.completed_at = timezone.now()
            finalized.expires_at = None if _batch_has_protected_state(finalized) else default_execution_expiry()
            finalized.save(update_fields=["status", "completed_at", "expires_at", "updated_at"])
        return finalized.status


@shared_task(
    bind=True,
    max_retries=0,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=600,
    time_limit=660,
)
def run_batch_pipeline_task(self, batch_id: str) -> str:
    from .batch import run_batch_stage_1

    try:
        batch = run_batch_stage_1(batch_id, enqueue_analysis_fn=enqueue_job_analysis)
        return batch.status if batch is not None else "missing"
    except SoftTimeLimitExceeded:
        return _fail_safe_batch_abort(batch_id, "Batch Stage 1 timed out before completion.")
    except Exception:
        logger.exception("Unexpected error during batch orchestration batch_id=%s", batch_id)
        return _fail_safe_batch_abort(batch_id, "Batch orchestration interrupted unexpectedly.")


def enqueue_batch_pipeline(batch_id: str) -> None:
    def _dispatch():
        try:
            run_batch_pipeline_task.delay(batch_id)
        except Exception:
            logger.exception("Failed to enqueue batch orchestration batch_id=%s", batch_id)
            _fail_safe_batch_abort(
                batch_id,
                "Background processing queue is unavailable. Start Redis/Celery and retry.",
            )

    transaction.on_commit(_dispatch)


@shared_task(
    bind=True,
    max_retries=8,
    default_retry_delay=3,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=150,
    time_limit=180,
)
def execute_batch_item_task(
    self,
    batch_id: str,
    item_id: str,
    allow_auto_authorize: bool = False,
    expected_hash: str = "",
) -> str:
    from .batch import _finalize_batch_status_if_idle, _set_item_outcome, execute_batch_item
    from .execution import recover_execution_abort
    from .models import ApplicationBatch, ApplicationBatchItem

    batch = ApplicationBatch.objects.filter(pk=batch_id).first()
    item = ApplicationBatchItem.objects.filter(pk=item_id, batch_id=batch_id).first()
    if batch is None or item is None:
        return "missing"

    if item.retry_blocked or item.state == ApplicationBatchItem.STATE_UNCERTAIN:
        _finalize_batch_status_if_idle(batch)
        return item.state

    try:
        updated_item, outcome = execute_batch_item(
            batch,
            item,
            allow_auto_authorize=allow_auto_authorize,
            expected_hash=expected_hash,
            require_explicit_reauth_after_invalidation=True,
        )
    except SoftTimeLimitExceeded:
        fresh_item = ApplicationBatchItem.objects.filter(pk=item_id, batch_id=batch_id).first()
        if fresh_item and fresh_item.execution_id:
            recover_execution_abort(str(fresh_item.execution_id), "Batch item worker timed out.")
        _finalize_batch_status_if_idle(batch)
        return "aborted"
    except Exception:
        logger.exception("Unexpected error in execute_batch_item_task batch_id=%s item_id=%s", batch_id, item_id)
        fresh_item = ApplicationBatchItem.objects.filter(pk=item_id, batch_id=batch_id).first()
        if fresh_item and fresh_item.execution_id:
            recover_execution_abort(str(fresh_item.execution_id), "Unexpected worker crash in batch item.")
        _finalize_batch_status_if_idle(batch)
        return "failed"

    if outcome == "concurrency_limit_reached":
        if self.request.retries < self.max_retries:
            try:
                raise self.retry(countdown=3)
            except _RETRY_DISPATCH_ERRORS:
                logger.exception("Retry dispatch failed for batch_id=%s item_id=%s", batch_id, item_id)
        _set_item_outcome(
            updated_item,
            state=ApplicationBatchItem.STATE_SKIPPED,
            reason="concurrency_limit_reached",
            detail="Skipped after concurrency wait limit elapsed.",
        )

    _finalize_batch_status_if_idle(batch)
    return updated_item.state


def enqueue_batch_item_execution(
    batch_id: str,
    item_id: str,
    allow_auto_authorize: bool = False,
    expected_hash: str = "",
) -> None:
    def _dispatch():
        try:
            execute_batch_item_task.delay(
                batch_id,
                item_id,
                allow_auto_authorize=allow_auto_authorize,
                expected_hash=expected_hash,
            )
        except Exception:
            logger.exception("Failed to enqueue batch item execution item_id=%s", item_id)
            from .batch import _finalize_batch_status_if_idle, _set_item_outcome
            from .models import ApplicationBatch, ApplicationBatchItem

            item = ApplicationBatchItem.objects.filter(pk=item_id, batch_id=batch_id).first()
            batch = ApplicationBatch.objects.filter(pk=batch_id).first()
            if item is not None:
                _set_item_outcome(
                    item,
                    state=ApplicationBatchItem.STATE_FAILED,
                    reason="queue_unavailable",
                    detail="Background worker queue unavailable.",
                )
            if batch is not None:
                _finalize_batch_status_if_idle(batch)

    transaction.on_commit(_dispatch)


@shared_task
def dispatch_due_batch_runs_task() -> int:
    from .batch import BatchError, create_batch
    from .models import ApplicationBatch, BatchAutomationRule

    now = timezone.now()
    due_rules = BatchAutomationRule.objects.select_related("user").filter(
        schedule_enabled=True,
        next_batch_at__isnull=False,
        next_batch_at__lte=now,
    )
    dispatched = 0
    for rule in due_rules:
        try:
            batch = create_batch(
                rule.user,
                trigger_type=ApplicationBatch.TRIGGER_SCHEDULED,
                auto_authorize_stage_1=False,
            )
        except BatchError:
            # Do not fail or block peer users if one user already has unresolved items or invalid config.
            BatchAutomationRule.objects.filter(pk=rule.pk).update(
                next_batch_at=now + timedelta(minutes=rule.schedule_interval_minutes),
                updated_at=now,
            )
            continue
        enqueue_batch_pipeline(str(batch.id))
        dispatched += 1
    return dispatched
