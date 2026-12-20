import json
import math
import re
from typing import Any

from .types import AIValidationError

CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.IGNORECASE | re.DOTALL)


def parse_json_object(raw_text: str) -> dict[str, Any]:
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise AIValidationError("AI provider returned an empty response.", category="empty_response")

    candidate = raw_text.strip()
    fence_match = CODE_FENCE_RE.match(candidate)
    if fence_match:
        candidate = fence_match.group(1).strip()

    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise AIValidationError("AI provider response was not valid JSON.", category="invalid_json") from exc

    if not isinstance(parsed, dict):
        raise AIValidationError("AI provider JSON response must be an object.", category="invalid_json_type")
    return parsed


def _validate_field(name: str, value: Any, spec: dict[str, Any]) -> Any:
    expected_type = spec.get("type", "str")

    if value is None:
        if spec.get("nullable", False):
            return None
        raise AIValidationError(f"Field '{name}' cannot be null.", category="schema_mismatch")

    if expected_type == "str":
        if not isinstance(value, str):
            raise AIValidationError(f"Field '{name}' must be a string.", category="schema_mismatch")
        cleaned = value.strip()
        min_len = spec.get("min_length", 0)
        max_len = spec.get("max_length")
        if len(cleaned) < min_len:
            raise AIValidationError(f"Field '{name}' is shorter than minimum length {min_len}.", category="schema_mismatch")
        if max_len is not None and len(cleaned) > max_len:
            raise AIValidationError(f"Field '{name}' exceeds maximum length {max_len}.", category="schema_mismatch")
        choices = spec.get("choices")
        if choices is not None and cleaned not in choices:
            raise AIValidationError(f"Field '{name}' has unsupported value.", category="schema_mismatch")
        return cleaned

    if expected_type == "int":
        if type(value) is not int:
            raise AIValidationError(f"Field '{name}' must be an integer.", category="schema_mismatch")
        if "min" in spec and value < spec["min"]:
            raise AIValidationError(f"Field '{name}' is below minimum {spec['min']}.", category="schema_mismatch")
        if "max" in spec and value > spec["max"]:
            raise AIValidationError(f"Field '{name}' exceeds maximum {spec['max']}.", category="schema_mismatch")
        return value

    if expected_type == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise AIValidationError(f"Field '{name}' must be a number.", category="schema_mismatch")
        num = float(value)
        if not math.isfinite(num):
            raise AIValidationError(f"Field '{name}' must be a finite number.", category="schema_mismatch")
        if "min" in spec and num < spec["min"]:
            raise AIValidationError(f"Field '{name}' is below minimum {spec['min']}.", category="schema_mismatch")
        if "max" in spec and num > spec["max"]:
            raise AIValidationError(f"Field '{name}' exceeds maximum {spec['max']}.", category="schema_mismatch")
        return num

    if expected_type == "bool":
        if not isinstance(value, bool):
            raise AIValidationError(f"Field '{name}' must be a boolean.", category="schema_mismatch")
        return value

    if expected_type == "list":
        if not isinstance(value, list):
            raise AIValidationError(f"Field '{name}' must be a list.", category="schema_mismatch")
        max_items = spec.get("max_items")
        if max_items is not None and len(value) > max_items:
            raise AIValidationError(f"Field '{name}' exceeds max items {max_items}.", category="schema_mismatch")
        item_spec = spec.get("item_schema")
        if item_spec is None and "item_type" in spec:
            item_spec = {
                "type": spec["item_type"],
                "max_length": spec.get("item_max_length"),
                "min_length": spec.get("item_min_length", 0),
            }
        if item_spec is not None:
            return [_validate_field(f"{name}[{i}]", item, item_spec) for i, item in enumerate(value)]
        return value

    if expected_type == "dict":
        if not isinstance(value, dict):
            raise AIValidationError(f"Field '{name}' must be an object.", category="schema_mismatch")
        nested_schema = spec.get("schema")
        if nested_schema is not None:
            return validate_structured_output(value, nested_schema)
        return value

    raise AIValidationError(f"Unsupported schema field type '{expected_type}'.", category="schema_mismatch")


