from typing import Any

from rest_framework import serializers

from apps.resumes.models import Resume
from config.security import reject_forbidden_keys

from .execution_auth import (
    compute_execution_payload_hash,
    preparation_requires_sensitive_ack,
    resolve_destination_connector_info,
)
from .models import (
    ApplicationAnswer,
    ApplicationExecution,
    ApplicationFieldMapping,
    ApplicationPreparation,
    TailoredResume,
    ResumeRecommendation,
)
from .preparation import compute_preparation_input_state
from .resume_recommendation import compute_recommendation_input_state
from .serializers import CanonicalJobDetailSerializer, JobEvaluationDetailSerializer

FORBIDDEN_INPUT_FIELDS = {
    "password",
    "passcode",
    "cookies",
    "session_data",
    "encrypted_session_data",
    "api_key",
    "secret_key",
    "access_token",
    "refresh_token",
}


def reject_secret_payload(raw_data: Any) -> None:
    def _raise_validation(key):
        return serializers.ValidationError(f"Secret field '{key}' is not permitted here.")

    reject_forbidden_keys(raw_data, keys=FORBIDDEN_INPUT_FIELDS, error_factory=_raise_validation)


class ResumeRecommendationRequestSerializer(serializers.Serializer):
    refresh = serializers.BooleanField(required=False, default=False)


