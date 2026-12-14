import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class JobDescriptionAnalysis(models.Model):
    SOURCE_PASTED = "pasted"
    SOURCE_CONNECTOR = "connector"
    SOURCE_CHOICES = [
        (SOURCE_PASTED, "Pasted Text"),
        (SOURCE_CONNECTOR, "Discovery Connector"),
    ]

    STATUS_PENDING = "pending"
    STATUS_PROCESSING = "processing"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="job_analyses")
    source_type = models.CharField(max_length=20, choices=SOURCE_CHOICES, default=SOURCE_PASTED)
    title_hint = models.CharField(max_length=160, blank=True)
    company_hint = models.CharField(max_length=160, blank=True)
    raw_description = models.TextField()
    description_hash = models.CharField(max_length=64, db_index=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_PENDING)
    error_message = models.CharField(max_length=255, blank=True)
    prompt_version = models.CharField(max_length=32, blank=True)
    ai_provider = models.CharField(max_length=32, blank=True)
    ai_model = models.CharField(max_length=80, blank=True)
    cache_hit = models.BooleanField(default=False)
    fallback_used = models.BooleanField(default=False)
    structured_data = models.JSONField(default=dict)
    analyzed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "description_hash"],
                name="uniq_job_analysis_user_hash",
            ),
        ]

    def __str__(self) -> str:
        label = self.title_hint or "Job Description"
        return f"{label} ({self.status})"


