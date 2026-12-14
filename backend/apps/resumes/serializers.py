from pathlib import Path

from rest_framework import serializers

from .intelligence import compare_analysis_with_profile
from .models import Resume, ResumeExtraction, ResumeIntelligence
from .profile_sync import detect_profile_conflicts
from .validators import validate_resume_upload

REVIEW_DICT_KEYS = {"personal"}
REVIEW_STR_KEYS = {"summary"}
REVIEW_LIST_KEYS = {
    "education",
    "technical_skills",
    "non_technical_skills",
    "experience",
    "internships",
    "projects",
    "certifications",
    "languages",
}

CONFIRMABLE_PERSONAL_FIELDS = (
    "full_name",
    "phone",
    "contact_email",
    "city",
    "linkedin_url",
    "github_url",
    "summary",
)

CONFIRMABLE_SECTIONS = (
    "education",
    "technical_skills",
    "non_technical_skills",
    "experience",
    "internships",
    "projects",
    "certifications",
    "languages",
)


class ResumeUploadSerializer(serializers.Serializer):
    file = serializers.FileField(write_only=True)
    title = serializers.CharField(max_length=160, required=False, allow_blank=True)
    is_preferred = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        filename, file_format, data = validate_resume_upload(attrs["file"])
        raw_title = (attrs.get("title") or "").strip()
        default_title = Path(filename).stem[:160] or "Resume"
        attrs["sanitized_filename"] = filename
        attrs["file_format"] = file_format
        attrs["file_bytes"] = data
        attrs["title"] = (raw_title or default_title)[:160]
        return attrs


class ResumeListSerializer(serializers.ModelSerializer):
    intelligence_status = serializers.SerializerMethodField()
    intelligence_stale = serializers.SerializerMethodField()

    class Meta:
        model = Resume
        fields = (
            "id",
            "title",
            "original_filename",
            "file_format",
            "file_size",
            "processing_status",
            "processing_error",
            "is_preferred",
            "intelligence_status",
            "intelligence_stale",
            "uploaded_at",
            "parsed_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_intelligence_status(self, obj: Resume) -> str | None:
        intelligence = getattr(obj, "intelligence", None)
        if intelligence is None:
            return None
        return ResumeIntelligence.STATUS_STALE if intelligence.is_stale else intelligence.status

    def get_intelligence_stale(self, obj: Resume) -> bool:
        intelligence = getattr(obj, "intelligence", None)
        return bool(intelligence.is_stale) if intelligence is not None else False


class ResumeRenameSerializer(serializers.ModelSerializer):
    class Meta:
        model = Resume
        fields = ("title",)

    def validate_title(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Resume title cannot be blank.")
        return cleaned


class ResumeExtractionSerializer(serializers.ModelSerializer):
    conflicts_with_profile = serializers.SerializerMethodField()

    class Meta:
        model = ResumeExtraction
        fields = (
            "extracted_data",
            "reviewed_data",
            "missing_sections",
            "uncertain_fields",
            "conflicts_with_profile",
            "parser_version",
            "is_user_reviewed",
            "confirmed_at",
            "confirmed_sections",
            "updated_at",
        )
        read_only_fields = fields

    def get_conflicts_with_profile(self, obj: ResumeExtraction) -> list[dict]:
        return detect_profile_conflicts(obj.reviewed_data, obj.resume.user)


class ResumeDetailSerializer(ResumeListSerializer):
    extraction = ResumeExtractionSerializer(read_only=True)

    class Meta(ResumeListSerializer.Meta):
        fields = ResumeListSerializer.Meta.fields + ("extraction",)
        read_only_fields = fields


class ResumeExtractionUpdateSerializer(serializers.Serializer):
    reviewed_data = serializers.DictField()

    def validate_reviewed_data(self, value: dict) -> dict:
        allowed_keys = REVIEW_DICT_KEYS | REVIEW_STR_KEYS | REVIEW_LIST_KEYS
        unknown = set(value.keys()) - allowed_keys
        if unknown:
            raise serializers.ValidationError(f"Unsupported sections: {', '.join(sorted(unknown))}")

        for key in REVIEW_DICT_KEYS:
            if key in value and not isinstance(value[key], dict):
                raise serializers.ValidationError(f"'{key}' must be an object.")
        for key in REVIEW_STR_KEYS:
            if key in value and not isinstance(value[key], str):
                raise serializers.ValidationError(f"'{key}' must be a string.")
        for key in REVIEW_LIST_KEYS:
            if key in value and not isinstance(value[key], list):
                raise serializers.ValidationError(f"'{key}' must be a list.")
        return value


class ResumeConfirmProfileSerializer(serializers.Serializer):
    personal_fields = serializers.ListField(
        child=serializers.ChoiceField(choices=CONFIRMABLE_PERSONAL_FIELDS),
        required=False,
        default=list,
    )
    sections = serializers.ListField(
        child=serializers.ChoiceField(choices=CONFIRMABLE_SECTIONS),
        required=False,
        default=list,
    )
    overwrite_existing = serializers.BooleanField(required=False, default=False)


class ResumeIntelligenceSerializer(serializers.ModelSerializer):
    resume_id = serializers.UUIDField(read_only=True)
    status = serializers.SerializerMethodField()
    error_message = serializers.SerializerMethodField()
    is_stale = serializers.BooleanField(read_only=True)
    analysis_data = serializers.SerializerMethodField()
    profile_comparison = serializers.SerializerMethodField()

    class Meta:
        model = ResumeIntelligence
        fields = (
            "id",
            "resume_id",
            "status",
            "error_message",
            "content_hash",
            "is_stale",
            "prompt_version",
            "ai_provider",
            "ai_model",
            "cache_hit",
            "fallback_used",
            "analysis_data",
            "profile_comparison",
            "analyzed_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_status(self, obj: ResumeIntelligence) -> str:
        return ResumeIntelligence.STATUS_STALE if obj.is_stale else obj.status

    def get_error_message(self, obj: ResumeIntelligence) -> str:
        if obj.is_stale and not obj.error_message:
            return "Resume content changed after this analysis was generated. Refresh to update."
        return obj.error_message

    def get_analysis_data(self, obj: ResumeIntelligence) -> dict:
        # Never present invalidated/stale AI results as current output.
        if obj.is_stale or obj.status != ResumeIntelligence.STATUS_COMPLETED:
            return {}
        return obj.analysis_data

    def get_profile_comparison(self, obj: ResumeIntelligence) -> dict | None:
        if obj.is_stale or obj.status != ResumeIntelligence.STATUS_COMPLETED:
            return None
        return compare_analysis_with_profile(
            obj.analysis_data,
            getattr(obj.resume, "extraction", None),
            obj.resume.user,
        )


class ResumeAnalysisStartSerializer(serializers.Serializer):
    refresh = serializers.BooleanField(required=False, default=False)
