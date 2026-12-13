import logging

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.db import transaction
from django.utils import timezone

from .models import Resume, ResumeExtraction
from .parser import PARSER_VERSION, ResumeExtractionError, extract_text, parse_resume_text
from .storage import ResumeStorageError, get_resume_storage

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    max_retries=2,
    default_retry_delay=5,
    acks_late=True,
    soft_time_limit=30,
    time_limit=45,
)
def process_resume_task(self, resume_id: str) -> str:
    with transaction.atomic():
        resume = Resume.objects.select_for_update().filter(pk=resume_id).first()
        if resume is None:
            return "missing"
        if resume.processing_status in {Resume.STATUS_PROCESSING, Resume.STATUS_COMPLETED}:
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

    return "completed"


def _mark_failed(resume_id: str, reason: str) -> None:
    Resume.objects.filter(pk=resume_id).update(
        processing_status=Resume.STATUS_FAILED,
        processing_error=reason[:255],
        updated_at=timezone.now(),
    )


def enqueue_resume_processing(resume_id: str) -> None:
    def _dispatch():
        try:
            process_resume_task.delay(resume_id)
        except Exception:
            logger.exception("Failed to enqueue background processing for resume_id=%s", resume_id)
            _mark_failed(resume_id, "Background processing queue is unavailable. Retry when worker/broker is ready.")

    transaction.on_commit(_dispatch)