class ResumeRecommendationSerializer(serializers.ModelSerializer):
    recommended_resume_title = serializers.SerializerMethodField()
    is_stale = serializers.SerializerMethodField()
    effective_status = serializers.SerializerMethodField()
    stale_reasons = serializers.SerializerMethodField()

    class Meta:
        model = ResumeRecommendation
        fields = (
            "id",
            "canonical_job_id",
            "status",
            "effective_status",
            "is_stale",
            "stale_reasons",
            "outcome",
            "recommended_resume_id",
            "recommended_resume_title",
            "fit_score",
            "recommendation_explanation",
            "factor_scores",
            "strengths",
            "gaps",
            "alternatives",
            "has_unverified_warnings",
            "unverified_warnings",
            "error_message",
            "evaluated_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_recommended_resume_title(self, obj: ResumeRecommendation) -> str | None:
        return obj.recommended_resume.title if obj.recommended_resume else None

    def _stale_reasons(self, obj: ResumeRecommendation) -> list[str]:
        if obj.status in {ResumeRecommendation.STATUS_PENDING, ResumeRecommendation.STATUS_PROCESSING}:
            return []
        if obj.status == ResumeRecommendation.STATUS_STALE:
            return ["Candidate profile, resumes, or job inputs changed after recommendation."]
        current = compute_recommendation_input_state(obj.user, obj.canonical_job)
        reasons = []
        if obj.profile_hash and obj.profile_hash != current["profile_hash"]:
            reasons.append("Verified candidate profile changed.")
        if obj.resumes_hash and obj.resumes_hash != current["resumes_hash"]:
            reasons.append("Resume Library or extraction status changed.")
        if obj.job_content_hash and obj.job_content_hash != current["job_content_hash"]:
            reasons.append("Job details or description analysis changed.")
        if obj.config_hash and obj.config_hash != current["config_hash"]:
            reasons.append("Recommendation configuration changed.")
        return reasons

    def get_stale_reasons(self, obj: ResumeRecommendation) -> list[str]:
        return self._stale_reasons(obj)

    def get_is_stale(self, obj: ResumeRecommendation) -> bool:
        return obj.status == ResumeRecommendation.STATUS_STALE or bool(self._stale_reasons(obj))

    def get_effective_status(self, obj: ResumeRecommendation) -> str:
        return ResumeRecommendation.STATUS_STALE if self.get_is_stale(obj) else obj.status


class TailoredResumeCreateSerializer(serializers.Serializer):
    source_resume_id = serializers.UUIDField(required=False, allow_null=True)
    refresh = serializers.BooleanField(required=False, default=False)
    use_ai = serializers.BooleanField(required=False, default=True)


class TailoredResumeSerializer(serializers.ModelSerializer):
    source_resume_title = serializers.SerializerMethodField()
    approval_valid = serializers.SerializerMethodField()

    class Meta:
        model = TailoredResume
        fields = (
            "id",
            "canonical_job_id",
            "source_resume_id",
            "source_resume_title",
            "version_number",
            "status",
            "is_approved",
            "approval_valid",
            "content_hash",
            "approved_content_hash",
            "proposed_title",
            "proposed_sections",
            "proposed_plain_text",
            "changes_summary",
            "clarifications_needed",
            "rejected_reason",
            "ai_used",
            "prompt_version",
            "ai_provider",
            "ai_model",
            "cache_hit",
            "evidence_warnings",
            "error_message",
            "approved_at",
            "rejected_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_source_resume_title(self, obj: TailoredResume) -> str | None:
        return obj.source_resume.title if obj.source_resume else None

    def get_approval_valid(self, obj: TailoredResume) -> bool:
        return bool(
            obj.is_approved
            and obj.approved_content_hash
            and obj.content_hash == obj.approved_content_hash
        )


class TailoredResumeUpdateSerializer(serializers.Serializer):
    proposed_title = serializers.CharField(required=False, max_length=255)
    proposed_sections = serializers.DictField(required=False)

    def validate(self, attrs):
        reject_secret_payload(self.initial_data)
        if "proposed_sections" in attrs:
            required_keys = {
                "summary",
                "skills_ordered",
                "experience_highlights",
                "project_highlights",
                "education_summary",
                "certifications",
            }
            sections = attrs["proposed_sections"]
            extra = set(sections.keys()) - required_keys
            missing = required_keys - set(sections.keys())
            if extra or missing:
                raise serializers.ValidationError(
                    {"proposed_sections": f"Sections must contain exact keys: {sorted(required_keys)}."}
                )
        return attrs


class TailoredResumeRejectSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, max_length=255, default="")


class ApplicationFieldMappingSerializer(serializers.ModelSerializer):
    class Meta:
        model = ApplicationFieldMapping
        fields = (
            "id",
            "field_key",
            "field_label",
            "category",
            "mapped_value",
            "display_value",
            "source_type",
            "source_reference",
            "verification_status",
            "is_required",
            "is_sensitive",
            "requires_user_approval",
            "is_approved",
            "conflict_details",
            "notes",
            "display_order",
            "updated_at",
        )
        read_only_fields = fields


class ApplicationAnswerSerializer(serializers.ModelSerializer):
    effective_answer = serializers.CharField(read_only=True)

    class Meta:
        model = ApplicationAnswer
        fields = (
            "id",
            "question_key",
            "question_text",
            "question_category",
            "draft_answer",
            "edited_answer",
            "effective_answer",
            "supporting_evidence",
            "source_fields",
            "status",
            "is_sensitive",
            "requires_user_approval",
            "is_approved",
            "approved_text_hash",
            "clarification_prompt",
            "ai_used",
            "prompt_version",
            "ai_provider",
            "ai_model",
            "evidence_warnings",
            "display_order",
            "approved_at",
            "updated_at",
        )
        read_only_fields = fields


class PrepareApplicationRequestSerializer(serializers.Serializer):
    refresh = serializers.BooleanField(required=False, default=False)
    use_ai_answers = serializers.BooleanField(required=False, default=False)


class RegenerateAnswerRequestSerializer(serializers.Serializer):
    use_ai = serializers.BooleanField(required=False, default=True)


class FieldMappingPatchSerializer(serializers.Serializer):
    field_key = serializers.CharField(max_length=64)
    display_value = serializers.CharField(required=False, allow_blank=True, max_length=1500)
    is_approved = serializers.BooleanField(required=False)


class AnswerPatchSerializer(serializers.Serializer):
    id = serializers.UUIDField(required=False)
    question_key = serializers.CharField(required=False, max_length=80)
    edited_answer = serializers.CharField(required=False, allow_blank=True, max_length=2500)
    is_approved = serializers.BooleanField(required=False)

    def validate(self, attrs):
        if not attrs.get("id") and not attrs.get("question_key"):
            raise serializers.ValidationError("Provide either 'id' or 'question_key' to update an answer.")
        return attrs


class NewQuestionSerializer(serializers.Serializer):
    question_text = serializers.CharField(min_length=5, max_length=400)
    question_category = serializers.CharField(required=False, default="general", max_length=40)
    use_ai = serializers.BooleanField(required=False, default=False)


class ApplicationPreparationPatchSerializer(serializers.Serializer):
    selected_resume_id = serializers.UUIDField(required=False, allow_null=True)
    use_tailored_resume = serializers.BooleanField(required=False)
    field_updates = FieldMappingPatchSerializer(many=True, required=False)
    answer_updates = AnswerPatchSerializer(many=True, required=False)
    new_question = NewQuestionSerializer(required=False)

    def validate_selected_resume_id(self, value):
        if value is None:
            return None
        request = self.context.get("request")
        resume = Resume.objects.filter(pk=value, user=request.user).first()
        if resume is None:
            raise serializers.ValidationError("Selected resume does not exist in your Resume Library.")
        if resume.processing_status != Resume.STATUS_COMPLETED:
            raise serializers.ValidationError(
                f"Resume '{resume.title}' has status '{resume.processing_status}' and cannot be selected yet."
            )
        return resume

    def validate(self, attrs):
        reject_secret_payload(self.initial_data)
        return attrs


class ApplicationExecutionAuthorizeSerializer(serializers.Serializer):
    expected_content_hash = serializers.CharField(required=False, allow_blank=True, max_length=64, default="")
    sensitive_acknowledged = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        reject_secret_payload(self.initial_data)
        return attrs


class ApplicationExecutionStartSerializer(serializers.Serializer):
    expected_content_hash = serializers.CharField(required=False, allow_blank=True, max_length=64, default="")

    def validate(self, attrs):
        reject_secret_payload(self.initial_data)
        return attrs


class ApplicationExecutionSkipSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, max_length=255, default="")

    def validate(self, attrs):
        reject_secret_payload(self.initial_data)
        return attrs


