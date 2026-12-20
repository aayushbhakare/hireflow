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


class ResumeRecommendation(models.Model):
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

    OUTCOME_RECOMMENDED = "recommended"
    OUTCOME_NO_SUITABLE = "no_suitable_resume"

    OUTCOME_CHOICES = [
        (OUTCOME_RECOMMENDED, "Recommended resume selected"),
        (OUTCOME_NO_SUITABLE, "No suitable resume available"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="resume_recommendations",
    )
    canonical_job = models.ForeignKey(
        CanonicalJob,
        on_delete=models.CASCADE,
        related_name="resume_recommendations",
    )
    recommended_resume = models.ForeignKey(
        "resumes.Resume",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="job_recommendations",
    )
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_PENDING)
    outcome = models.CharField(max_length=32, choices=OUTCOME_CHOICES, default=OUTCOME_NO_SUITABLE)
    fit_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    recommendation_explanation = models.TextField(blank=True)
    factor_scores = models.JSONField(default=dict, blank=True)
    strengths = models.JSONField(default=list, blank=True)
    gaps = models.JSONField(default=list, blank=True)
    alternatives = models.JSONField(default=list, blank=True)
    has_unverified_warnings = models.BooleanField(default=False)
    unverified_warnings = models.JSONField(default=list, blank=True)
    error_message = models.CharField(max_length=255, blank=True)

    profile_hash = models.CharField(max_length=64, blank=True)
    resumes_hash = models.CharField(max_length=64, blank=True)
    job_content_hash = models.CharField(max_length=64, blank=True)
    evaluation_hash = models.CharField(max_length=64, blank=True)
    config_hash = models.CharField(max_length=64, blank=True)
    input_signature = models.CharField(max_length=64, blank=True, db_index=True)

    evaluated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["user", "canonical_job"], name="uniq_resume_rec_user_job"),
        ]
        indexes = [
            models.Index(fields=["user", "status"], name="rrec_user_status_idx"),
        ]

    def __str__(self) -> str:
        return f"ResumeRecommendation {self.canonical_job_id} ({self.outcome})"


class TailoredResume(models.Model):
    STATUS_PENDING = "pending"
    STATUS_PROCESSING = "processing"
    STATUS_PROPOSED = "proposed"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"
    STATUS_FAILED = "failed"
    STATUS_STALE = "stale"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_PROPOSED, "Proposed"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_REJECTED, "Rejected"),
        (STATUS_FAILED, "Failed"),
        (STATUS_STALE, "Stale"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tailored_resumes",
    )
    canonical_job = models.ForeignKey(
        CanonicalJob,
        on_delete=models.CASCADE,
        related_name="tailored_resumes",
    )
    source_resume = models.ForeignKey(
        "resumes.Resume",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tailored_versions",
    )
    version_number = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_PENDING)
    is_approved = models.BooleanField(default=False)
    content_hash = models.CharField(max_length=64, blank=True)
    approved_content_hash = models.CharField(max_length=64, blank=True)

    proposed_title = models.CharField(max_length=255, blank=True)
    proposed_sections = models.JSONField(default=dict, blank=True)
    proposed_plain_text = models.TextField(blank=True)
    changes_summary = models.JSONField(default=list, blank=True)
    clarifications_needed = models.JSONField(default=list, blank=True)
    rejected_reason = models.CharField(max_length=255, blank=True)

    ai_used = models.BooleanField(default=False)
    prompt_version = models.CharField(max_length=32, blank=True)
    ai_provider = models.CharField(max_length=32, blank=True)
    ai_model = models.CharField(max_length=80, blank=True)
    cache_hit = models.BooleanField(default=False)
    evidence_warnings = models.JSONField(default=list, blank=True)
    error_message = models.CharField(max_length=255, blank=True)

    storage_backend = models.CharField(max_length=24, blank=True)
    storage_key = models.CharField(max_length=255, blank=True)
    input_signature = models.CharField(max_length=64, blank=True, db_index=True)

    approved_at = models.DateTimeField(null=True, blank=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-version_number", "-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "canonical_job", "version_number"],
                name="uniq_tailored_resume_version",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "canonical_job", "status"], name="tres_user_job_status_idx"),
        ]

    def __str__(self) -> str:
        return f"TailoredResume v{self.version_number} for {self.canonical_job_id} ({self.status})"


