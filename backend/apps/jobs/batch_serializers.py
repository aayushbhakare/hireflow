import re

from rest_framework import serializers

from apps.portals.services import reject_forbidden_secret_keys

from .connectors import CONNECTOR_REGISTRY
from .models import ApplicationBatch, BatchAutomationRule

HEX_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def _clean_unique_list(value, *, allowed: tuple[str, ...], field_name: str, allow_empty: bool = False) -> list[str]:
    if not isinstance(value, list):
        raise serializers.ValidationError(f"{field_name} must be a list.")
    cleaned: list[str] = []
    for raw in value:
        key = str(raw or "").strip().lower()
        if key not in allowed:
            raise serializers.ValidationError(
                f"Unsupported value '{key}' in {field_name}. Allowed: {', '.join(allowed)}."
            )
        if key not in cleaned:
            cleaned.append(key)
    if not allow_empty and not cleaned:
        raise serializers.ValidationError(f"Select at least one value for {field_name}.")
    return cleaned


def _validate_expected_hashes(value: dict) -> dict[str, str]:
    if not isinstance(value, dict):
        raise serializers.ValidationError("expected_hashes must map batch item IDs to 64-char SHA-256 hex digests.")
    cleaned: dict[str, str] = {}
    for k, v in value.items():
        key = str(k or "").strip()
        digest = str(v or "").strip().lower()
        if not key or not digest or not HEX_HASH_RE.match(digest):
            raise serializers.ValidationError("Each expected_hashes entry must contain a valid SHA-256 hex digest.")
        cleaned[key] = digest
    return cleaned


class BatchAutomationRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = BatchAutomationRule
        fields = (
            "min_suitability_score",
            "allowed_priorities",
            "max_applications_per_batch",
            "max_applications_per_day",
            "max_concurrent_executions",
            "allowed_destinations",
            "require_user_authorization",
            "schedule_enabled",
            "schedule_interval_minutes",
            "enabled_sources",
            "run_ai_evaluation",
            "run_ai_answers",
            "last_batch_at",
            "next_batch_at",
            "updated_at",
        )
        read_only_fields = ("last_batch_at", "next_batch_at", "updated_at")

    def validate(self, attrs):
        reject_forbidden_secret_keys(self.initial_data if isinstance(self.initial_data, dict) else {})
        return attrs

    def validate_min_suitability_score(self, value: float) -> float:
        if value < 0.0 or value > 100.0:
            raise serializers.ValidationError("Minimum suitability score must be between 0 and 100.")
        return round(float(value), 2)

    def validate_allowed_priorities(self, value) -> list[str]:
        return _clean_unique_list(
            value,
            allowed=BatchAutomationRule.ALLOWED_PRIORITY_VALUES,
            field_name="allowed_priorities",
        )

    def validate_allowed_destinations(self, value) -> list[str]:
        return _clean_unique_list(
            value,
            allowed=BatchAutomationRule.SUPPORTED_DESTINATION_VALUES,
            field_name="allowed_destinations",
        )

    def validate_max_applications_per_batch(self, value: int) -> int:
        if value < 1 or value > 100:
            raise serializers.ValidationError("max_applications_per_batch must be between 1 and 100.")
        return value

    def validate_max_applications_per_day(self, value: int) -> int:
        if value < 1 or value > 200:
            raise serializers.ValidationError("max_applications_per_day must be between 1 and 200.")
        return value

    def validate_max_concurrent_executions(self, value: int) -> int:
        if value < 1 or value > 5:
            raise serializers.ValidationError("max_concurrent_executions must be between 1 and 5.")
        return value

    def validate_schedule_interval_minutes(self, value: int) -> int:
        if value < BatchAutomationRule.MIN_INTERVAL_MINUTES or value > BatchAutomationRule.MAX_INTERVAL_MINUTES:
            raise serializers.ValidationError(
                f"schedule_interval_minutes must be between {BatchAutomationRule.MIN_INTERVAL_MINUTES} "
                f"and {BatchAutomationRule.MAX_INTERVAL_MINUTES}."
            )
        return value

    def validate_enabled_sources(self, value) -> list[str]:
        return _clean_unique_list(
            value,
            allowed=tuple(CONNECTOR_REGISTRY.keys()),
            field_name="enabled_sources",
            allow_empty=True,
        )


class BatchCreateSerializer(serializers.Serializer):
    sources = serializers.ListField(
        child=serializers.CharField(max_length=32),
        required=False,
        allow_empty=False,
    )
    auto_authorize_stage_1 = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if isinstance(self.initial_data, dict):
            reject_forbidden_secret_keys(self.initial_data)
        return attrs

    def validate_sources(self, value: list[str]) -> list[str]:
        return _clean_unique_list(
            value,
            allowed=tuple(CONNECTOR_REGISTRY.keys()),
            field_name="sources",
        )


class Stage2ApplyAllSerializer(serializers.Serializer):
    confirm_execution = serializers.BooleanField(required=False, default=False)
    expected_hashes = serializers.DictField(
        child=serializers.CharField(max_length=64),
        required=False,
        default=dict,
    )

    def validate(self, attrs):
        if isinstance(self.initial_data, dict):
            reject_forbidden_secret_keys(self.initial_data)
        return attrs

    def validate_expected_hashes(self, value: dict) -> dict[str, str]:
        return _validate_expected_hashes(value)


class Stage2ApplySelectedSerializer(Stage2ApplyAllSerializer):
    item_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=True,
        allow_empty=False,
    )

    def validate_item_ids(self, value) -> list[str]:
        return list(dict.fromkeys(str(v) for v in value))


class ApplicationBatchProgressSerializer(serializers.ModelSerializer):
    discovery_run_status = serializers.SerializerMethodField()

    class Meta:
        model = ApplicationBatch
        fields = (
            "id",
            "trigger_type",
            "status",
            "sources_requested",
            "rules_snapshot",
            "discovery_run_id",
            "discovery_run_status",
            "total_listings_retrieved",
            "duplicate_listings_count",
            "stage_1_auto_authorized",
            "stage_2_decision",
            "stage_2_decided_at",
            "cancel_requested",
            "cancelled_at",
            "error_message",
            "started_at",
            "stage_1_completed_at",
            "completed_at",
            "expires_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_discovery_run_status(self, obj: ApplicationBatch) -> str | None:
        return obj.discovery_run.status if obj.discovery_run else None