class ApplicationExecutionResolveSerializer(serializers.Serializer):
    action = serializers.ChoiceField(
        choices=["check_destination", "confirm_submitted", "allow_retry", "mark_skipped"]
    )
    confirmation_reference = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    notes = serializers.CharField(required=False, allow_blank=True, max_length=255, default="")

    def validate(self, attrs):
        reject_secret_payload(self.initial_data)
        return attrs


def build_execution_preview_payload(prep: ApplicationPreparation, execution: ApplicationExecution | None = None) -> dict[str, Any]:
    dest = resolve_destination_connector_info(prep.canonical_job)
    live_hash = compute_execution_payload_hash(prep)
    requires_sens = preparation_requires_sensitive_ack(prep)
    if execution is None:
        return {
            "exists": False,
            "id": None,
            "preparation_id": str(prep.id),
            "canonical_job_id": str(prep.canonical_job_id),
            "status": ApplicationExecution.STATUS_AWAITING_AUTHORIZATION,
            "destination_connector": dest["connector"],
            "destination_support": dest["support_level"],
            "destination_reason": dest["reason"],
            "target_url": dest["target_url"],
            "prepared_payload_hash": live_hash,
            "current_payload_hash": live_hash,
            "authorized_payload_hash": "",
            "is_authorized": False,
            "authorization_valid": False,
            "authorized_at": None,
            "sensitive_acknowledged": False,
            "requires_sensitive_ack": requires_sens,
            "execution_attempt_count": 0,
            "retry_blocked": False,
            "intervention_reason": "",
            "intervention_details": {},
            "failure_category": "",
            "failure_message": "",
            "submission_evidence": {},
            "confirmation_reference": "",
            "executed_at": None,
            "expires_at": None,
            "updated_at": None,
        }

    auth_valid = bool(
        execution.is_authorized
        and execution.authorized_payload_hash
        and execution.authorized_payload_hash == live_hash
    )
    return {
        "exists": True,
        "id": str(execution.id),
        "preparation_id": str(prep.id),
        "canonical_job_id": str(prep.canonical_job_id),
        "status": execution.status,
        "destination_connector": execution.destination_connector or dest["connector"],
        "destination_support": execution.destination_support or dest["support_level"],
        "destination_reason": dest["reason"],
        "target_url": execution.target_url or dest["target_url"],
        "prepared_payload_hash": execution.prepared_payload_hash,
        "current_payload_hash": live_hash,
        "authorized_payload_hash": execution.authorized_payload_hash,
        "is_authorized": bool(execution.is_authorized),
        "authorization_valid": auth_valid,
        "authorized_at": execution.authorized_at.isoformat() if execution.authorized_at else None,
        "sensitive_acknowledged": bool(execution.sensitive_acknowledged),
        "requires_sensitive_ack": requires_sens,
        "execution_attempt_count": execution.execution_attempt_count,
        "retry_blocked": bool(execution.retry_blocked),
        "intervention_reason": execution.intervention_reason,
        "intervention_details": execution.intervention_details,
        "failure_category": execution.failure_category,
        "failure_message": execution.failure_message,
        "submission_evidence": execution.submission_evidence,
        "confirmation_reference": execution.confirmation_reference,
        "executed_at": execution.executed_at.isoformat() if execution.executed_at else None,
        "expires_at": execution.expires_at.isoformat() if execution.expires_at else None,
        "updated_at": execution.updated_at.isoformat() if execution.updated_at else None,
    }