class ApplicationPreparation(models.Model):
    STATUS_NOT_STARTED = "not_started"
    STATUS_PROCESSING = "processing"
    STATUS_NEEDS_USER_INPUT = "needs_user_input"
    STATUS_NEEDS_APPROVAL = "needs_approval"
    STATUS_READY = "ready"
    STATUS_BLOCKED = "blocked"
    STATUS_FAILED = "failed"
    STATUS_STALE = "stale"

    STATUS_CHOICES = [
        (STATUS_NOT_STARTED, "Not started"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_NEEDS_USER_INPUT, "Needs user input"),
        (STATUS_NEEDS_APPROVAL, "Needs approval"),
        (STATUS_READY, "Ready"),
        (STATUS_BLOCKED, "Blocked"),
        (STATUS_FAILED, "Failed"),
        (STATUS_STALE, "Stale"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="application_preparations",
    )
    canonical_job = models.ForeignKey(
        CanonicalJob,
        on_delete=models.CASCADE,
        related_name="application_preparations",
    )
    evaluation = models.ForeignKey(
        JobEvaluation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="preparations",
    )
    resume_recommendation = models.ForeignKey(
        ResumeRecommendation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="preparations",
    )
    selected_resume = models.ForeignKey(
        "resumes.Resume",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="selected_for_preparations",
    )
    tailored_resume = models.ForeignKey(
        TailoredResume,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="preparations",
    )
    use_tailored_resume = models.BooleanField(default=False)
    portal_connection = models.ForeignKey(
        "portals.PortalConnection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="application_preparations",
    )
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default=STATUS_NOT_STARTED)
    portal_resume_status = models.CharField(max_length=32, blank=True)
    portal_comparison = models.JSONField(default=dict, blank=True)

    missing_items = models.JSONField(default=list, blank=True)
    conflicts = models.JSONField(default=list, blank=True)
    required_approvals = models.JSONField(default=list, blank=True)
    blockers = models.JSONField(default=list, blank=True)
    readiness_checklist = models.JSONField(default=list, blank=True)
    error_message = models.CharField(max_length=255, blank=True)

    profile_hash = models.CharField(max_length=64, blank=True)
    preferences_hash = models.CharField(max_length=64, blank=True)
    resumes_hash = models.CharField(max_length=64, blank=True)
    job_content_hash = models.CharField(max_length=64, blank=True)
    evaluation_hash = models.CharField(max_length=64, blank=True)
    portal_state_hash = models.CharField(max_length=64, blank=True)
    input_signature = models.CharField(max_length=64, blank=True, db_index=True)

    prepared_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["user", "canonical_job"], name="uniq_app_prep_user_job"),
        ]
        indexes = [
            models.Index(fields=["user", "status"], name="aprep_user_status_idx"),
        ]

    def __str__(self) -> str:
        return f"ApplicationPreparation {self.canonical_job_id} ({self.status})"


