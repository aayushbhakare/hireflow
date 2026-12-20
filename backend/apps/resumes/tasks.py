from datetime import timedelta
import logging

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.db import OperationalError, transaction
from django.utils import timezone

from apps.ai.types import AIServiceError, safe_ai_error_message

from .intelligence import ResumeIntelligenceError, run_resume_intelligence
from .models import Resume, ResumeExtraction, ResumeIntelligence, sha256_text
from .parser import PARSER_VERSION, ResumeExtractionError, extract_text, parse_resume_text
from .storage import ResumeStorageError, get_resume_storage

logger = logging.getLogger(__name__)
STALE_TASK_SECONDS = 120


@shared_task(
    bind=True,
    max_retries=2,
    default_retry_delay=5,
    acks_late=False,
    reject_on_worker_lost=False,
    soft_time_limit=30,
    time_limit=45,
)
def process_resume_task(self, resume_id: str) -> str:
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_TASK_SECONDS)
    with transaction.atomic():
        resume = Resume.objects.select_for_update().filter(pk=resume_id).first()
        if resume is None:
            return "missing"
        if resume.processing_status == Resume.STATUS_COMPLETED:
            return "skipped"
        if resume.processing_status == Resume.STATUS_PROCESSING and resume.updated_at >= stale_cutoff:
            return "skipped"
        resume.processing_status = Resume.STATUS_PROCESSING
        resume.processing_error = ""
        resume.save(update_fields=["processing_status", "processing_error", "updated_at"])

    try:
        file_bytes = get_resume_storage(resume.storage_backend).read(resume.storage_key)
    except ResumeStorageError as exc:
        logger.warning("Storage read failed for resume_id=%s", resume_id)
        if self.request.retries < self.max_retries:
            Resume.objects.filter(pk=resume_id).update(
                processing_status=Resume.STATUS_PENDING,
                updated_at=timezone.now(),
            )
            raise self.retry(exc=exc)
        _mark_failed(resume_id, "Unable to read stored resume file.")
        return "failed"

    try:
        raw_text = extract_text(file_bytes, resume.file_format)
        parsed = parse_resume_text(raw_text)
    except SoftTimeLimitExceeded:
        logger.warning("Resume processing timed out for resume_id=%s", resume_id)
        _mark_failed(resume_id, "Resume processing timed out.")
        return "failed"
    except ResumeExtractionError as exc:
        logger.info("Resume extraction failed for resume_id=%s: %s", resume_id, exc)
        _mark_failed(resume_id, str(exc)[:255])
        return "failed"
    except Exception:
        logger.exception("Unexpected error processing resume_id=%s", resume_id)
        _mark_failed(resume_id, "Unexpected error while processing resume.")
        return "failed"

    new_hash = sha256_text(raw_text)
    try:
        with transaction.atomic():
            ResumeExtraction.objects.update_or_create(
                resume=resume,
                defaults={
                    "raw_text": raw_text,
                    "extracted_data": parsed["data"],
                    "reviewed_data": parsed["data"],
                    "missing_sections": parsed["missing_sections"],
                    "uncertain_fields": parsed["uncertain_fields"],
                    "parser_version": PARSER_VERSION,
                    "is_user_reviewed": False,
                    "confirmed_at": None,
                    "confirmed_sections": [],
                },
            )
            Resume.objects.filter(pk=resume_id).update(
                processing_status=Resume.STATUS_COMPLETED,
                processing_error="",
                parsed_at=timezone.now(),
                updated_at=timezone.now(),
            )
            ResumeIntelligence.objects.filter(resume_id=resume_id).exclude(content_hash=new_hash).update(
                status=ResumeIntelligence.STATUS_STALE,
                analysis_data={},
                error_message="Resume content changed after analysis. Refresh analysis for current results.",
                updated_at=timezone.now(),
            )
    except Exception:
        logger.exception("Failed persisting resume extraction for resume_id=%s", resume_id)
        _mark_failed(resume_id, "Failed to save extracted resume data.")
        return "failed"

    return "completed"


def _mark_failed(resume_id: str, reason: str) -> None:
    now = timezone.now()
    Resume.objects.filter(pk=resume_id).update(
        processing_status=Resume.STATUS_FAILED,
        processing_error=reason[:255],
        updated_at=now,
    )
    ResumeIntelligence.objects.filter(resume_id=resume_id, status=ResumeIntelligence.STATUS_COMPLETED).update(
        status=ResumeIntelligence.STATUS_STALE,
        analysis_data={},
        error_message="Resume reprocessing failed; previous analysis was invalidated.",
        updated_at=now,
    )