class ApplicationPreparationDetailSerializer(serializers.ModelSerializer):
    job_detail = CanonicalJobDetailSerializer(source="canonical_job", read_only=True)
    evaluation_detail = JobEvaluationDetailSerializer(source="evaluation", read_only=True)
    recommendation_detail = ResumeRecommendationSerializer(source="resume_recommendation", read_only=True)
    selected_resume_title = serializers.SerializerMethodField()
    tailored_resume_detail = TailoredResumeSerializer(source="tailored_resume", read_only=True)
    tailored_versions = serializers.SerializerMethodField()
    available_resumes = serializers.SerializerMethodField()
    field_mappings = ApplicationFieldMappingSerializer(many=True, read_only=True)
    answers = ApplicationAnswerSerializer(many=True, read_only=True)
    execution_preview = serializers.SerializerMethodField()
    is_stale = serializers.SerializerMethodField()
    effective_status = serializers.SerializerMethodField()
    stale_reasons = serializers.SerializerMethodField()

    class Meta:
        model = ApplicationPreparation
        fields = (
            "id",
            "canonical_job_id",
            "status",
            "effective_status",
            "is_stale",
            "stale_reasons",
            "selected_resume_id",
            "selected_resume_title",
            "use_tailored_resume",
            "portal_connection_id",
            "portal_resume_status",
            "portal_comparison",
            "missing_items",
            "conflicts",
            "required_approvals",
            "blockers",
            "readiness_checklist",
            "error_message",
            "prepared_at",
            "created_at",
            "updated_at",
            "job_detail",
            "evaluation_detail",
            "recommendation_detail",
            "tailored_resume_detail",
            "tailored_versions",
            "available_resumes",
            "field_mappings",
            "answers",
            "execution_preview",
        )
        read_only_fields = fields

    def get_execution_preview(self, obj: ApplicationPreparation) -> dict[str, Any]:
        from django.utils import timezone

        ex = getattr(obj, "execution", None)
        if ex is not None and ex.expires_at is not None and ex.expires_at <= timezone.now():
            ex = None
        return build_execution_preview_payload(obj, ex)

    def get_selected_resume_title(self, obj: ApplicationPreparation) -> str | None:
        return obj.selected_resume.title if obj.selected_resume else None

    def get_tailored_versions(self, obj: ApplicationPreparation) -> list[dict[str, Any]]:
        versions = TailoredResume.objects.filter(
            user=obj.user,
            canonical_job=obj.canonical_job,
        ).select_related("source_resume")
        return TailoredResumeSerializer(versions, many=True).data

    def get_available_resumes(self, obj: ApplicationPreparation) -> list[dict[str, Any]]:
        resumes = Resume.objects.filter(user=obj.user).order_by("-is_preferred", "-updated_at")
        return [
            {
                "id": str(r.id),
                "title": r.title,
                "original_filename": r.original_filename,
                "processing_status": r.processing_status,
                "is_preferred": r.is_preferred,
            }
            for r in resumes
        ]

    def _stale_reasons(self, obj: ApplicationPreparation) -> list[str]:
        cached = getattr(obj, "_cached_stale_reasons", None)
        if cached is not None:
            return cached
        if obj.status in {ApplicationPreparation.STATUS_NOT_STARTED, ApplicationPreparation.STATUS_PROCESSING}:
            reasons = []
        elif obj.status == ApplicationPreparation.STATUS_STALE:
            reasons = ["Upstream profile, resume, evaluation, or portal state changed."]
        else:
            current = compute_preparation_input_state(obj.user, obj.canonical_job)
            reasons = []
            if obj.profile_hash and obj.profile_hash != current["profile_hash"]:
                reasons.append("Candidate profile changed.")
            if obj.preferences_hash and obj.preferences_hash != current["preferences_hash"]:
                reasons.append("Job preferences changed.")
            if obj.resumes_hash and obj.resumes_hash != current["resumes_hash"]:
                reasons.append("Resume library changed.")
            if obj.job_content_hash and obj.job_content_hash != current["job_content_hash"]:
                reasons.append("Job description or analysis changed.")
            if obj.evaluation_hash and obj.evaluation_hash != current["evaluation_hash"]:
                reasons.append("Job evaluation updated.")
            if obj.portal_state_hash and obj.portal_state_hash != current["portal_state_hash"]:
                reasons.append("Portal connection or portal resume state updated.")
        obj._cached_stale_reasons = reasons
        return reasons

    def get_stale_reasons(self, obj: ApplicationPreparation) -> list[str]:
        return self._stale_reasons(obj)

    def get_is_stale(self, obj: ApplicationPreparation) -> bool:
        return obj.status == ApplicationPreparation.STATUS_STALE or bool(self._stale_reasons(obj))

    def get_effective_status(self, obj: ApplicationPreparation) -> str:
        return ApplicationPreparation.STATUS_STALE if self.get_is_stale(obj) else obj.status
