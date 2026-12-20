import json
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod

from django.conf import settings

from .types import (
    AIPermanentError,
    AIProviderResult,
    AIProviderUnavailableError,
    AITransientError,
    AIValidationError,
    AIRequest,
)


def _safe_int(value, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _post_json(provider_name: str, url: str, payload: dict, headers: dict[str, str], timeout: int) -> dict:
    parsed_url = urllib.parse.urlparse(url)
    if parsed_url.scheme != "https" or not parsed_url.netloc:
        raise AIPermanentError(f"{provider_name} endpoint must use HTTPS.", category="invalid_endpoint", provider=provider_name)

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            try:
                raw_body = response.read().decode("utf-8")
            except UnicodeDecodeError as exc:
                raise AIValidationError(
                    f"{provider_name} returned non-UTF-8 response body.",
                    category="invalid_provider_payload",
                    provider=provider_name,
                ) from exc
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403}:
            raise AIPermanentError(
                f"{provider_name} authentication failed.",
                category="invalid_api_key",
                provider=provider_name,
            ) from exc
        if exc.code in {400, 404, 422}:
            raise AIPermanentError(
                f"{provider_name} rejected the request ({exc.code}).",
                category="invalid_request",
                provider=provider_name,
            ) from exc
        if exc.code == 429:
            raise AITransientError(
                f"{provider_name} rate limit reached.",
                category="rate_limit",
                provider=provider_name,
            ) from exc
        if exc.code == 408 or 500 <= exc.code < 600:
            raise AITransientError(
                f"{provider_name} temporarily unavailable ({exc.code}).",
                category="upstream_unavailable",
                provider=provider_name,
            ) from exc
        raise AIPermanentError(
            f"{provider_name} returned HTTP {exc.code}.",
            category="http_error",
            provider=provider_name,
        ) from exc
    except TimeoutError as exc:
        raise AITransientError(
            f"{provider_name} request timed out.",
            category="timeout",
            provider=provider_name,
        ) from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise AITransientError(
                f"{provider_name} request timed out.",
                category="timeout",
                provider=provider_name,
            ) from exc
        raise AITransientError(
            f"{provider_name} network connection failed.",
            category="network_error",
            provider=provider_name,
        ) from exc

    try:
        data = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise AIValidationError(
            f"{provider_name} returned invalid JSON payload.",
            category="invalid_provider_payload",
            provider=provider_name,
        ) from exc

    if not isinstance(data, dict):
        raise AIValidationError(
            f"{provider_name} returned unexpected payload format.",
            category="invalid_provider_payload",
            provider=provider_name,
        )
    return data