def _mark_analysis_failed(intelligence_id: str, reason: str) -> None:
    ResumeIntelligence.objects.filter(pk=intelligence_id).update(
        status=ResumeIntelligence.STATUS_FAILED,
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
def analyze_resume_task(self, intelligence_id: str, force: bool = False) -> str:
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_TASK_SECONDS)
    with transaction.atomic():
        intelligence = (
            ResumeIntelligence.objects.select_for_update(of=("self",))
            .select_related("resume", "resume__user", "resume__extraction")
            .filter(pk=intelligence_id)
            .first()
        )
        if intelligence is None:
            return "missing"
        if intelligence.status == ResumeIntelligence.STATUS_PROCESSING and intelligence.updated_at >= stale_cutoff:
            return "skipped"
        if intelligence.status == ResumeIntelligence.STATUS_COMPLETED and not force and not intelligence.is_stale:
            return "skipped"
        intelligence.status = ResumeIntelligence.STATUS_PROCESSING
        intelligence.error_message = ""
        intelligence.save(update_fields=["status", "error_message", "updated_at"])

    try:
        response, content_hash = run_resume_intelligence(intelligence)
    except SoftTimeLimitExceeded:
        logger.warning("Resume intelligence timed out for intelligence_id=%s", intelligence_id)
        _mark_analysis_failed(intelligence_id, "Resume analysis timed out.")
        return "failed"
    except ResumeIntelligenceError as exc:
        logger.info("Resume intelligence skipped for intelligence_id=%s: %s", intelligence_id, exc)
        _mark_analysis_failed(intelligence_id, str(exc)[:255])
        return "failed"
    except AIServiceError as exc:
        logger.warning("Resume intelligence AI failure for intelligence_id=%s category=%s", intelligence_id, exc.category)
        _mark_analysis_failed(intelligence_id, safe_ai_error_message(exc))
        return "failed"
    except OperationalError as exc:
        logger.warning("Transient database error during resume analysis intelligence_id=%s", intelligence_id)
        if self.request.retries < self.max_retries:
            ResumeIntelligence.objects.filter(pk=intelligence_id).update(
                status=ResumeIntelligence.STATUS_PENDING,
                updated_at=timezone.now(),
            )
            raise self.retry(exc=exc)
        _mark_analysis_failed(intelligence_id, "Database error while analyzing resume.")
        return "failed"
    except Exception:
        logger.exception("Unexpected error during resume analysis intelligence_id=%s", intelligence_id)
        _mark_analysis_failed(intelligence_id, "Unexpected error while analyzing resume.")
        return "failed"

    try:
        ResumeIntelligence.objects.filter(pk=intelligence_id).update(
            status=ResumeIntelligence.STATUS_COMPLETED,
            error_message="",
            content_hash=content_hash,
            prompt_version=response.prompt_version,
            ai_provider=response.provider,
            ai_model=response.model_id,
            cache_hit=response.cache_hit,
            fallback_used=response.fallback_used,
            analysis_data=response.data,
            analyzed_at=timezone.now(),
            updated_at=timezone.now(),
        )
    except Exception:
        logger.exception("Failed saving resume intelligence result intelligence_id=%s", intelligence_id)
        _mark_analysis_failed(intelligence_id, "Failed to save resume analysis result.")
        return "failed"
    return "completed"


def _enqueue_on_commit(task_call, obj_id: str, fail_fn, label: str) -> None:
    def _dispatch():
        try:
            task_call()
        except Exception:
            logger.exception("Failed to enqueue background task for %s=%s", label, obj_id)
            fail_fn(obj_id, "Background processing queue is unavailable. Retry when worker/broker is ready.")

    transaction.on_commit(_dispatch)


def enqueue_resume_processing(resume_id: str) -> None:
    _enqueue_on_commit(lambda: process_resume_task.delay(resume_id), resume_id, _mark_failed, "resume_id")


def enqueue_resume_analysis(intelligence_id: str, *, force: bool = False) -> None:
    _enqueue_on_commit(
        lambda: analyze_resume_task.delay(intelligence_id, force=force),
        intelligence_id,
        _mark_analysis_failed,
        "intelligence_id",
    )