def validate_structured_output(raw_or_dict: str | dict[str, Any], schema: dict[str, Any] | None = None) -> dict[str, Any]:
    parsed = parse_json_object(raw_or_dict) if isinstance(raw_or_dict, str) else raw_or_dict
    if not isinstance(parsed, dict):
        raise AIValidationError("AI output must be a JSON object.", category="invalid_json_type")

    if not schema:
        return parsed

    fields_spec = schema.get("fields", {})
    required_fields = schema.get("required", [])
    allow_extra = schema.get("allow_extra_fields", True)

    missing = [field for field in required_fields if field not in parsed]
    if missing:
        raise AIValidationError(
            f"AI response is missing required fields: {', '.join(missing)}.",
            category="missing_required_fields",
        )

    if not allow_extra and fields_spec:
        extra = sorted(set(parsed.keys()) - set(fields_spec.keys()))
        if extra:
            raise AIValidationError(
                f"AI response contained unexpected fields: {', '.join(extra)}.",
                category="unexpected_fields",
            )

    validated: dict[str, Any] = {}
    for key, value in parsed.items():
        if key in fields_spec:
            validated[key] = _validate_field(key, value, fields_spec[key])
        else:
            validated[key] = value
    return validated


_QUOTE_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2022": " ",
        "\u25aa": " ",
        "\u25e6": " ",
        "\u2023": " ",
    }
)


def _normalize_match_text(text: str) -> str:
    cleaned = str(text or "").translate(_QUOTE_TRANSLATION).lower()
    return re.sub(r"\s+", " ", cleaned).strip()


def _evidence_exists(norm_source: str, quote: str) -> bool:
    norm_quote = _normalize_match_text(quote).strip(' "\'.,:;-*')
    if not norm_quote or not any(ch.isalnum() for ch in norm_quote):
        return False
    segments = [seg.strip(' "\'.,:;-*') for seg in re.split(r"\.{3,}|\u2026", norm_quote)]
    meaningful = [seg for seg in segments if len(seg) >= 3]
    if not meaningful:
        meaningful = [norm_quote]
    return all(seg in norm_source for seg in meaningful)


def _token_exists(norm_source: str, token: str) -> bool:
    norm_token = _normalize_match_text(token).strip(' "\'.,:;')
    if not norm_token:
        return False
    if len(norm_token) <= 3:
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(norm_token)}(?![a-z0-9])", norm_source))
    return norm_token in norm_source


def _label_for_item(node: dict[str, Any], fallback: str) -> str:
    for key in ("name", "title", "role", "company", "requirement", "strength", "text"):
        val = str(node.get(key) or "").strip()
        if val:
            return val[:120]
    return fallback


def verify_and_scrub_evidence(
    payload: dict[str, Any],
    source_text: str,
    *,
    prunable_list_keys: set[str] | None = None,
) -> list[dict[str, str]]:
    """Verify AI evidence quotes against source_text; strip fabricated quotes and flag ungrounded items."""
    norm_source = _normalize_match_text(source_text)
    prunable = prunable_list_keys or set()
    warnings: list[dict[str, str]] = []

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            if "evidence" in node:
                quote = str(node.get("evidence") or "").strip()
                if quote and not _evidence_exists(norm_source, quote):
                    label = _label_for_item(node, path)
                    node["evidence"] = ""
                    warnings.append(
                        {
                            "path": path,
                            "item": label,
                            "reason": "Removed unsupported evidence quotation not found in source text.",
                        }
                    )
            for k, v in list(node.items()):
                sub_path = f"{path}.{k}" if path else str(k)
                if isinstance(v, list) and k in prunable:
                    kept = []
                    for idx, item in enumerate(v):
                        if isinstance(item, dict):
                            quote = str(item.get("evidence") or "").strip()
                            item_name = str(item.get("name") or "").strip()
                            if (not quote or not _evidence_exists(norm_source, quote)) and not _token_exists(norm_source, item_name):
                                warnings.append(
                                    {
                                        "path": sub_path,
                                        "item": item_name or f"{k}[{idx}]",
                                        "reason": "Removed ungrounded item whose name and quotation were not found in source text.",
                                    }
                                )
                                continue
                        _walk(item, f"{sub_path}[{idx}]")
                        kept.append(item)
                    node[k] = kept
                else:
                    _walk(v, sub_path)
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")

    _walk(payload, "")
    return warnings
