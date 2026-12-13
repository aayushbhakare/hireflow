from django.conf import settings
from django.db import models
from django.db.models import F, Q


class JobPreference(models.Model):
    EXPERIENCE_FRESHER = "fresher"
    EXPERIENCE_JUNIOR = "junior"
    EXPERIENCE_MID = "mid"
    EXPERIENCE_SENIOR = "senior"
    EXPERIENCE_LEAD = "lead"
    EXPERIENCE_LEVEL_CHOICES = [
        (EXPERIENCE_FRESHER, "Fresher (0-1 yrs)"),
        (EXPERIENCE_JUNIOR, "Junior (1-3 yrs)"),
        (EXPERIENCE_MID, "Mid-level (3-6 yrs)"),
        (EXPERIENCE_SENIOR, "Senior (6-10 yrs)"),
        (EXPERIENCE_LEAD, "Lead / Staff (10+ yrs)"),
    ]

    EMPLOYMENT_TYPE_CHOICES = [
        ("full_time", "Full-time"),
        ("part_time", "Part-time"),
        ("contract", "Contract"),
        ("internship", "Internship"),
        ("freelance", "Freelance"),
    ]

    WORK_MODE_CHOICES = [
        ("remote", "Remote"),
        ("hybrid", "Hybrid"),
        ("onsite", "On-site"),
    ]

    CURRENCY_CHOICES = [
        ("INR", "INR"),
        ("USD", "USD"),
        ("EUR", "EUR"),
        ("GBP", "GBP"),
        ("SGD", "SGD"),
        ("AED", "AED"),
        ("CAD", "CAD"),
        ("AUD", "AUD"),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="job_preference",
    )
    target_roles = models.JSONField(default=list, blank=True)
    salary_min = models.PositiveIntegerField(null=True, blank=True)
    salary_max = models.PositiveIntegerField(null=True, blank=True)
    salary_currency = models.CharField(max_length=8, choices=CURRENCY_CHOICES, default="INR")
    experience_level = models.CharField(max_length=24, choices=EXPERIENCE_LEVEL_CHOICES, blank=True)
    min_experience_years = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    max_experience_years = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    employment_types = models.JSONField(default=list, blank=True)
    work_modes = models.JSONField(default=list, blank=True)
    # Location acts solely as a discovery/search filter and never influences suitability scoring.
    preferred_locations = models.JSONField(default=list, blank=True)
    preferred_industries = models.JSONField(default=list, blank=True)
    preferred_skills = models.JSONField(default=list, blank=True)
    excluded_companies = models.JSONField(default=list, blank=True)
    notice_period_days = models.PositiveSmallIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(salary_min__isnull=True) | Q(salary_max__isnull=True) | Q(salary_max__gte=F("salary_min")),
                name="pref_salary_max_gte_min",
            ),
            models.CheckConstraint(
                condition=Q(min_experience_years__isnull=True)
                | (Q(min_experience_years__gte=0) & Q(min_experience_years__lte=50)),
                name="pref_min_exp_range",
            ),
            models.CheckConstraint(
                condition=Q(max_experience_years__isnull=True)
                | (Q(max_experience_years__gte=0) & Q(max_experience_years__lte=50)),
                name="pref_max_exp_range",
            ),
            models.CheckConstraint(
                condition=Q(min_experience_years__isnull=True)
                | Q(max_experience_years__isnull=True)
                | Q(max_experience_years__gte=F("min_experience_years")),
                name="pref_exp_max_gte_min",
            ),
            models.CheckConstraint(
                condition=Q(notice_period_days__isnull=True) | Q(notice_period_days__lte=365),
                name="pref_notice_period_range",
            ),
        ]

    def __str__(self) -> str:
        return f"JobPreference for {self.user.email}"
