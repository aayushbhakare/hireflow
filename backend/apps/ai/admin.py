from django.contrib import admin

from .models import AICacheEntry, AIUsageRecord


@admin.register(AIUsageRecord)
class AIUsageRecordAdmin(admin.ModelAdmin):
    list_display = ("task_type", "prompt_version", "provider", "status", "cache_hit", "fallback_used", "total_tokens", "created_at")
    list_filter = ("status", "provider", "cache_hit", "fallback_used")
    search_fields = ("task_type", "model_id", "request_hash")


@admin.register(AICacheEntry)
class AICacheEntryAdmin(admin.ModelAdmin):
    list_display = ("cache_key", "provider", "model_id", "prompt_version", "expires_at", "created_at")
    list_filter = ("provider",)
    exclude = ("response_data",)
