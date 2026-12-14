from dataclasses import dataclass, field
from typing import Any


class AIServiceError(Exception):
    def __init__(self, message: str, *, category: str = "ai_error", provider: str = ""):
        super().__init__(message)
        self.category = category
        self.provider = provider


class AIProviderUnavailableError(AIServiceError):
    pass


class AITransientError(AIServiceError):
    pass


class AIPermanentError(AIServiceError):
    pass


class AIValidationError(AIServiceError):
    pass


class AIRateLimitError(AIServiceError):
    pass


@dataclass(frozen=True)
class AIRequest:
    task_type: str
    prompt_version: str
    system_instruction: str
    user_prompt: str
    expect_json: bool = True
    temperature: float = 0.0
    max_output_tokens: int = 1024


@dataclass(frozen=True)
class AIProviderResult:
    provider: str
    model_id: str
    raw_text: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class AIResponse:
    task_type: str
    prompt_version: str
    provider: str
    model_id: str
    data: dict[str, Any]
    cache_hit: bool = False
    fallback_used: bool = False
    attempts: int = 1
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


SAFE_ERROR_MESSAGES: dict[str, str] = {
    "rate_limit": "AI provider rate limit reached. Please try again later.",
    "rate_limit_per_minute": "AI per-minute request limit reached. Please wait a moment and retry.",
    "daily_request_limit": "AI daily request budget reached. Please try again tomorrow.",
    "sensitive_data_blocked": "Input contains blocked credential or session patterns and cannot be sent to AI.",
    "input_too_large": "Input exceeds the maximum length supported for AI analysis.",
    "invalid_input": "Input could not be prepared for AI analysis.",
    "provider_unconfigured": "AI analysis provider is not configured on this server.",
    "invalid_api_key": "AI provider authentication failed. Check server configuration.",
    "safety_blocked": "AI provider blocked this content under safety rules.",
    "empty_response": "AI provider returned an empty response. Please retry.",
    "invalid_json": "AI response was not valid JSON. Please retry.",
    "invalid_json_type": "AI response format was unexpected. Please retry.",
    "missing_required_fields": "AI response missed required fields. Please retry.",
    "unexpected_fields": "AI response contained unexpected fields. Please retry.",
    "schema_mismatch": "AI response did not match the expected structure. Please retry.",
    "timeout": "AI provider request timed out. Please retry.",
    "upstream_unavailable": "AI provider is temporarily unavailable. Please retry.",
    "network_error": "Network error communicating with AI provider. Please retry.",
}


def safe_ai_error_message(exc: AIServiceError) -> str:
    """Return a concise, provider-safe error message without internal diagnostics."""
    return SAFE_ERROR_MESSAGES.get(
        exc.category,
        "AI analysis could not be completed due to a service issue. Please retry.",
    )
