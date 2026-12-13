import logging
import secrets
import smtplib
import uuid
from collections.abc import Callable
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import EmailOTP

logger = logging.getLogger(__name__)
User = get_user_model()


class OTPRateLimitError(Exception):
    pass


class OTPValidationError(Exception):
    pass


class OTPEmailDeliveryError(Exception):
    pass


def _email_content(purpose: str, code: str, expiry_minutes: int) -> tuple[str, str]:
    if purpose == EmailOTP.PURPOSE_EMAIL_VERIFICATION:
        subject = "HireFlow email verification code"
        body = (
            f"Your HireFlow verification code is {code}.\n\n"
            f"This code expires in {expiry_minutes} minutes."
        )
        return subject, body

    subject = "HireFlow password reset code"
    body = (
        f"Your HireFlow password reset code is {code}.\n\n"
        f"This code expires in {expiry_minutes} minutes. If you did not request this, ignore this email."
    )
    return subject, body


def issue_otp(user, purpose: str) -> None:
    expiry_minutes = getattr(settings, "OTP_EXPIRY_MINUTES", 10)
    cooldown_seconds = getattr(settings, "OTP_RESEND_COOLDOWN_SECONDS", 60)
    hourly_limit = getattr(settings, "OTP_HOURLY_LIMIT", 5)
    max_attempts = getattr(settings, "OTP_MAX_ATTEMPTS", 5)

    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)
        now = timezone.now()

        latest = (
            EmailOTP.objects.filter(user=user, purpose=purpose)
            .order_by("-created_at")
            .first()
        )
        if latest and (now - latest.created_at) < timedelta(seconds=cooldown_seconds):
            raise OTPRateLimitError("Please wait before requesting another code.")

        recent_count = EmailOTP.objects.filter(
            user=user,
            purpose=purpose,
            created_at__gte=now - timedelta(hours=1),
        ).count()
        if recent_count >= hourly_limit:
            raise OTPRateLimitError("Hourly verification code limit reached. Try again later.")

        EmailOTP.objects.filter(
            user=user,
            purpose=purpose,
            consumed_at__isnull=True,
        ).update(consumed_at=now)

        code = f"{secrets.randbelow(1_000_000):06d}"
        otp_id = uuid.uuid4()
        EmailOTP.objects.create(
            id=otp_id,
            user=user,
            purpose=purpose,
            code_hash=EmailOTP.compute_hash(otp_id, purpose, code),
            max_attempts=max_attempts,
            expires_at=now + timedelta(minutes=expiry_minutes),
        )

        subject, message = _email_content(purpose, code, expiry_minutes)
        try:
            send_mail(
                subject=subject,
                message=message,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[user.email],
                fail_silently=False,
            )
        except (smtplib.SMTPException, OSError) as exc:
            logger.exception("Failed to send %s email for user_id=%s", purpose, user.pk)
            raise OTPEmailDeliveryError("Unable to send email right now.") from exc


def verify_otp(
    user,
    purpose: str,
    code: str,
    on_verified: Callable[[], None] | None = None,
) -> None:
    normalized_code = code.strip()
    error_message: str | None = None

    with transaction.atomic():
        otp = (
            EmailOTP.objects.select_for_update()
            .filter(user=user, purpose=purpose, consumed_at__isnull=True)
            .order_by("-created_at")
            .first()
        )
        now = timezone.now()
        if otp is None:
            error_message = "Invalid or expired verification code."
        elif otp.expires_at <= now:
            otp.consumed_at = now
            otp.save(update_fields=["consumed_at"])
            error_message = "Verification code has expired."
        elif otp.attempts >= otp.max_attempts:
            otp.consumed_at = now
            otp.save(update_fields=["consumed_at"])
            error_message = "Maximum verification attempts exceeded. Please request a new code."
        elif not otp.matches(normalized_code):
            otp.attempts += 1
            update_fields = ["attempts"]
            if otp.attempts >= otp.max_attempts:
                otp.consumed_at = now
                update_fields.append("consumed_at")
                error_message = "Maximum verification attempts exceeded. Please request a new code."
            else:
                error_message = "Invalid verification code."
            otp.save(update_fields=update_fields)
        else:
            otp.consumed_at = now
            otp.save(update_fields=["consumed_at"])
            if on_verified is not None:
                on_verified()

    # Raise outside atomic() so failed attempt counters persist in the database.
    if error_message is not None:
        raise OTPValidationError(error_message)
