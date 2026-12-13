from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower


class VerifiedEntryModel(models.Model):
    SOURCE_USER = "user_provided"
    SOURCE_RESUME = "resume_extracted"
    SOURCE_CHOICES = [
        (SOURCE_USER, "User Provided"),
        (SOURCE_RESUME, "Resume Extracted"),
    ]

    source = models.CharField(max_length=24, choices=SOURCE_CHOICES, default=SOURCE_USER)
    is_verified = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class CandidateProfile(VerifiedEntryModel):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="candidate_profile",
    )
    full_name = models.CharField(max_length=150)
    headline = models.CharField(max_length=200, blank=True)
    summary = models.TextField(blank=True)
    phone = models.CharField(max_length=20, blank=True)
    contact_email = models.EmailField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=100, blank=True)
    linkedin_url = models.URLField(blank=True)
    github_url = models.URLField(blank=True)
    portfolio_url = models.URLField(blank=True)
    other_url = models.URLField(blank=True)

    def __str__(self) -> str:
        return f"{self.full_name} ({self.user.email})"


class Education(VerifiedEntryModel):
    profile = models.ForeignKey(CandidateProfile, on_delete=models.CASCADE, related_name="educations")
    institution = models.CharField(max_length=200)
    degree = models.CharField(max_length=150)
    field_of_study = models.CharField(max_length=150, blank=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    is_current = models.BooleanField(default=False)
    grade = models.CharField(max_length=50, blank=True)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["-is_current", "-start_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(is_current=False) | Q(end_date__isnull=True),
                name="edu_current_no_end_date",
            ),
            models.CheckConstraint(
                condition=Q(start_date__isnull=True) | Q(end_date__isnull=True) | Q(end_date__gte=F("start_date")),
                name="edu_end_gte_start",
            ),
        ]


class Skill(VerifiedEntryModel):
    CATEGORY_TECHNICAL = "technical"
    CATEGORY_NON_TECHNICAL = "non_technical"
    CATEGORY_CHOICES = [
        (CATEGORY_TECHNICAL, "Technical"),
        (CATEGORY_NON_TECHNICAL, "Non-Technical"),
    ]

    PROFICIENCY_CHOICES = [
        ("beginner", "Beginner"),
        ("intermediate", "Intermediate"),
        ("advanced", "Advanced"),
        ("expert", "Expert"),
    ]

    profile = models.ForeignKey(CandidateProfile, on_delete=models.CASCADE, related_name="skills")
    name = models.CharField(max_length=100)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default=CATEGORY_TECHNICAL)
    proficiency = models.CharField(max_length=20, choices=PROFICIENCY_CHOICES, blank=True)
    years_of_experience = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)

    class Meta:
        ordering = ["category", "name", "id"]
        constraints = [
            models.UniqueConstraint(Lower("name"), "profile", name="uniq_candidate_skill_lower"),
            models.CheckConstraint(
                condition=Q(years_of_experience__isnull=True)
                | (Q(years_of_experience__gte=0) & Q(years_of_experience__lte=60)),
                name="skill_years_range",
            ),
        ]


class WorkHistoryBase(VerifiedEntryModel):
    WORK_MODE_CHOICES = [
        ("onsite", "On-site"),
        ("remote", "Remote"),
        ("hybrid", "Hybrid"),
    ]

    company_name = models.CharField(max_length=200)
    role_title = models.CharField(max_length=150)
    location = models.CharField(max_length=150, blank=True)
    work_mode = models.CharField(max_length=20, choices=WORK_MODE_CHOICES, blank=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    is_current = models.BooleanField(default=False)
    description = models.TextField(blank=True)

    class Meta:
        abstract = True
        ordering = ["-is_current", "-start_date", "-id"]


class Experience(WorkHistoryBase):
    profile = models.ForeignKey(CandidateProfile, on_delete=models.CASCADE, related_name="experiences")

    class Meta(WorkHistoryBase.Meta):
        constraints = [
            models.CheckConstraint(
                condition=Q(is_current=False) | Q(end_date__isnull=True),
                name="exp_current_no_end_date",
            ),
            models.CheckConstraint(
                condition=Q(start_date__isnull=True) | Q(end_date__isnull=True) | Q(end_date__gte=F("start_date")),
                name="exp_end_gte_start",
            ),
        ]


class Internship(WorkHistoryBase):
    profile = models.ForeignKey(CandidateProfile, on_delete=models.CASCADE, related_name="internships")

    class Meta(WorkHistoryBase.Meta):
        constraints = [
            models.CheckConstraint(
                condition=Q(is_current=False) | Q(end_date__isnull=True),
                name="intern_current_no_end_date",
            ),
            models.CheckConstraint(
                condition=Q(start_date__isnull=True) | Q(end_date__isnull=True) | Q(end_date__gte=F("start_date")),
                name="intern_end_gte_start",
            ),
        ]


class Project(VerifiedEntryModel):
    profile = models.ForeignKey(CandidateProfile, on_delete=models.CASCADE, related_name="projects")
    title = models.CharField(max_length=200)
    role = models.CharField(max_length=150, blank=True)
    description = models.TextField(blank=True)
    tech_stack = models.JSONField(default=list, blank=True)
    project_url = models.URLField(blank=True)
    repo_url = models.URLField(blank=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    is_ongoing = models.BooleanField(default=False)

    class Meta:
        ordering = ["-is_ongoing", "-start_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(is_ongoing=False) | Q(end_date__isnull=True),
                name="proj_ongoing_no_end_date",
            ),
            models.CheckConstraint(
                condition=Q(start_date__isnull=True) | Q(end_date__isnull=True) | Q(end_date__gte=F("start_date")),
                name="proj_end_gte_start",
            ),
        ]


class Certification(VerifiedEntryModel):
    profile = models.ForeignKey(CandidateProfile, on_delete=models.CASCADE, related_name="certifications")
    name = models.CharField(max_length=200)
    issuing_organization = models.CharField(max_length=200)
    issue_date = models.DateField(null=True, blank=True)
    expiration_date = models.DateField(null=True, blank=True)
    does_not_expire = models.BooleanField(default=False)
    credential_id = models.CharField(max_length=150, blank=True)
    credential_url = models.URLField(blank=True)

    class Meta:
        ordering = ["-issue_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(does_not_expire=False) | Q(expiration_date__isnull=True),
                name="cert_no_expiry_no_date",
            ),
            models.CheckConstraint(
                condition=Q(issue_date__isnull=True)
                | Q(expiration_date__isnull=True)
                | Q(expiration_date__gte=F("issue_date")),
                name="cert_exp_gte_issue",
            ),
        ]


class Language(VerifiedEntryModel):
    PROFICIENCY_CHOICES = [
        ("basic", "Basic"),
        ("conversational", "Conversational"),
        ("fluent", "Fluent"),
        ("native", "Native"),
    ]

    profile = models.ForeignKey(CandidateProfile, on_delete=models.CASCADE, related_name="languages")
    name = models.CharField(max_length=80)
    proficiency = models.CharField(max_length=20, choices=PROFICIENCY_CHOICES, default="conversational")

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(Lower("name"), "profile", name="uniq_candidate_language_lower"),
        ]
