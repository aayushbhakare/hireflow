import uuid

from django.conf import settings
from django.db import models

from .catalog import PORTAL_CHOICES


class PortalConnection(models.Model):
    STATUS_NOT_CONNECTED = "not_connected"
    STATUS_PENDING_LOGIN = "pending_login"
    STATUS_CONNECTED = "connected"
    STATUS_EXPIRED = "expired"
    STATUS_DISCONNECTED = "disconnected"
    STATUS_ERROR = "error"
    STATUS_CHOICES = [
        (STATUS_NOT_CONNECTED, "Not Connected"),
        (STATUS_PENDING_LOGIN, "Pending Verification"),
        (STATUS_CONNECTED, "Connected"),
        (STATUS_EXPIRED, "Session Expired"),
        (STATUS_DISCONNECTED, "Disconnected"),
        (STATUS_ERROR, "Error"),
    ]

    RESUME_USE_PORTAL_DEFAULT = "use_portal_default"
    RESUME_PROMPT_BEFORE_REPLACE = "prompt_before_replace"
    RESUME_PREFER_HIREFLOW = "prefer_hireflow_resume"
    RESUME_HANDLING_CHOICES = [
        (RESUME_USE_PORTAL_DEFAULT, "Use portal profile default resume"),
        (RESUME_PROMPT_BEFORE_REPLACE, "Prompt before replacing portal resume"),
        (RESUME_PREFER_HIREFLOW, "Attach selected HireFlow resume when supported"),
    ]

    HEALTH_MAP = {
        STATUS_CONNECTED: "healthy",
        STATUS_PENDING_LOGIN: "pending",
        STATUS_EXPIRED: "needs_reconnection",
        STATUS_ERROR: "error",
        STATUS_DISCONNECTED: "disconnected",
        STATUS_NOT_CONNECTED: "disconnected",
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="portal_connections",
    )
    portal = models.CharField(max_length=32, choices=PORTAL_CHOICES)
    custom_label = models.CharField(max_length=120, blank=True)
    portal_url = models.URLField(blank=True)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default=STATUS_NOT_CONNECTED)
    status_message = models.CharField(max_length=255, blank=True)
    # Holds only Fernet-encrypted Playwright session JSON; never expose via API or logs.
    encrypted_session_data = models.TextField(blank=True)
    session_expires_at = models.DateTimeField(null=True, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    preferred_resume = models.ForeignKey(
        "resumes.Resume",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="portal_connections",
    )
    resume_handling_mode = models.CharField(
        max_length=32,
        choices=RESUME_HANDLING_CHOICES,
        default=RESUME_USE_PORTAL_DEFAULT,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["portal", "id"]
        constraints = [
            models.UniqueConstraint(fields=["user", "portal"], name="uniq_portal_per_user"),
        ]

    @property
    def health(self) -> str:
        return self.HEALTH_MAP.get(self.status, "disconnected")

    def __str__(self) -> str:
        return f"{self.portal} ({self.status}) - {self.user.email}"
