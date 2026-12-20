from rest_framework import serializers

from apps.portals.services import reject_forbidden_secret_keys

from .analyzer import JobDescriptionInputError, validate_job_description_text
from .connectors import CONNECTOR_REGISTRY
from .discovery import validate_company_urls
from .evaluation import compute_evaluation_input_state, get_stale_reasons
from .models import (
    CanonicalJob,
    DiscoveryRun,
    DiscoverySchedule,
    DiscoverySourceResult,
    JobDescriptionAnalysis,
    JobEvaluation,
    JobSourceListing,
)
from .network import UnsafeURLError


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


class DiscoveryScheduleSerializer(serializers.ModelSerializer):
    class Meta:
        model = DiscoverySchedule
        fields = (
            "id",
            "is_enabled",
            "interval_minutes",
            "enabled_sources",
            "source_configs",
            "run_ai_analysis",
            "last_run_at",
            "last_success_at",
            "next_run_at",
            "updated_at",
        )
        read_only_fields = ("id", "last_run_at", "last_success_at", "next_run_at", "updated_at")

    def validate_interval_minutes(self, value: int) -> int:
        if value < DiscoverySchedule.MIN_INTERVAL_MINUTES or value > DiscoverySchedule.MAX_INTERVAL_MINUTES:
            raise serializers.ValidationError(
                f"Interval must be between {DiscoverySchedule.MIN_INTERVAL_MINUTES} and {DiscoverySchedule.MAX_INTERVAL_MINUTES} minutes."
            )
        return value

    def validate_enabled_sources(self, value):
        if not isinstance(value, list):
            raise serializers.ValidationError("enabled_sources must be a list of source keys.")
        cleaned = []
        for item in value:
            key = str(item or "").strip()
            if key not in CONNECTOR_REGISTRY:
                raise serializers.ValidationError(f"Unsupported discovery source '{key}'.")
            if key not in cleaned:
                cleaned.append(key)
        return cleaned

    def validate_source_configs(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("source_configs must be a JSON object.")
        reject_forbidden_secret_keys(value)

        allowed_sources = {"company_portal"}
        unknown = set(value.keys()) - allowed_sources
        if unknown:
            raise serializers.ValidationError(f"Unsupported source configuration keys: {', '.join(sorted(unknown))}")

        cleaned: dict = {}
        if "company_portal" in value:
            cfg = value["company_portal"]
            if not isinstance(cfg, dict):
                raise serializers.ValidationError("company_portal configuration must be an object.")
            raw_urls = cfg.get("urls", [])
            if not isinstance(raw_urls, list):
                raise serializers.ValidationError("company_portal.urls must be a list of HTTPS URLs.")
            try:
                cleaned["company_portal"] = {"urls": validate_company_urls(raw_urls)}
            except UnsafeURLError as exc:
                raise serializers.ValidationError({"company_portal": str(exc)}) from exc
        return cleaned


class DiscoveryRunTriggerSerializer(serializers.Serializer):
    sources = serializers.ListField(
        child=serializers.CharField(max_length=32),
        required=False,
        allow_empty=False,
    )

    def validate_sources(self, value: list[str]) -> list[str]:
        cleaned = []
        for raw in value:
            key = raw.strip()
            if key not in CONNECTOR_REGISTRY:
                raise serializers.ValidationError(f"Unsupported discovery source '{key}'.")
            if key not in cleaned:
                cleaned.append(key)
        return cleaned


class DiscoverySourceResultSerializer(serializers.ModelSerializer):
    class Meta:
        model = DiscoverySourceResult
        fields = (
            "id",
            "source",
            "status",
            "pages_fetched",
            "retrieved_count",
            "new_count",
            "updated_count",
            "duplicate_count",
            "skipped_count",
            "missing_description_count",
            "error_code",
            "error_message",
            "started_at",
            "completed_at",
        )
        read_only_fields = fields


class DiscoveryRunSerializer(serializers.ModelSerializer):
    source_results = DiscoverySourceResultSerializer(many=True, read_only=True)

    class Meta:
        model = DiscoveryRun
        fields = (
            "id",
            "trigger_type",
            "status",
            "sources_requested",
            "total_retrieved",
            "new_jobs_count",
            "updated_jobs_count",
            "duplicate_listings_count",
            "skipped_count",
            "missing_description_count",
            "error_message",
            "started_at",
            "completed_at",
            "created_at",
            "source_results",
        )
        read_only_fields = fields


class JobSourceListingSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobSourceListing
        fields = (
            "id",
            "source",
            "external_id",
            "listing_url",
            "canonical_listing_url",
            "application_url",
            "raw_metadata",
            "published_at",
            "source_updated_at",
            "first_discovered_at",
            "last_seen_at",
        )
        read_only_fields = fields


class CanonicalJobListSerializer(serializers.ModelSerializer):
    discovered_sources = serializers.SerializerMethodField()
    analysis_id = serializers.UUIDField(read_only=True)
    analysis_status = serializers.SerializerMethodField()
    evaluation_summary = serializers.SerializerMethodField()
    preparation_summary = serializers.SerializerMethodField()

    class Meta:
        model = CanonicalJob
        fields = (
            "id",
            "title",
            "company_name",
            "description_status",
            "employment_type",
            "seniority",
            "experience_text",
            "salary_text",
            "salary_min",
            "salary_max",
            "salary_currency",
            "work_arrangement",
            "location",
            "industry",
            "primary_source",
            "discovered_sources",
            "canonical_url",
            "application_url",
            "destination_type",
            "destination_source",
            "destination_connector",
            "published_at",
            "first_discovered_at",
            "last_seen_at",
            "analysis_id",
            "analysis_status",
            "evaluation_summary",
            "preparation_summary",
        )
        read_only_fields = fields

    def get_discovered_sources(self, obj: CanonicalJob) -> list[str]:
        return list(dict.fromkeys(listing.source for listing in obj.source_listings.all()))

    def get_analysis_status(self, obj: CanonicalJob) -> str | None:
        return obj.analysis.status if obj.analysis else None

    def get_preparation_summary(self, obj: CanonicalJob) -> dict | None:
        preps = list(obj.application_preparations.all())
        if not preps:
            return None
        prep = preps[0]
        return {
            "id": str(prep.id),
            "status": prep.status,
            "selected_resume_title": prep.selected_resume.title if prep.selected_resume else None,
            "use_tailored_resume": prep.use_tailored_resume,
            "portal_resume_status": prep.portal_resume_status,
            "missing_count": len(prep.missing_items or []),
            "conflicts_count": len(prep.conflicts or []),
            "approvals_count": len(prep.required_approvals or []),
            "blockers_count": len(prep.blockers or []),
            "prepared_at": prep.prepared_at.isoformat() if prep.prepared_at else None,
        }

    def get_evaluation_summary(self, obj: CanonicalJob) -> dict | None:
        evals = list(obj.evaluations.all())
        if not evals:
            return None
        ev = evals[0]
        base_state = self.context.get("eval_base_state")
        state = compute_evaluation_input_state(ev.user, obj, base_state=base_state)
        stale_reasons = get_stale_reasons(ev, state)
        stale = ev.status == JobEvaluation.STATUS_STALE or bool(stale_reasons)
        effective_status = JobEvaluation.STATUS_STALE if stale else ev.status
        return {
            "id": str(ev.id),
            "status": ev.status,
            "effective_status": effective_status,
            "is_stale": stale,
            "stale_reasons": stale_reasons,
            "eligibility_status": ev.eligibility_status,
            "suitability_score": float(ev.suitability_score) if ev.suitability_score is not None else None,
            "completeness_pct": float(ev.completeness_pct),
            "is_provisional": ev.is_provisional,
            "priority_category": ev.priority_category,
            "priority_score": float(ev.priority_score) if ev.priority_score is not None else None,
            "evaluated_at": ev.evaluated_at.isoformat() if ev.evaluated_at else None,
        }


class JobEvaluationRequestSerializer(serializers.Serializer):
    refresh = serializers.BooleanField(required=False, default=False)


class JobEvaluationListSerializer(serializers.ModelSerializer):
    job_title = serializers.CharField(source="canonical_job.title", read_only=True)
    company_name = serializers.CharField(source="canonical_job.company_name", read_only=True)
    primary_source = serializers.CharField(source="canonical_job.primary_source", read_only=True)
    is_stale = serializers.SerializerMethodField()
    effective_status = serializers.SerializerMethodField()
    stale_reasons = serializers.SerializerMethodField()

    class Meta:
        model = JobEvaluation
        fields = (
            "id",
            "canonical_job_id",
            "job_title",
            "company_name",
            "primary_source",
            "status",
            "effective_status",
            "is_stale",
            "stale_reasons",
            "error_message",
            "eligibility_status",
            "eligibility_summary",
            "suitability_score",
            "earned_points",
            "evaluated_weight",
            "unknown_weight",
            "completeness_pct",
            "is_provisional",
            "priority_category",
            "priority_score",
            "evaluation_version",
            "scoring_config_version",
            "ai_used",
            "evaluated_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def _stale_reasons(self, obj: JobEvaluation) -> list[str]:
        cached = getattr(obj, "_cached_stale_reasons", None)
        if cached is not None:
            return cached
        base_state = self.context.get("eval_base_state")
        state = compute_evaluation_input_state(obj.user, obj.canonical_job, base_state=base_state)
        reasons = get_stale_reasons(obj, state)
        obj._cached_stale_reasons = reasons
        return reasons

    def get_stale_reasons(self, obj: JobEvaluation) -> list[str]:
        return self._stale_reasons(obj)

    def get_is_stale(self, obj: JobEvaluation) -> bool:
        return obj.status == JobEvaluation.STATUS_STALE or bool(self._stale_reasons(obj))

    def get_effective_status(self, obj: JobEvaluation) -> str:
        return JobEvaluation.STATUS_STALE if self.get_is_stale(obj) else obj.status


class JobEvaluationDetailSerializer(JobEvaluationListSerializer):
    class Meta(JobEvaluationListSerializer.Meta):
        fields = JobEvaluationListSerializer.Meta.fields + (
            "eligibility_checks",
            "factor_assessments",
            "strengths",
            "gaps",
            "missing_information",
            "clarification_needed",
            "priority_reasoning",
            "prompt_version",
            "ai_provider",
            "ai_model",
            "cache_hit",
            "evidence_warnings",
        )
        read_only_fields = fields


class CanonicalJobDetailSerializer(CanonicalJobListSerializer):
    source_listings = JobSourceListingSerializer(many=True, read_only=True)
    analysis_detail = JobDescriptionDetailSerializer(source="analysis", read_only=True)

    class Meta(CanonicalJobListSerializer.Meta):
        fields = CanonicalJobListSerializer.Meta.fields + (
            "description",
            "min_experience_years",
            "max_experience_years",
            "programming_languages",
            "frameworks",
            "databases",
            "tools",
            "required_skills",
            "preferred_skills",
            "education_requirements",
            "certifications",
            "source_updated_at",
            "application_deadline",
            "redirect_chain",
            "destination_verified_at",
            "source_listings",
            "analysis_detail",
        )
        read_only_fields = fields
