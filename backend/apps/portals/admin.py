from django.contrib import admin

from .models import PortalConnection


@admin.register(PortalConnection)
class PortalConnectionAdmin(admin.ModelAdmin):
    list_display = ("portal", "user", "status", "last_checked_at", "last_verified_at", "updated_at")
    list_filter = ("portal", "status")
    search_fields = ("user__email", "custom_label")
    exclude = ("encrypted_session_data",)
    readonly_fields = ("last_checked_at", "last_verified_at", "session_expires_at", "created_at", "updated_at")
