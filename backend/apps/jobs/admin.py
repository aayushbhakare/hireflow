from django.contrib import admin

from .models import (
    ApplicationAnswer,
    ApplicationFieldMapping,
    ApplicationPreparation,
    CanonicalJob,
    DiscoveryRun,
    DiscoverySchedule,
    DiscoverySourceResult,
    JobDescriptionAnalysis,
    JobEvaluation,
    JobSourceListing,
    ResumeRecommendation,
    TailoredResume,
)


@admin.register(JobDescriptionAnalysis)
class JobDescriptionAnalysisAdmin(admin.ModelAdmin):
    list_display = ("title_hint", "company_hint", "user", "source_type", "status", "ai_provider", "created_at")
    list_filter = ("status", "source_type", "ai_provider")
    search_fields = ("title_hint", "company_hint", "user__email", "description_hash")
    readonly_fields = ("description_hash", "prompt_version", "ai_provider", "ai_model", "analyzed_at", "created_at", "updated_at")


@admin.register(CanonicalJob)
class CanonicalJobAdmin(admin.ModelAdmin):
    list_display = ("title", "company_name", "primary_source", "destination_type", "work_arrangement", "last_seen_at")
    list_filter = ("primary_source", "destination_type", "work_arrangement", "description_status")
    search_fields = ("title", "company_name", "location", "user__email")
    readonly_fields = ("dedup_fingerprint", "description_hash", "first_discovered_at", "created_at", "updated_at")


@admin.register(JobSourceListing)
class JobSourceListingAdmin(admin.ModelAdmin):
    list_display = ("source", "external_id", "canonical_job", "last_seen_at")
    list_filter = ("source",)
    search_fields = ("external_id", "listing_url", "canonical_job__title")


@admin.register(DiscoverySchedule)
class DiscoveryScheduleAdmin(admin.ModelAdmin):
    list_display = ("user", "is_enabled", "interval_minutes", "last_success_at", "next_run_at")
    list_filter = ("is_enabled",)


@admin.register(DiscoveryRun)
class DiscoveryRunAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "trigger_type", "status", "total_retrieved", "new_jobs_count", "created_at")
    list_filter = ("trigger_type", "status")


@admin.register(DiscoverySourceResult)
class DiscoverySourceResultAdmin(admin.ModelAdmin):
    list_display = ("run", "source", "status", "retrieved_count", "new_count", "duplicate_count")
    list_filter = ("source", "status")


@admin.register(JobEvaluation)
class JobEvaluationAdmin(admin.ModelAdmin):
    list_display = (
        "canonical_job",
        "user",
        "status",
        "eligibility_status",
        "suitability_score",
        "priority_category",
        "is_provisional",
        "evaluated_at",
    )
    list_filter = ("status", "eligibility_status", "priority_category", "is_provisional")
    search_fields = ("canonical_job__title", "canonical_job__company_name", "user__email")
    readonly_fields = (
        "profile_hash",
        "preferences_hash",
        "job_content_hash",
        "resume_context_hash",
        "scoring_config_hash",
        "input_signature",
        "evaluated_at",
        "created_at",
        "updated_at",
    )


@admin.register(ResumeRecommendation)
class ResumeRecommendationAdmin(admin.ModelAdmin):
    list_display = ("canonical_job", "user", "status", "outcome", "recommended_resume", "fit_score", "has_unverified_warnings")
    list_filter = ("status", "outcome", "has_unverified_warnings")
    search_fields = ("canonical_job__title", "user__email")
    readonly_fields = ("input_signature", "evaluated_at", "created_at", "updated_at")


@admin.register(TailoredResume)
class TailoredResumeAdmin(admin.ModelAdmin):
    list_display = ("canonical_job", "user", "version_number", "status", "is_approved", "source_resume", "created_at")
    list_filter = ("status", "is_approved")
    search_fields = ("canonical_job__title", "user__email", "proposed_title")
    readonly_fields = ("content_hash", "approved_content_hash", "approved_at", "rejected_at", "created_at", "updated_at")


@admin.register(ApplicationPreparation)
class ApplicationPreparationAdmin(admin.ModelAdmin):
    list_display = ("canonical_job", "user", "status", "selected_resume", "use_tailored_resume", "portal_resume_status", "prepared_at")
    list_filter = ("status", "use_tailored_resume", "portal_resume_status")
    search_fields = ("canonical_job__title", "user__email")
    readonly_fields = ("input_signature", "prepared_at", "created_at", "updated_at")


@admin.register(ApplicationFieldMapping)
class ApplicationFieldMappingAdmin(admin.ModelAdmin):
    list_display = ("preparation", "field_key", "source_type", "verification_status", "is_required", "is_approved")
    list_filter = ("verification_status", "source_type", "is_sensitive", "is_approved")
    search_fields = ("field_key", "field_label")


@admin.register(ApplicationAnswer)
class ApplicationAnswerAdmin(admin.ModelAdmin):
    list_display = ("preparation", "question_key", "question_category", "status", "is_sensitive", "is_approved")
    list_filter = ("status", "question_category", "is_sensitive", "is_approved")
    search_fields = ("question_key", "question_text")
