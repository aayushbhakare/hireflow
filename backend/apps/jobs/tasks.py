from datetime import timedelta
import logging

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.db import OperationalError, transaction
from django.db.models import Q
from django.utils import timezone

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
from .models import DiscoveryRun, DiscoverySchedule, DiscoverySourceResult, JobDescriptionAnalysis, JobEvaluation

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
    acks_late=True,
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
            raise self.retry(exc=exc)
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
    acks_late=True,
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
            raise self.retry(exc=exc)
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
    acks_late=True,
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
            raise self.retry(exc=exc)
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