class BaseAIProvider(ABC):
    name: str = ""

    def __init__(self, *, api_key: str | None = None, model_id: str | None = None, timeout: int | None = None):
        self.api_key = self._resolve_api_key() if api_key is None else api_key.strip()
        self.model_id = (self._resolve_model_id() if model_id is None else model_id).strip()
        self.timeout = max(1, int(getattr(settings, "AI_REQUEST_TIMEOUT_SECONDS", 20) if timeout is None else timeout))

    @abstractmethod
    def _resolve_api_key(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def _resolve_model_id(self) -> str:
        raise NotImplementedError

    def is_configured(self) -> bool:
        return bool(self.api_key and self.model_id)

    def safe_status(self) -> dict:
        configured = self.is_configured()
        return {
            "provider": self.name,
            "configured": configured,
            "available": configured,
            "model": self.model_id if configured else "",
            "default_model": self.model_id,
        }

    @abstractmethod
    def generate(self, request: AIRequest) -> AIProviderResult:
        raise NotImplementedError


class GeminiProvider(BaseAIProvider):
    name = "gemini"
    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
    SAFETY_FINISH_REASONS = {"SAFETY", "RECITATION", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"}

    def _resolve_api_key(self) -> str:
        return getattr(settings, "GEMINI_API_KEY", "").strip()

    def _resolve_model_id(self) -> str:
        return getattr(settings, "GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"

    def generate(self, request: AIRequest) -> AIProviderResult:
        if not self.is_configured():
            raise AIProviderUnavailableError(
                "Gemini provider is not configured.",
                category="provider_unconfigured",
                provider=self.name,
            )

        encoded_model = urllib.parse.quote(self.model_id, safe="-._")
        url = f"{self.BASE_URL}/{encoded_model}:generateContent"
        generation_config: dict = {
            "temperature": request.temperature,
            "maxOutputTokens": request.max_output_tokens,
        }
        if request.expect_json:
            generation_config["responseMimeType"] = "application/json"

        payload = {
            "systemInstruction": {"parts": [{"text": request.system_instruction}]},
            "contents": [{"role": "user", "parts": [{"text": request.user_prompt}]}],
            "generationConfig": generation_config,
        }
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }

        body = _post_json(self.name, url, payload, headers, self.timeout)
        candidates = body.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise AIValidationError("Gemini returned no candidates.", category="empty_response", provider=self.name)

        first = candidates[0] if isinstance(candidates[0], dict) else {}
        finish_reason = str(first.get("finishReason") or "").upper()
        if finish_reason in self.SAFETY_FINISH_REASONS:
            raise AIPermanentError(
                "Gemini blocked response due to safety filters.",
                category="safety_blocked",
                provider=self.name,
            )

        content_obj = first.get("content")
        parts = content_obj.get("parts") or [] if isinstance(content_obj, dict) else []
        if not isinstance(parts, list):
            parts = []
        text_chunks = [p.get("text", "") for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)]
        raw_text = "".join(text_chunks).strip()
        if not raw_text:
            raise AIValidationError("Gemini candidate contained no text output.", category="empty_response", provider=self.name)

        raw_usage = body.get("usageMetadata")
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        prompt_tokens = _safe_int(usage.get("promptTokenCount"))
        output_tokens = _safe_int(usage.get("candidatesTokenCount"))
        total_tokens = _safe_int(usage.get("totalTokenCount"), prompt_tokens + output_tokens)

        return AIProviderResult(
            provider=self.name,
            model_id=self.model_id,
            raw_text=raw_text,
            input_tokens=prompt_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
        )


class GroqProvider(BaseAIProvider):
    name = "groq"
    ENDPOINT_URL = "https://api.groq.com/openai/v1/chat/completions"

    def _resolve_api_key(self) -> str:
        return getattr(settings, "GROQ_API_KEY", "").strip()

    def _resolve_model_id(self) -> str:
        return getattr(settings, "GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile"

    def generate(self, request: AIRequest) -> AIProviderResult:
        if not self.is_configured():
            raise AIProviderUnavailableError(
                "Groq provider is not configured.",
                category="provider_unconfigured",
                provider=self.name,
            )

        payload: dict = {
            "model": self.model_id,
            "messages": [
                {"role": "system", "content": request.system_instruction},
                {"role": "user", "content": request.user_prompt},
            ],
            "temperature": request.temperature,
            "max_tokens": request.max_output_tokens,
        }
        if request.expect_json:
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": "HireFlow/1.0",
        }

        body = _post_json(self.name, self.ENDPOINT_URL, payload, headers, self.timeout)
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices:
            raise AIValidationError("Groq returned no choices.", category="empty_response", provider=self.name)

        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") or {}
        raw_content = message.get("content") if isinstance(message, dict) else ""
        raw_text = raw_content.strip() if isinstance(raw_content, str) else ""
        if not raw_text:
            raise AIValidationError("Groq choice contained no text output.", category="empty_response", provider=self.name)

        usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        prompt_tokens = _safe_int(usage.get("prompt_tokens"))
        output_tokens = _safe_int(usage.get("completion_tokens"))
        total_tokens = _safe_int(usage.get("total_tokens"), prompt_tokens + output_tokens)

        return AIProviderResult(
            provider=self.name,
            model_id=self.model_id,
            raw_text=raw_text,
            input_tokens=prompt_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
        )