class CanonicalJob(models.Model):
    DESCRIPTION_AVAILABLE = "available"
    DESCRIPTION_MISSING = "missing"
    DESCRIPTION_STATUS_CHOICES = [
        (DESCRIPTION_AVAILABLE, "Available"),
        (DESCRIPTION_MISSING, "Missing"),
    ]

    EMPLOYMENT_CHOICES = [
        ("full_time", "Full-time"),
        ("part_time", "Part-time"),
        ("contract", "Contract"),
        ("internship", "Internship"),
        ("freelance", "Freelance"),
        ("other", "Other"),
        ("unknown", "Unknown"),
    ]

    SENIORITY_CHOICES = [
        ("fresher", "Fresher"),
        ("junior", "Junior"),
        ("mid", "Mid-level"),
        ("senior", "Senior"),
        ("lead", "Lead"),
        ("manager", "Manager"),
        ("unknown", "Unknown"),
    ]

    WORK_ARRANGEMENT_CHOICES = [
        ("remote", "Remote"),
        ("hybrid", "Hybrid"),
        ("onsite", "On-site"),
        ("unknown", "Unknown"),
    ]

    DEST_SAME_PORTAL = "same_portal"
    DEST_EMPLOYER_CAREER = "employer_career_page"
    DEST_EXTERNAL_ATS = "external_ats"
    DEST_EXTERNAL_UNKNOWN = "external_unknown"
    DEST_UNKNOWN = "unknown"
    DESTINATION_TYPE_CHOICES = [
        (DEST_SAME_PORTAL, "Same Portal"),
        (DEST_EMPLOYER_CAREER, "Employer Career Page"),
        (DEST_EXTERNAL_ATS, "External ATS"),
        (DEST_EXTERNAL_UNKNOWN, "External Link"),
        (DEST_UNKNOWN, "Unknown"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="discovered_jobs",
    )
    title = models.CharField(max_length=200)
    normalized_title = models.CharField(max_length=200, db_index=True)
    company_name = models.CharField(max_length=160, blank=True)
    normalized_company = models.CharField(max_length=160, blank=True, db_index=True)
    description = models.TextField(blank=True)
    description_status = models.CharField(
        max_length=16,
        choices=DESCRIPTION_STATUS_CHOICES,
        default=DESCRIPTION_MISSING,
    )
    description_hash = models.CharField(max_length=64, blank=True, db_index=True)
    employment_type = models.CharField(max_length=24, choices=EMPLOYMENT_CHOICES, default="unknown")
    seniority = models.CharField(max_length=24, choices=SENIORITY_CHOICES, default="unknown")
    experience_text = models.CharField(max_length=160, blank=True)
    min_experience_years = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    max_experience_years = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    salary_text = models.CharField(max_length=160, blank=True)
    salary_min = models.PositiveIntegerField(null=True, blank=True)
    salary_max = models.PositiveIntegerField(null=True, blank=True)
    salary_currency = models.CharField(max_length=8, blank=True)
    work_arrangement = models.CharField(max_length=20, choices=WORK_ARRANGEMENT_CHOICES, default="unknown")
    # Location acts purely as factual discovery/filter metadata and is never used for suitability scoring.
    location = models.CharField(max_length=160, blank=True)
    normalized_location = models.CharField(max_length=160, blank=True, db_index=True)
    industry = models.CharField(max_length=120, blank=True)

    programming_languages = models.JSONField(default=list, blank=True)
    frameworks = models.JSONField(default=list, blank=True)
    databases = models.JSONField(default=list, blank=True)
    tools = models.JSONField(default=list, blank=True)
    required_skills = models.JSONField(default=list, blank=True)
    preferred_skills = models.JSONField(default=list, blank=True)
    education_requirements = models.JSONField(default=list, blank=True)
    certifications = models.JSONField(default=list, blank=True)

    primary_source = models.CharField(max_length=32, db_index=True)
    canonical_url = models.URLField(max_length=500, blank=True)
    first_discovered_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(default=timezone.now)
    source_updated_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    application_deadline = models.DateTimeField(null=True, blank=True)

    # Application destination stored separately from discovery source without submitting anything.
    application_url = models.URLField(max_length=500, blank=True)
    destination_type = models.CharField(max_length=32, choices=DESTINATION_TYPE_CHOICES, default=DEST_UNKNOWN)
    destination_source = models.CharField(max_length=64, blank=True)
    destination_connector = models.CharField(max_length=32, blank=True)
    redirect_chain = models.JSONField(default=list, blank=True)
    destination_verified_at = models.DateTimeField(null=True, blank=True)

    dedup_fingerprint = models.CharField(max_length=64, blank=True, db_index=True)
    analysis = models.ForeignKey(
        JobDescriptionAnalysis,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="canonical_jobs",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_seen_at", "-created_at", "-id"]
        indexes = [
            models.Index(fields=["user", "dedup_fingerprint"], name="cjob_user_fp_idx"),
            models.Index(fields=["user", "primary_source"], name="cjob_user_src_idx"),
            models.Index(fields=["user", "application_url"], name="cjob_user_app_url_idx"),
        ]

    def __str__(self) -> str:
        comp = f" @ {self.company_name}" if self.company_name else ""
        return f"{self.title}{comp} ({self.primary_source})"


class JobSourceListing(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="job_source_listings",
    )
    canonical_job = models.ForeignKey(
        CanonicalJob,
        on_delete=models.CASCADE,
        related_name="source_listings",
    )
    source = models.CharField(max_length=32, db_index=True)
    external_id = models.CharField(max_length=160, blank=True)
    listing_url = models.URLField(max_length=500)
    canonical_listing_url = models.URLField(max_length=500)
    application_url = models.URLField(max_length=500, blank=True)
    raw_metadata = models.JSONField(default=dict, blank=True)
    description_hash = models.CharField(max_length=64, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    source_updated_at = models.DateTimeField(null=True, blank=True)
    first_discovered_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-last_seen_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "source", "external_id"],
                condition=~Q(external_id=""),
                name="uniq_job_listing_user_src_ext_id",
            ),
            models.UniqueConstraint(
                fields=["user", "source", "canonical_listing_url"],
                condition=~Q(canonical_listing_url=""),
                name="uniq_job_listing_user_src_url",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.source}:{self.external_id or self.canonical_listing_url}"


class DiscoverySchedule(models.Model):
    MIN_INTERVAL_MINUTES = 60
    MAX_INTERVAL_MINUTES = 10080

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="discovery_schedule",
    )
    is_enabled = models.BooleanField(default=False)
    interval_minutes = models.PositiveIntegerField(default=360)
    enabled_sources = models.JSONField(default=list, blank=True)
    source_configs = models.JSONField(default=dict, blank=True)
    run_ai_analysis = models.BooleanField(default=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    next_run_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        state = "enabled" if self.is_enabled else "paused"
        return f"DiscoverySchedule ({state}, {self.interval_minutes}m) - {self.user.email}"


class DiscoveryRun(models.Model):
    TRIGGER_MANUAL = "manual"
    TRIGGER_SCHEDULED = "scheduled"
    TRIGGER_CHOICES = [
        (TRIGGER_MANUAL, "Manual"),
        (TRIGGER_SCHEDULED, "Scheduled"),
    ]

    STATUS_PENDING = "pending"
    STATUS_RUNNING = "running"
    STATUS_COMPLETED = "completed"
    STATUS_PARTIAL = "partial"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_RUNNING, "Running"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_PARTIAL, "Partial"),
        (STATUS_FAILED, "Failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="discovery_runs",
    )
    trigger_type = models.CharField(max_length=16, choices=TRIGGER_CHOICES, default=TRIGGER_MANUAL)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_PENDING)
    sources_requested = models.JSONField(default=list)
    total_retrieved = models.PositiveIntegerField(default=0)
    new_jobs_count = models.PositiveIntegerField(default=0)
    updated_jobs_count = models.PositiveIntegerField(default=0)
    duplicate_listings_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    missing_description_count = models.PositiveIntegerField(default=0)
    error_message = models.CharField(max_length=255, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"DiscoveryRun {self.id} ({self.status})"


class DiscoverySourceResult(models.Model):
    STATUS_PENDING = "pending"
    STATUS_RUNNING = "running"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_SESSION_EXPIRED = "session_expired"
    STATUS_UNSUPPORTED = "unsupported"
    STATUS_SKIPPED = "skipped"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_RUNNING, "Running"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
        (STATUS_SESSION_EXPIRED, "Session Expired"),
        (STATUS_UNSUPPORTED, "Unsupported"),
        (STATUS_SKIPPED, "Skipped"),
    ]

    TERMINAL_STATUSES = {
        STATUS_COMPLETED,
        STATUS_FAILED,
        STATUS_SESSION_EXPIRED,
        STATUS_UNSUPPORTED,
        STATUS_SKIPPED,
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(DiscoveryRun, on_delete=models.CASCADE, related_name="source_results")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="discovery_source_results",
    )
    source = models.CharField(max_length=32)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_PENDING)
    pages_fetched = models.PositiveIntegerField(default=0)
    retrieved_count = models.PositiveIntegerField(default=0)
    new_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    duplicate_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    missing_description_count = models.PositiveIntegerField(default=0)
    error_code = models.CharField(max_length=64, blank=True)
    error_message = models.CharField(max_length=255, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["source", "id"]
        constraints = [
            models.UniqueConstraint(fields=["run", "source"], name="uniq_discovery_run_source"),
        ]

    def __str__(self) -> str:
        return f"{self.source} ({self.status})"


class JobEvaluation(models.Model):
    STATUS_PENDING = "pending"
    STATUS_PROCESSING = "processing"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_STALE = "stale"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
        (STATUS_STALE, "Stale"),
    ]

    ELIGIBILITY_ELIGIBLE = "eligible"
    ELIGIBILITY_INELIGIBLE = "ineligible"
    ELIGIBILITY_UNKNOWN = "unknown"
    ELIGIBILITY_CHOICES = [
        (ELIGIBILITY_ELIGIBLE, "Eligible"),
        (ELIGIBILITY_INELIGIBLE, "Ineligible"),
        (ELIGIBILITY_UNKNOWN, "Unknown"),
    ]

    PRIORITY_HIGH = "high"
    PRIORITY_MEDIUM = "medium"
    PRIORITY_LOW = "low"
    PRIORITY_NOT_ACTIONABLE = "not_actionable"
    PRIORITY_CHOICES = [
        (PRIORITY_HIGH, "High"),
        (PRIORITY_MEDIUM, "Medium"),
        (PRIORITY_LOW, "Low"),
        (PRIORITY_NOT_ACTIONABLE, "Not Actionable"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="job_evaluations",
    )
    canonical_job = models.ForeignKey(
        CanonicalJob,
        on_delete=models.CASCADE,
        related_name="evaluations",
    )
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_PENDING)
    error_message = models.CharField(max_length=255, blank=True)

    # Input & configuration version fingerprints for idempotent reuse & invalidation (location intentionally excluded).
    profile_hash = models.CharField(max_length=64, blank=True, db_index=True)
    preferences_hash = models.CharField(max_length=64, blank=True, db_index=True)
    job_content_hash = models.CharField(max_length=64, blank=True, db_index=True)
    resume_context_hash = models.CharField(max_length=64, blank=True)
    evaluation_version = models.CharField(max_length=32, default="eval-v1")
    scoring_config_version = models.CharField(max_length=32, default="score-v1")
    scoring_config_hash = models.CharField(max_length=64, blank=True, db_index=True)
    input_signature = models.CharField(max_length=64, blank=True, db_index=True)

    eligibility_status = models.CharField(
        max_length=16,
        choices=ELIGIBILITY_CHOICES,
        default=ELIGIBILITY_UNKNOWN,
        db_index=True,
    )
    eligibility_checks = models.JSONField(default=list, blank=True)
    eligibility_summary = models.TextField(blank=True)

    suitability_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    earned_points = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    evaluated_weight = models.PositiveSmallIntegerField(default=0)
    unknown_weight = models.PositiveSmallIntegerField(default=100)
    completeness_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    is_provisional = models.BooleanField(default=True)
    factor_assessments = models.JSONField(default=dict, blank=True)

    strengths = models.JSONField(default=list, blank=True)
    gaps = models.JSONField(default=list, blank=True)
    missing_information = models.JSONField(default=list, blank=True)
    clarification_needed = models.JSONField(default=list, blank=True)

    priority_category = models.CharField(
        max_length=24,
        choices=PRIORITY_CHOICES,
        default=PRIORITY_NOT_ACTIONABLE,
        db_index=True,
    )
    priority_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    priority_reasoning = models.JSONField(default=dict, blank=True)

    ai_used = models.BooleanField(default=False)
    prompt_version = models.CharField(max_length=32, blank=True)
    ai_provider = models.CharField(max_length=32, blank=True)
    ai_model = models.CharField(max_length=80, blank=True)
    cache_hit = models.BooleanField(default=False)
    evidence_warnings = models.JSONField(default=list, blank=True)

    evaluated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["user", "canonical_job"], name="uniq_job_evaluation_user_job"),
        ]
        indexes = [
            models.Index(fields=["user", "status"], name="jeval_user_status_idx"),
            models.Index(fields=["user", "eligibility_status"], name="jeval_user_elig_idx"),
            models.Index(fields=["user", "priority_category"], name="jeval_user_prio_idx"),
            models.Index(fields=["user", "-suitability_score"], name="jeval_user_score_idx"),
        ]

    def __str__(self) -> str:
        return f"Evaluation {self.canonical_job_id} ({self.eligibility_status}, {self.priority_category})"
