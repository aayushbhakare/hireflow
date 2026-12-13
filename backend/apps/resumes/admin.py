from django.contrib import admin

from .models import Resume


@admin.register(Resume)
class ResumeAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "file_format", "processing_status", "is_preferred", "uploaded_at")
    list_filter = ("file_format", "processing_status", "is_preferred")
    search_fields = ("title", "original_filename", "user__email")
    readonly_fields = ("storage_backend", "storage_key", "uploaded_at", "parsed_at", "updated_at")
