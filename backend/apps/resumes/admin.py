from django.contrib import admin

from .models import Resume, ResumeIntelligence


@admin.register(Resume)
class ResumeAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "file_format", "processing_status", "is_preferred", "uploaded_at")
    list_filter = ("file_format", "processing_status", "is_preferred")
    search_fields = ("title", "original_filename", "user__email")
    readonly_fields = ("storage_backend", "storage_key", "uploaded_at", "parsed_at", "updated_at")


@admin.register(ResumeIntelligence)
class ResumeIntelligenceAdmin(admin.ModelAdmin):
    list_display = ("resume", "status", "ai_provider", "ai_model", "cache_hit", "analyzed_at", "updated_at")
    list_filter = ("status", "ai_provider", "cache_hit")
    search_fields = ("resume__title", "resume__user__email", "content_hash")
    readonly_fields = ("content_hash", "prompt_version", "ai_provider", "ai_model", "analyzed_at", "created_at", "updated_at")
