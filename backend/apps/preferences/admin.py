from django.contrib import admin

from .models import JobPreference


@admin.register(JobPreference)
class JobPreferenceAdmin(admin.ModelAdmin):
    list_display = ("user", "experience_level", "salary_currency", "salary_min", "salary_max", "is_active", "updated_at")
    list_filter = ("experience_level", "salary_currency", "is_active")
    search_fields = ("user__email",)
