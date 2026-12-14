import hashlib
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class Resume(models.Model):
    FORMAT_PDF = "pdf"
    FORMAT_DOCX = "docx"
    FORMAT_CHOICES = [
        (FORMAT_PDF, "PDF"),
        (FORMAT_DOCX, "DOCX"),
    ]

    STORAGE_LOCAL = "local"
    STORAGE_SUPABASE = "supabase"
    STORAGE_CHOICES = [
        (STORAGE_LOCAL, "Local"),
        (STORAGE_SUPABASE, "Supabase"),
    ]

    STATUS_UPLOADED = "uploaded"
    STATUS_PENDING = "pending_processing"
    STATUS_PROCESSING = "processing"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_UPLOADED, "Uploaded"),
        (STATUS_PENDING, "Pending Processing"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="resumes")
    title = models.CharField(max_length=160)
    original_filename = models.CharField(max_length=255)
    file_format = models.CharField(max_length=10, choices=FORMAT_CHOICES)
    file_size = models.PositiveBigIntegerField()
    storage_backend = models.CharField(max_length=20, choices=STORAGE_CHOICES)
    storage_key = models.CharField(max_length=500, unique=True)
    processing_status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_UPLOADED)
    processing_error = models.CharField(max_length=255, blank=True)
    is_preferred = models.BooleanField(default=False)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    parsed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_preferred", "-uploaded_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(is_preferred=True),
                name="uniq_preferred_resume_per_user",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.file_format})"


class ResumeExtraction(models.Model):
    resume = models.OneToOneField(Resume, on_delete=models.CASCADE, related_name="extraction")
    raw_text = models.TextField(blank=True)
    extracted_data = models.JSONField(default=dict)
    reviewed_data = models.JSONField(default=dict)
    missing_sections = models.JSONField(default=list)
    uncertain_fields = models.JSONField(default=list)
    parser_version = models.CharField(max_length=32, default="deterministic-v1")
    is_user_reviewed = models.BooleanField(default=False)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmed_sections = models.JSONField(default=list)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Extraction for {self.resume_id}"


def sha256_text(value: str) -> str:
    return hashlib.sha256((value or "").strip().encode("utf-8")).hexdigest()


class ResumeIntelligence(models.Model):
    STATUS_PENDING = "pending"
    STATUS_PROCESSING = "processing"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_STALE = "stale"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
        (STATUS_STALE, "Stale"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    resume = models.OneToOneField(Resume, on_delete=models.CASCADE, related_name="intelligence")
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_PENDING)
    error_message = models.CharField(max_length=255, blank=True)
    content_hash = models.CharField(max_length=64, blank=True)
    prompt_version = models.CharField(max_length=32, blank=True)
    ai_provider = models.CharField(max_length=32, blank=True)
    ai_model = models.CharField(max_length=80, blank=True)
    cache_hit = models.BooleanField(default=False)
    fallback_used = models.BooleanField(default=False)
    analysis_data = models.JSONField(default=dict)
    analyzed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_stale(self) -> bool:
        if self.status == self.STATUS_STALE:
            return True
        if self.status != self.STATUS_COMPLETED or not self.content_hash:
            return False
        if self.resume.processing_status != Resume.STATUS_COMPLETED:
            return True
        extraction = getattr(self.resume, "extraction", None)
        if extraction is None or not (extraction.raw_text or "").strip():
            return True
        return sha256_text(extraction.raw_text) != self.content_hash

    def __str__(self) -> str:
        return f"Intelligence for {self.resume_id} ({self.status})"
