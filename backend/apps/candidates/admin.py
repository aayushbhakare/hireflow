from django.contrib import admin

from .models import CandidateProfile


@admin.register(CandidateProfile)
class CandidateProfileAdmin(admin.ModelAdmin):
    list_display = ("full_name", "user", "city", "country", "source", "is_verified", "updated_at")
    search_fields = ("full_name", "user__email", "city", "country")
