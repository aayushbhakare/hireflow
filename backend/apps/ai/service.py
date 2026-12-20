import hashlib
import json
import logging
import time
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.db.models import Sum
from django.utils import timezone

from .models import AICacheEntry, AIUsageRecord
from .prompts import PromptTemplate, get_prompt, prepare_prompt
from .providers import BaseAIProvider, GeminiProvider, GroqProvider
from .types import (
    AIPermanentError,
    AIProviderUnavailableError,
    AIRateLimitError,
    AIRequest,
    AIResponse,
    AIServiceError,
    AITransientError,
    AIValidationError,
)
from .validation import validate_structured_output

logger = logging.getLogger(__name__)

AI_QUOTA_LOCK_ID = 724901

BILLABLE_STATUSES = (
    AIUsageRecord.STATUS_IN_FLIGHT,
    AIUsageRecord.STATUS_SUCCESS,
    AIUsageRecord.STATUS_FAILED,
    AIUsageRecord.STATUS_VALIDATION_FAILED,
)


class AIService:
    def __init__(
        self,
        *,
        primary: BaseAIProvider | None = None,
        fallback: BaseAIProvider | None = None,
        max_retries: int | None = None,
        rate_limit_per_minute: int | None = None,
        daily_request_limit: int | None = None,
        cache_ttl_seconds: int | None = None,
        retry_backoff_seconds: float = 0.5,
        sleep_fn=time.sleep,
    ):
        self.primary = primary or GeminiProvider()
        self.fallback = fallback or GroqProvider()
        self.max_retries = max(0, int(getattr(settings, "AI_MAX_RETRIES", 2) if max_retries is None else max_retries))
        self.rate_limit_per_minute = max(
            1,
            int(getattr(settings, "AI_RATE_LIMIT_PER_MINUTE", 20) if rate_limit_per_minute is None else rate_limit_per_minute),
        )
        self.daily_request_limit = max(
            1,
            int(getattr(settings, "AI_DAILY_REQUEST_LIMIT", 200) if daily_request_limit is None else daily_request_limit),
        )
        raw_user_min = getattr(settings, "AI_USER_RATE_LIMIT_PER_MINUTE", 10)
        raw_user_day = getattr(settings, "AI_USER_DAILY_REQUEST_LIMIT", 100)
        self.user_rate_limit_per_minute = max(1, min(self.rate_limit_per_minute, int(raw_user_min)))
        self.user_daily_request_limit = max(1, min(self.daily_request_limit, int(raw_user_day)))
        self.cache_ttl_seconds = max(
            0,
            int(getattr(settings, "AI_CACHE_TTL_SECONDS", 3600) if cache_ttl_seconds is None else cache_ttl_seconds),
        )
        self.retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))
        self.sleep_fn = sleep_fn

    def get_provider_status(self) -> dict[str, Any]:
        primary_status = self.primary.safe_status()
        fallback_status = self.fallback.safe_status()
        return {
            "primary": primary_status,
            "fallback": fallback_status,
            "any_configured": primary_status["configured"] or fallback_status["configured"],
            "policies": {
                "timeout_seconds": self.primary.timeout,
                "max_retries": self.max_retries,
                "rate_limit_per_minute": self.rate_limit_per_minute,
                "daily_request_limit": self.daily_request_limit,
                "cache_ttl_seconds": self.cache_ttl_seconds,
            },
        }

    def get_usage_summary(self, *, user=None) -> dict[str, Any]:
        now = timezone.now()
        qs = AIUsageRecord.objects.all()
        if user is not None:
            qs = qs.filter(user=user)

        totals = qs.aggregate(
            input_tokens=Sum("input_tokens"),
            output_tokens=Sum("output_tokens"),
            total_tokens=Sum("total_tokens"),
        )
        minute_used = AIUsageRecord.objects.filter(
            status__in=BILLABLE_STATUSES,
            created_at__gte=now - timedelta(minutes=1),
        ).count()
        daily_used = AIUsageRecord.objects.filter(
            status__in=BILLABLE_STATUSES,
            created_at__gte=now - timedelta(days=1),
        ).count()
        minute_remaining = max(0, self.rate_limit_per_minute - minute_used)
        daily_remaining = max(0, self.daily_request_limit - daily_used)
        if user is not None:
            user_min_used = AIUsageRecord.objects.filter(
                user=user,
                status__in=BILLABLE_STATUSES,
                created_at__gte=now - timedelta(minutes=1),
            ).count()
            user_day_used = AIUsageRecord.objects.filter(
                user=user,
                status__in=BILLABLE_STATUSES,
                created_at__gte=now - timedelta(days=1),
            ).count()
            minute_remaining = min(minute_remaining, max(0, self.user_rate_limit_per_minute - user_min_used))
            daily_remaining = min(daily_remaining, max(0, self.user_daily_request_limit - user_day_used))

        return {
            "total_requests": qs.count(),
            "successful_requests": qs.filter(status=AIUsageRecord.STATUS_SUCCESS).count(),
            "cache_hits": qs.filter(status=AIUsageRecord.STATUS_CACHED).count(),
            "fallback_count": qs.filter(fallback_used=True).count(),
            "failed_requests": qs.filter(
                status__in=(
                    AIUsageRecord.STATUS_FAILED,
                    AIUsageRecord.STATUS_RATE_LIMITED,
                    AIUsageRecord.STATUS_VALIDATION_FAILED,
                )
            ).count(),
            "input_tokens": int(totals["input_tokens"] or 0),
            "output_tokens": int(totals["output_tokens"] or 0),
            "total_tokens": int(totals["total_tokens"] or 0),
            "minute_quota_remaining": minute_remaining,
            "daily_quota_remaining": daily_remaining,
        }

    @staticmethod
    def purge_expired_cache() -> int:
        deleted, _ = AICacheEntry.objects.filter(expires_at__lte=timezone.now()).delete()
        return deleted

    def _compute_request_hash(
        self,
        template: PromptTemplate,
        system_text: str,
        user_text: str,
        *,
        user,
        fallback_permitted: bool,
    ) -> str:
        payload = json.dumps(
            {
                "user_id": user.id if user is not None else None,
                "name": template.name,
                "version": template.version,
                "system_sha": hashlib.sha256(system_text.encode("utf-8")).hexdigest(),
                "user_sha": hashlib.sha256(user_text.encode("utf-8")).hexdigest(),
                "schema": template.response_schema,
                "temperature": template.temperature,
                "max_output_tokens": template.max_output_tokens,
                "primary_model": self.primary.model_id if self.primary.is_configured() else "",
                "fallback_model": self.fallback.model_id if fallback_permitted and self.fallback.is_configured() else "",
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _try_get_cached(self, *, request_hash: str, template: PromptTemplate) -> tuple[str, str, dict[str, Any]] | None:
        try:
            with transaction.atomic():
                cached = AICacheEntry.objects.filter(
                    cache_key=request_hash,
                    expires_at__gt=timezone.now(),
                ).first()
                if cached is None:
                    return None
                validated = validate_structured_output(cached.response_data, template.response_schema)
                return cached.provider, cached.model_id, validated
        except AIValidationError:
            logger.warning("Discarding invalid cached AI entry key=%s", request_hash[:12])
            try:
                with transaction.atomic():
                    AICacheEntry.objects.filter(cache_key=request_hash).delete()
            except DatabaseError:
                pass
            return None
        except DatabaseError:
            logger.warning("AI cache lookup failed; bypassing cache for key=%s", request_hash[:12])
            return None

    def _try_store_cache(
        self,
        *,
        request_hash: str,
        provider: str,
        model_id: str,
        template: PromptTemplate,
        validated_data: dict[str, Any],
    ) -> None:
        try:
            with transaction.atomic():
                self.purge_expired_cache()
                AICacheEntry.objects.update_or_create(
                    cache_key=request_hash,
                    defaults={
                        "provider": provider,
                        "model_id": model_id,
                        "prompt_version": template.version,
                        "response_data": validated_data,
                        "expires_at": timezone.now() + timedelta(seconds=self.cache_ttl_seconds),
                    },
                )
        except DatabaseError:
            logger.warning("AI cache store failed for key=%s", request_hash[:12])

    def _reserve_quota_slot(self, *, user, template: PromptTemplate, request_hash: str) -> AIUsageRecord:
        exceeded: tuple[str, str] | None = None
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_xact_lock(%s)", [AI_QUOTA_LOCK_ID])

            now = timezone.now()
            minute_count = AIUsageRecord.objects.filter(
                status__in=BILLABLE_STATUSES,
                created_at__gte=now - timedelta(minutes=1),
            ).count()
            daily_count = AIUsageRecord.objects.filter(
                status__in=BILLABLE_STATUSES,
                created_at__gte=now - timedelta(days=1),
            ).count()
            if minute_count >= self.rate_limit_per_minute:
                exceeded = ("rate_limit_per_minute", "AI per-minute rate limit exceeded. Try again shortly.")
            elif daily_count >= self.daily_request_limit:
                exceeded = ("daily_request_limit", "AI daily request budget limit reached.")
            elif user is not None:
                user_minute = AIUsageRecord.objects.filter(
                    user=user,
                    status__in=BILLABLE_STATUSES,
                    created_at__gte=now - timedelta(minutes=1),
                ).count()
                user_daily = AIUsageRecord.objects.filter(
                    user=user,
                    status__in=BILLABLE_STATUSES,
                    created_at__gte=now - timedelta(days=1),
                ).count()
                if user_minute >= self.user_rate_limit_per_minute:
                    exceeded = ("rate_limit_per_minute", "Per-user AI per-minute limit exceeded. Try again shortly.")
                elif user_daily >= self.user_daily_request_limit:
                    exceeded = ("daily_request_limit", "Per-user AI daily quota limit reached.")

            if exceeded is None:
                return AIUsageRecord.objects.create(
                    user=user,
                    task_type=template.name,
                    prompt_version=template.version,
                    request_hash=request_hash,
                    status=AIUsageRecord.STATUS_IN_FLIGHT,
                )

        category, message = exceeded
        self._record_usage(
            user=user,
            provider="",
            model_id="",
            template=template,
            request_hash=request_hash,
            status=AIUsageRecord.STATUS_RATE_LIMITED,
            error_category=category,
        )
        raise AIRateLimitError(message, category=category)

    def _record_usage(
        self,
        *,
        user,
        provider: str,
        model_id: str,
        template: PromptTemplate,
        request_hash: str,
        status: str,
        slot: AIUsageRecord | None = None,
        cache_hit: bool = False,
        fallback_used: bool = False,
        attempts: int = 1,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
        latency_ms: int = 0,
        error_category: str = "",
    ) -> None:
        fields = {
            "provider": provider,
            "model_id": model_id,
            "status": status,
            "cache_hit": cache_hit,
            "fallback_used": fallback_used,
            "attempts": attempts,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": total_tokens,
            "latency_ms": latency_ms,
            "error_category": error_category[:48],
        }
        # Log metadata only; never log prompts, personal fields, responses, or API keys.
        if slot is not None:
            for k, v in fields.items():
                setattr(slot, k, v)
            slot.save(update_fields=list(fields.keys()))
        else:
            AIUsageRecord.objects.create(
                user=user,
                task_type=template.name,
                prompt_version=template.version,
                request_hash=request_hash,
                **fields,
            )

        if status in {AIUsageRecord.STATUS_SUCCESS, AIUsageRecord.STATUS_CACHED}:
            logger.info(
                "AI request completed task=%s version=%s provider=%s model=%s status=%s cache_hit=%s fallback=%s tokens=%s latency_ms=%s",
                template.name,
                template.version,
                provider,
                model_id,
                status,
                cache_hit,
                fallback_used,
                total_tokens,
                latency_ms,
            )
        else:
            logger.warning(
                "AI request failed task=%s version=%s provider=%s status=%s category=%s attempts=%s",
                template.name,
                template.version,
                provider or "none",
                status,
                error_category,
                attempts,
            )

    def _invoke_with_retries(self, provider: BaseAIProvider, ai_request: AIRequest) -> tuple[Any, int]:
        attempts = 0
        while True:
            attempts += 1
            try:
                return provider.generate(ai_request), attempts
            except AITransientError:
                if attempts > self.max_retries:
                    raise
                if self.retry_backoff_seconds > 0:
                    self.sleep_fn(self.retry_backoff_seconds * (2 ** (attempts - 1)))

    def execute(
        self,
        *,
        prompt_name: str | None = None,
        prompt_version: str | None = None,
        template: PromptTemplate | None = None,
        inputs: dict[str, Any] | None = None,
        user=None,
        use_cache: bool | None = None,
        allow_fallback: bool | None = None,
    ) -> AIResponse:
        if template is None:
            if not prompt_name:
                raise AIPermanentError("Either 'prompt_name' or 'template' is required.", category="invalid_input")
            template = get_prompt(prompt_name, version=prompt_version)

        system_text, user_text = prepare_prompt(template, inputs or {})
        fallback_permitted = template.allow_fallback if allow_fallback is None else bool(allow_fallback)
        request_hash = self._compute_request_hash(
            template,
            system_text,
            user_text,
            user=user,
            fallback_permitted=fallback_permitted,
        )

        cache_enabled = template.cacheable if use_cache is None else bool(use_cache and template.cacheable)
        if cache_enabled and self.cache_ttl_seconds > 0:
            cached = self._try_get_cached(request_hash=request_hash, template=template)
            if cached is not None:
                c_provider, c_model, c_data = cached
                self._record_usage(
                    user=user,
                    provider=c_provider,
                    model_id=c_model,
                    template=template,
                    request_hash=request_hash,
                    status=AIUsageRecord.STATUS_CACHED,
                    cache_hit=True,
                )
                return AIResponse(
                    task_type=template.name,
                    prompt_version=template.version,
                    provider=c_provider,
                    model_id=c_model,
                    data=c_data,
                    cache_hit=True,
                    attempts=0,
                )

        slot = self._reserve_quota_slot(user=user, template=template, request_hash=request_hash)
        finalized = False

        ai_request = AIRequest(
            task_type=template.name,
            prompt_version=template.version,
            system_instruction=system_text,
            user_prompt=user_text,
            expect_json=True,
            temperature=template.temperature,
            max_output_tokens=template.max_output_tokens,
        )

        started_at = time.monotonic()
        total_attempts = 0
        fallback_used = False
        provider_result = None
        last_error: AIServiceError | None = None

        try:
            if self.primary.is_configured():
                try:
                    provider_result, attempts = self._invoke_with_retries(self.primary, ai_request)
                    total_attempts += attempts
                except AIValidationError as exc:
                    total_attempts += 1
                    latency_ms = int((time.monotonic() - started_at) * 1000)
                    self._record_usage(
                        user=user,
                        provider=self.primary.name,
                        model_id=self.primary.model_id,
                        template=template,
                        request_hash=request_hash,
                        status=AIUsageRecord.STATUS_VALIDATION_FAILED,
                        slot=slot,
                        attempts=total_attempts,
                        latency_ms=latency_ms,
                        error_category=exc.category,
                    )
                    finalized = True
                    raise
                except AIPermanentError as exc:
                    total_attempts += 1
                    latency_ms = int((time.monotonic() - started_at) * 1000)
                    self._record_usage(
                        user=user,
                        provider=self.primary.name,
                        model_id=self.primary.model_id,
                        template=template,
                        request_hash=request_hash,
                        status=AIUsageRecord.STATUS_FAILED,
                        slot=slot,
                        attempts=total_attempts,
                        latency_ms=latency_ms,
                        error_category=exc.category,
                    )
                    finalized = True
                    raise
                except (AITransientError, AIProviderUnavailableError) as exc:
                    total_attempts += self.max_retries + 1 if isinstance(exc, AITransientError) else 1
                    last_error = exc
            else:
                last_error = AIProviderUnavailableError(
                    "Gemini provider is not configured.",
                    category="provider_unconfigured",
                    provider=self.primary.name,
                )

            if provider_result is None and last_error is not None:
                if not fallback_permitted or not self.fallback.is_configured():
                    latency_ms = int((time.monotonic() - started_at) * 1000)
                    self._record_usage(
                        user=user,
                        provider=last_error.provider or self.primary.name,
                        model_id=self.primary.model_id if self.primary.is_configured() else "",
                        template=template,
                        request_hash=request_hash,
                        status=AIUsageRecord.STATUS_FAILED,
                        slot=slot,
                        attempts=total_attempts,
                        latency_ms=latency_ms,
                        error_category=last_error.category,
                    )
                    finalized = True
                    raise last_error

                fallback_used = True
                try:
                    provider_result, fb_attempts = self._invoke_with_retries(self.fallback, ai_request)
                    total_attempts += fb_attempts
                except AIValidationError as exc:
                    total_attempts += 1
                    latency_ms = int((time.monotonic() - started_at) * 1000)
                    self._record_usage(
                        user=user,
                        provider=self.fallback.name,
                        model_id=self.fallback.model_id,
                        template=template,
                        request_hash=request_hash,
                        status=AIUsageRecord.STATUS_VALIDATION_FAILED,
                        slot=slot,
                        fallback_used=True,
                        attempts=total_attempts,
                        latency_ms=latency_ms,
                        error_category=exc.category,
                    )
                    finalized = True
                    raise
                except AIServiceError as exc:
                    total_attempts += 1 if isinstance(exc, AIPermanentError) else (self.max_retries + 1)
                    latency_ms = int((time.monotonic() - started_at) * 1000)
                    self._record_usage(
                        user=user,
                        provider=self.fallback.name,
                        model_id=self.fallback.model_id,
                        template=template,
                        request_hash=request_hash,
                        status=AIUsageRecord.STATUS_FAILED,
                        slot=slot,
                        fallback_used=True,
                        attempts=total_attempts,
                        latency_ms=latency_ms,
                        error_category=exc.category,
                    )
                    finalized = True
                    raise

            latency_ms = int((time.monotonic() - started_at) * 1000)
            try:
                validated_data = validate_structured_output(provider_result.raw_text, template.response_schema)
            except AIValidationError as exc:
                self._record_usage(
                    user=user,
                    provider=provider_result.provider,
                    model_id=provider_result.model_id,
                    template=template,
                    request_hash=request_hash,
                    status=AIUsageRecord.STATUS_VALIDATION_FAILED,
                    slot=slot,
                    fallback_used=fallback_used,
                    attempts=total_attempts,
                    input_tokens=provider_result.input_tokens,
                    output_tokens=provider_result.output_tokens,
                    total_tokens=provider_result.total_tokens,
                    latency_ms=latency_ms,
                    error_category=exc.category,
                )
                finalized = True
                raise

            if cache_enabled and self.cache_ttl_seconds > 0:
                self._try_store_cache(
                    request_hash=request_hash,
                    provider=provider_result.provider,
                    model_id=provider_result.model_id,
                    template=template,
                    validated_data=validated_data,
                )

            self._record_usage(
                user=user,
                provider=provider_result.provider,
                model_id=provider_result.model_id,
                template=template,
                request_hash=request_hash,
                status=AIUsageRecord.STATUS_SUCCESS,
                slot=slot,
                fallback_used=fallback_used,
                attempts=total_attempts,
                input_tokens=provider_result.input_tokens,
                output_tokens=provider_result.output_tokens,
                total_tokens=provider_result.total_tokens,
                latency_ms=latency_ms,
            )
            finalized = True

            return AIResponse(
                task_type=template.name,
                prompt_version=template.version,
                provider=provider_result.provider,
                model_id=provider_result.model_id,
                data=validated_data,
                cache_hit=False,
                fallback_used=fallback_used,
                attempts=total_attempts,
                input_tokens=provider_result.input_tokens,
                output_tokens=provider_result.output_tokens,
                total_tokens=provider_result.total_tokens,
                latency_ms=latency_ms,
            )
        finally:
            if not finalized:
                latency_ms = int((time.monotonic() - started_at) * 1000)
                self._record_usage(
                    user=user,
                    provider="",
                    model_id="",
                    template=template,
                    request_hash=request_hash,
                    status=AIUsageRecord.STATUS_FAILED,
                    slot=slot,
                    fallback_used=fallback_used,
                    attempts=max(1, total_attempts),
                    latency_ms=latency_ms,
                    error_category="unexpected_error",
                )
