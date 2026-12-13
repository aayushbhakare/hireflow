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
