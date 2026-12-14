from django.contrib import admin

from .models import PortalConnection, PortalResumeState


@admin.register(PortalConnection)
class PortalConnectionAdmin(admin.ModelAdmin):
    list_display = ("portal", "user", "status", "last_checked_at", "last_verified_at", "updated_at")
    list_filter = ("portal", "status")
    search_fields = ("user__email", "custom_label")
    exclude = ("encrypted_session_data",)
    readonly_fields = ("last_checked_at", "last_verified_at", "session_expires_at", "created_at", "updated_at")


@admin.register(PortalResumeState)
class PortalResumeStateAdmin(admin.ModelAdmin):
    list_display = (
        "connection",
        "status",
        "source_method",
        "detected_resume_name",
        "user_confirmed",
        "last_inspected_at",
    )
    list_filter = ("status", "source_method", "user_confirmed")
    search_fields = ("connection__portal", "connection__user__email", "detected_resume_name")
    readonly_fields = ("user_confirmed_at", "last_inspected_at", "created_at", "updated_at")