class ApplicationFieldMapping(models.Model):
    SOURCE_CANDIDATE_PROFILE = "candidate_profile"
    SOURCE_EXTRACTION_CONFIRMED = "resume_extraction_confirmed"
    SOURCE_JOB_PREFERENCE = "job_preference"
    SOURCE_USER_OVERRIDE = "user_override"
    SOURCE_MISSING = "missing"
    SOURCE_CONFLICT = "conflict"

    SOURCE_CHOICES = [
        (SOURCE_CANDIDATE_PROFILE, "Verified Candidate Profile"),
        (SOURCE_EXTRACTION_CONFIRMED, "Confirmed Resume Extraction"),
        (SOURCE_JOB_PREFERENCE, "Job Preference"),
        (SOURCE_USER_OVERRIDE, "User Entry / Override"),
        (SOURCE_MISSING, "Missing"),
        (SOURCE_CONFLICT, "Conflicting Data"),
    ]

    VERIFICATION_VERIFIED = "verified"
    VERIFICATION_USER_CONFIRMED = "user_confirmed"
    VERIFICATION_UNVERIFIED = "unverified"
    VERIFICATION_MISSING = "missing"
    VERIFICATION_CONFLICTING = "conflicting"
    VERIFICATION_REQUIRES_APPROVAL = "requires_approval"

    VERIFICATION_CHOICES = [
        (VERIFICATION_VERIFIED, "Verified"),
        (VERIFICATION_USER_CONFIRMED, "User Confirmed"),
        (VERIFICATION_UNVERIFIED, "Unverified"),
        (VERIFICATION_MISSING, "Missing"),
        (VERIFICATION_CONFLICTING, "Conflicting"),
        (VERIFICATION_REQUIRES_APPROVAL, "Requires User Approval"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    preparation = models.ForeignKey(
        ApplicationPreparation,
        on_delete=models.CASCADE,
        related_name="field_mappings",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="application_field_mappings",
    )
    field_key = models.CharField(max_length=64)
    field_label = models.CharField(max_length=120)
    category = models.CharField(max_length=40, default="general")
    mapped_value = models.JSONField(default=dict, blank=True)
    display_value = models.TextField(blank=True)
    source_type = models.CharField(max_length=40, choices=SOURCE_CHOICES, default=SOURCE_MISSING)
    source_reference = models.CharField(max_length=160, blank=True)
    verification_status = models.CharField(
        max_length=32,
        choices=VERIFICATION_CHOICES,
        default=VERIFICATION_MISSING,
    )
    is_required = models.BooleanField(default=True)
    is_sensitive = models.BooleanField(default=False)
    requires_user_approval = models.BooleanField(default=False)
    is_approved = models.BooleanField(default=False)
    conflict_details = models.JSONField(default=dict, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    display_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["display_order", "field_key", "id"]
        constraints = [
            models.UniqueConstraint(fields=["preparation", "field_key"], name="uniq_prep_field_key"),
        ]

    def __str__(self) -> str:
        return f"{self.field_key} ({self.verification_status})"


class ApplicationAnswer(models.Model):
    STATUS_DRAFTED = "drafted"
    STATUS_NEEDS_CLARIFICATION = "needs_clarification"
    STATUS_REQUIRES_APPROVAL = "requires_approval"
    STATUS_APPROVED = "approved"
    STATUS_STALE = "stale"
    STATUS_FAILED = "failed"

    STATUS_CHOICES = [
        (STATUS_DRAFTED, "Drafted"),
        (STATUS_NEEDS_CLARIFICATION, "Needs clarification"),
        (STATUS_REQUIRES_APPROVAL, "Requires approval"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_STALE, "Stale"),
        (STATUS_FAILED, "Failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    preparation = models.ForeignKey(
        ApplicationPreparation,
        on_delete=models.CASCADE,
        related_name="answers",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="application_answers",
    )
    canonical_job = models.ForeignKey(
        CanonicalJob,
        on_delete=models.CASCADE,
        related_name="application_answers",
    )
    question_key = models.CharField(max_length=80)
    question_text = models.TextField()
    question_category = models.CharField(max_length=40, default="general")
    draft_answer = models.TextField(blank=True)
    edited_answer = models.TextField(blank=True)
    supporting_evidence = models.JSONField(default=list, blank=True)
    source_fields = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default=STATUS_DRAFTED)
    is_sensitive = models.BooleanField(default=False)
    requires_user_approval = models.BooleanField(default=False)
    is_approved = models.BooleanField(default=False)
    approved_text_hash = models.CharField(max_length=64, blank=True)
    clarification_prompt = models.TextField(blank=True)

    ai_used = models.BooleanField(default=False)
    prompt_version = models.CharField(max_length=32, blank=True)
    ai_provider = models.CharField(max_length=32, blank=True)
    ai_model = models.CharField(max_length=80, blank=True)
    evidence_warnings = models.JSONField(default=list, blank=True)
    display_order = models.PositiveIntegerField(default=0)
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["display_order", "created_at", "id"]
        constraints = [
            models.UniqueConstraint(fields=["preparation", "question_key"], name="uniq_prep_question_key"),
        ]

    @property
    def effective_answer(self) -> str:
        return (self.edited_answer or self.draft_answer or "").strip()

    def __str__(self) -> str:
        return f"Answer {self.question_key} ({self.status})"


class ApplicationExecution(models.Model):
    """Temporary, self-expiring execution and verification state for one prepared application.

    Intentionally does NOT record long-term application history or post-submission hiring stages.
    """

    STATUS_AWAITING_AUTHORIZATION = "awaiting_authorization"
    STATUS_PENDING_APPROVAL = "pending_approval"
    STATUS_QUEUED = "queued"
    STATUS_EXECUTING = "executing"
    STATUS_CONFIRMED = "confirmed"
    STATUS_FAILED = "failed"
    STATUS_UNCERTAIN = "uncertain"
    STATUS_SKIPPED = "skipped"

    STATUS_CHOICES = [
        (STATUS_AWAITING_AUTHORIZATION, "Awaiting authorization"),
        (STATUS_PENDING_APPROVAL, "Pending approval / intervention"),
        (STATUS_QUEUED, "Queued"),
        (STATUS_EXECUTING, "Executing"),
        (STATUS_CONFIRMED, "Confirmed"),
        (STATUS_FAILED, "Failed"),
        (STATUS_UNCERTAIN, "Uncertain"),
        (STATUS_SKIPPED, "Skipped"),
    ]

    SUPPORT_SUPPORTED = "supported"
    SUPPORT_ASSISTED = "assisted"
    SUPPORT_UNSUPPORTED = "unsupported"
    SUPPORT_CHOICES = [
        (SUPPORT_SUPPORTED, "Supported"),
        (SUPPORT_ASSISTED, "Assisted / conditional"),
        (SUPPORT_UNSUPPORTED, "Unsupported"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="application_executions",
    )
    preparation = models.OneToOneField(
        ApplicationPreparation,
        on_delete=models.CASCADE,
        related_name="execution",
    )
    canonical_job = models.ForeignKey(
        CanonicalJob,
        on_delete=models.CASCADE,
        related_name="application_executions",
    )
    status = models.CharField(
        max_length=32,
        choices=STATUS_CHOICES,
        default=STATUS_AWAITING_AUTHORIZATION,
    )
    destination_connector = models.CharField(max_length=32, blank=True)
    destination_support = models.CharField(
        max_length=24,
        choices=SUPPORT_CHOICES,
        default=SUPPORT_UNSUPPORTED,
    )
    target_url = models.URLField(max_length=500, blank=True)

    prepared_payload_hash = models.CharField(max_length=64, blank=True)
    authorized_payload_hash = models.CharField(max_length=64, blank=True)
    is_authorized = models.BooleanField(default=False)
    authorized_at = models.DateTimeField(null=True, blank=True)
    sensitive_acknowledged = models.BooleanField(default=False)

    execution_attempt_count = models.PositiveIntegerField(default=0)
    last_attempt_hash = models.CharField(max_length=64, blank=True)
    execution_stage = models.CharField(max_length=32, blank=True, default="")
    retry_blocked = models.BooleanField(default=False)

    intervention_reason = models.CharField(max_length=64, blank=True)
    intervention_details = models.JSONField(default=dict, blank=True)
    failure_category = models.CharField(max_length=64, blank=True)
    failure_message = models.CharField(max_length=255, blank=True)

    # Sanitized temporary confirmation signals only; never stores raw cookies, passwords, or HTML dumps.
    submission_evidence = models.JSONField(default=dict, blank=True)
    confirmation_reference = models.CharField(max_length=120, blank=True)

    started_at = models.DateTimeField(null=True, blank=True)
    executed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-created_at", "-id"]
        indexes = [
            models.Index(fields=["user", "status"], name="aexec_user_status_idx"),
        ]

    def __str__(self) -> str:
        return f"ApplicationExecution {self.canonical_job_id} ({self.status})"


def default_batch_allowed_priorities() -> list[str]:
    return ["high"]


def default_batch_allowed_destinations() -> list[str]:
    return ["greenhouse", "lever"]


class BatchAutomationRule(models.Model):
    """Per-user configurable thresholds, limits, and scheduling rules for two-stage batch runs."""

    ALLOWED_PRIORITY_VALUES = ("high", "medium", "low")
    SUPPORTED_DESTINATION_VALUES = ("greenhouse", "lever", "company_portal")
    MIN_INTERVAL_MINUTES = 60
    MAX_INTERVAL_MINUTES = 10080

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="batch_rule",
    )
    min_suitability_score = models.FloatField(default=60.0)
    allowed_priorities = models.JSONField(default=default_batch_allowed_priorities)
    max_applications_per_batch = models.PositiveIntegerField(default=10)
    max_applications_per_day = models.PositiveIntegerField(default=15)
    max_concurrent_executions = models.PositiveIntegerField(default=2)
    allowed_destinations = models.JSONField(default=default_batch_allowed_destinations)
    require_user_authorization = models.BooleanField(default=True)

    schedule_enabled = models.BooleanField(default=False)
    schedule_interval_minutes = models.PositiveIntegerField(default=1440)
    enabled_sources = models.JSONField(default=list)
    run_ai_evaluation = models.BooleanField(default=False)
    run_ai_answers = models.BooleanField(default=False)

    last_batch_at = models.DateTimeField(null=True, blank=True)
    next_batch_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"BatchAutomationRule ({self.user_id})"


class DailyBatchQuota(models.Model):
    """Ephemeral per-user daily submission counter without storing job or application history."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="daily_batch_quotas",
    )
    quota_date = models.DateField()
    attempts_count = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "quota_date"], name="unique_daily_batch_quota"),
        ]

    def __str__(self) -> str:
        return f"DailyBatchQuota {self.user_id} {self.quota_date}: {self.attempts_count}"


class ApplicationBatch(models.Model):
    """Temporary operational batch run spanning discovery, evaluation, and two-stage execution."""

    TRIGGER_MANUAL = "manual"
    TRIGGER_SCHEDULED = "scheduled"
    TRIGGER_CHOICES = [
        (TRIGGER_MANUAL, "Manual"),
        (TRIGGER_SCHEDULED, "Scheduled"),
    ]

    STATUS_PENDING = "pending"
    STATUS_DISCOVERING = "discovering"
    STATUS_EVALUATING = "evaluating"
    STATUS_EXECUTING_STAGE_1 = "executing_stage_1"
    STATUS_STAGE_2_READY = "stage_2_ready"
    STATUS_EXECUTING_STAGE_2 = "executing_stage_2"
    STATUS_COMPLETED = "completed"
    STATUS_PARTIAL = "partial"
    STATUS_FAILED = "failed"
    STATUS_CANCELLED = "cancelled"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_DISCOVERING, "Discovering"),
        (STATUS_EVALUATING, "Evaluating"),
        (STATUS_EXECUTING_STAGE_1, "Executing Stage 1"),
        (STATUS_STAGE_2_READY, "Stage 2 Decision Pending"),
        (STATUS_EXECUTING_STAGE_2, "Executing Stage 2"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_PARTIAL, "Completed with Warnings"),
        (STATUS_FAILED, "Failed"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    ACTIVE_STATUSES = {
        STATUS_PENDING,
        STATUS_DISCOVERING,
        STATUS_EVALUATING,
        STATUS_EXECUTING_STAGE_1,
        STATUS_EXECUTING_STAGE_2,
    }
    TERMINAL_STATUSES = {
        STATUS_COMPLETED,
        STATUS_PARTIAL,
        STATUS_FAILED,
        STATUS_CANCELLED,
    }

    DECISION_NONE = ""
    DECISION_APPLY_ALL = "apply_all"
    DECISION_APPLY_SELECTED = "apply_selected"
    DECISION_SKIP = "skip"
    DECISION_CHOICES = [
        (DECISION_NONE, "Undecided"),
        (DECISION_APPLY_ALL, "Apply to all remaining"),
        (DECISION_APPLY_SELECTED, "Apply to selected remaining"),
        (DECISION_SKIP, "Skip remaining"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="application_batches",
    )
    discovery_run = models.ForeignKey(
        DiscoveryRun,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="batches",
    )
    trigger_type = models.CharField(max_length=16, choices=TRIGGER_CHOICES, default=TRIGGER_MANUAL)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_PENDING)
    sources_requested = models.JSONField(default=list)
    rules_snapshot = models.JSONField(default=dict)

    total_listings_retrieved = models.PositiveIntegerField(default=0)
    duplicate_listings_count = models.PositiveIntegerField(default=0)
    stage_1_auto_authorized = models.BooleanField(default=False)

    stage_2_decision = models.CharField(max_length=24, choices=DECISION_CHOICES, blank=True, default=DECISION_NONE)
    stage_2_decided_at = models.DateTimeField(null=True, blank=True)

    cancel_requested = models.BooleanField(default=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    error_message = models.CharField(max_length=255, blank=True)

    started_at = models.DateTimeField(null=True, blank=True)
    stage_1_completed_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["user", "status"], name="abatch_user_status_idx"),
        ]

    def __str__(self) -> str:
        return f"ApplicationBatch {self.id} ({self.status})"


class ApplicationBatchItem(models.Model):
    """Temporary per-job state inside one ApplicationBatch, preventing double-counting across sources."""

    DISCOVERY_NEW = "new"
    DISCOVERY_UPDATED = "updated"
    DISCOVERY_DUPLICATE = "duplicate"
    DISCOVERY_OUTCOME_CHOICES = [
        (DISCOVERY_NEW, "New"),
        (DISCOVERY_UPDATED, "Updated"),
        (DISCOVERY_DUPLICATE, "Duplicate"),
    ]

    BUCKET_EXCLUDED = "excluded"
    BUCKET_STAGE_1 = "stage_1"
    BUCKET_REMAINING = "remaining"
    BUCKET_STAGE_2 = "stage_2"
    BUCKET_CHOICES = [
        (BUCKET_EXCLUDED, "Excluded"),
        (BUCKET_STAGE_1, "Stage 1"),
        (BUCKET_REMAINING, "Remaining"),
        (BUCKET_STAGE_2, "Stage 2"),
    ]

    STATE_DISCOVERED = "discovered"
    STATE_EVALUATED = "evaluated"
    STATE_EXCLUDED = "excluded"
    STATE_REMAINING = "remaining"
    STATE_PENDING_APPROVAL = "pending_approval"
    STATE_QUEUED = "queued"
    STATE_EXECUTING = "executing"
    STATE_CONFIRMED = "confirmed"
    STATE_FAILED = "failed"
    STATE_UNCERTAIN = "uncertain"
    STATE_SKIPPED = "skipped"

    STATE_CHOICES = [
        (STATE_DISCOVERED, "Discovered"),
        (STATE_EVALUATED, "Evaluated"),
        (STATE_EXCLUDED, "Excluded"),
        (STATE_REMAINING, "Remaining"),
        (STATE_PENDING_APPROVAL, "Pending approval"),
        (STATE_QUEUED, "Queued"),
        (STATE_EXECUTING, "Executing"),
        (STATE_CONFIRMED, "Confirmed"),
        (STATE_FAILED, "Failed"),
        (STATE_UNCERTAIN, "Uncertain"),
        (STATE_SKIPPED, "Skipped"),
    ]

    ACTIVE_ITEM_STATES = {STATE_QUEUED, STATE_EXECUTING}
    PROTECTED_ITEM_STATES = {STATE_QUEUED, STATE_EXECUTING, STATE_UNCERTAIN}

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(ApplicationBatch, on_delete=models.CASCADE, related_name="items")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="batch_items")
    canonical_job = models.ForeignKey(CanonicalJob, on_delete=models.CASCADE, related_name="batch_items")
    evaluation = models.ForeignKey(JobEvaluation, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    preparation = models.ForeignKey(
        ApplicationPreparation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    execution = models.ForeignKey(
        ApplicationExecution,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    discovery_outcome = models.CharField(
        max_length=16,
        choices=DISCOVERY_OUTCOME_CHOICES,
        default=DISCOVERY_NEW,
    )
    sightings_count = models.PositiveIntegerField(default=1)

    eligibility_status = models.CharField(max_length=16, default="unknown")
    suitability_score = models.FloatField(null=True, blank=True)
    priority_category = models.CharField(max_length=20, default="not_actionable")

    stage_bucket = models.CharField(max_length=16, choices=BUCKET_CHOICES, default=BUCKET_REMAINING)
    state = models.CharField(max_length=24, choices=STATE_CHOICES, default=STATE_DISCOVERED)
    skip_reason = models.CharField(max_length=64, blank=True, default="")
    skip_detail = models.CharField(max_length=255, blank=True, default="")
    confirmation_reference = models.CharField(max_length=120, blank=True, default="")
    execution_stage = models.CharField(max_length=32, blank=True, default="")
    retry_blocked = models.BooleanField(default=False)
    daily_quota_reserved = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["batch", "canonical_job"], name="unique_job_per_batch"),
        ]
        indexes = [
            models.Index(fields=["batch", "state"], name="abitem_batch_state_idx"),
        ]

    def __str__(self) -> str:
        return f"ApplicationBatchItem {self.canonical_job_id} ({self.state})"
