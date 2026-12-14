import uuid

from django.conf import settings
from django.db import models


class JobDescriptionAnalysis(models.Model):
    SOURCE_PASTED = "pasted"
    SOURCE_CONNECTOR = "connector"
    SOURCE_CHOICES = [
        (SOURCE_PASTED, "Pasted Text"),
        (SOURCE_CONNECTOR, "Discovery Connector"),
    ]

    STATUS_PENDING = "pending"
    STATUS_PROCESSING = "processing"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="job_analyses")
    source_type = models.CharField(max_length=20, choices=SOURCE_CHOICES, default=SOURCE_PASTED)
    title_hint = models.CharField(max_length=160, blank=True)
    company_hint = models.CharField(max_length=160, blank=True)
    raw_description = models.TextField()
    description_hash = models.CharField(max_length=64, db_index=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_PENDING)
    error_message = models.CharField(max_length=255, blank=True)
    prompt_version = models.CharField(max_length=32, blank=True)
    ai_provider = models.CharField(max_length=32, blank=True)
    ai_model = models.CharField(max_length=80, blank=True)
    cache_hit = models.BooleanField(default=False)
    fallback_used = models.BooleanField(default=False)
    structured_data = models.JSONField(default=dict)
    analyzed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "description_hash"],
                name="uniq_job_analysis_user_hash",
            ),
        ]

    def __str__(self) -> str:
        label = self.title_hint or "Job Description"
        return f"{label} ({self.status})"
