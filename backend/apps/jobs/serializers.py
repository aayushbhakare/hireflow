from rest_framework import serializers

from .analyzer import JobDescriptionInputError, validate_job_description_text
from .models import JobDescriptionAnalysis


class JobDescriptionSubmitSerializer(serializers.Serializer):
    raw_description = serializers.CharField(allow_blank=True)
    title_hint = serializers.CharField(max_length=160, required=False, allow_blank=True, default="")
    company_hint = serializers.CharField(max_length=160, required=False, allow_blank=True, default="")
    refresh = serializers.BooleanField(required=False, default=False)

    def validate_raw_description(self, value: str) -> str:
        try:
            return validate_job_description_text(value)
        except JobDescriptionInputError as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def validate_title_hint(self, value: str) -> str:
        return value.strip()[:160]

    def validate_company_hint(self, value: str) -> str:
        return value.strip()[:160]


class JobDescriptionListSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobDescriptionAnalysis
        fields = (
            "id",
            "source_type",
            "title_hint",
            "company_hint",
            "status",
            "error_message",
            "ai_provider",
            "ai_model",
            "cache_hit",
            "analyzed_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class JobDescriptionDetailSerializer(JobDescriptionListSerializer):
    class Meta(JobDescriptionListSerializer.Meta):
        fields = JobDescriptionListSerializer.Meta.fields + (
            "raw_description",
            "prompt_version",
            "fallback_used",
            "structured_data",
        )
        read_only_fields = fields
