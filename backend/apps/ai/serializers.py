from rest_framework import serializers

from .models import AIUsageRecord


class AIUsageRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = AIUsageRecord
        fields = (
            "id",
            "task_type",
            "prompt_version",
            "provider",
            "model_id",
            "status",
            "cache_hit",
            "fallback_used",
            "attempts",
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "latency_ms",
            "error_category",
            "created_at",
        )
        read_only_fields = fields
