from django.conf import settings
from django.db import models


class AIUsageRecord(models.Model):
    STATUS_IN_FLIGHT = "in_flight"
    STATUS_SUCCESS = "success"
    STATUS_CACHED = "cached"
    STATUS_FAILED = "failed"
    STATUS_RATE_LIMITED = "rate_limited"
    STATUS_VALIDATION_FAILED = "validation_failed"
    STATUS_CHOICES = [
        (STATUS_IN_FLIGHT, "In Flight"),
        (STATUS_SUCCESS, "Success"),
        (STATUS_CACHED, "Cached"),
        (STATUS_FAILED, "Failed"),
        (STATUS_RATE_LIMITED, "Rate Limited"),
        (STATUS_VALIDATION_FAILED, "Validation Failed"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_usage_records",
    )
    provider = models.CharField(max_length=24, blank=True)
    model_id = models.CharField(max_length=100, blank=True)
    task_type = models.CharField(max_length=64)
    prompt_version = models.CharField(max_length=32, blank=True)
    request_hash = models.CharField(max_length=64, db_index=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES)
    cache_hit = models.BooleanField(default=False)
    fallback_used = models.BooleanField(default=False)
    attempts = models.PositiveSmallIntegerField(default=1)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    total_tokens = models.PositiveIntegerField(default=0)
    latency_ms = models.PositiveIntegerField(default=0)
    error_category = models.CharField(max_length=48, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.task_type} ({self.status}) via {self.provider or 'none'}"


class AICacheEntry(models.Model):
    cache_key = models.CharField(max_length=64, unique=True)
    provider = models.CharField(max_length=24)
    model_id = models.CharField(max_length=100)
    prompt_version = models.CharField(max_length=32, blank=True)
    response_data = models.JSONField()
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.cache_key[:12]} ({self.provider})"
