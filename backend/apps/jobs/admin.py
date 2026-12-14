from django.contrib import admin

from .models import JobDescriptionAnalysis


@admin.register(JobDescriptionAnalysis)
class JobDescriptionAnalysisAdmin(admin.ModelAdmin):
    list_display = ("title_hint", "company_hint", "user", "source_type", "status", "ai_provider", "created_at")
    list_filter = ("status", "source_type", "ai_provider")
    search_fields = ("title_hint", "company_hint", "user__email", "description_hash")
    readonly_fields = ("description_hash", "prompt_version", "ai_provider", "ai_model", "analyzed_at", "created_at", "updated_at")
