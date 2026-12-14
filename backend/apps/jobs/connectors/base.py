from dataclasses import dataclass, field
from datetime import datetime, timezone as dt_timezone
from typing import Any

from django.utils import timezone


def parse_connector_datetime(raw: Any) -> datetime | None:
    if not raw:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        try:
            ts = float(raw) / 1000.0 if raw > 10_000_000_000 else float(raw)
            return datetime.fromtimestamp(ts, tz=dt_timezone.utc)
        except (OSError, ValueError, OverflowError):
            return None
    try:
        parsed = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if timezone.is_naive(parsed):
        return timezone.make_aware(parsed, dt_timezone.utc)
    return parsed


class ConnectorError(Exception):
    def __init__(self, message: str, *, code: str = "connector_error", retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class SessionExpiredError(ConnectorError):
    def __init__(self, message: str = "Portal session expired. Reconnect required."):
        super().__init__(message, code="session_expired", retryable=False)


class AuthenticationRequiredError(ConnectorError):
    def __init__(self, message: str = "Portal connection or login session is required."):
        super().__init__(message, code="auth_required", retryable=False)


class AntiBotBlockedError(ConnectorError):
    def __init__(self, message: str = "Portal presented anti-bot or CAPTCHA verification. Stopping automated access."):
        super().__init__(message, code="anti_bot_blocked", retryable=False)


class RateLimitError(ConnectorError):
    def __init__(self, message: str = "Source rate limit reached. Retry later."):
        super().__init__(message, code="rate_limit", retryable=True)


class TemporarilyUnavailableError(ConnectorError):
    def __init__(self, message: str = "Source is temporarily unavailable.", *, code: str = "temporarily_unavailable"):
        super().__init__(message, code=code, retryable=True)


class UnsupportedConnectorError(ConnectorError):
    def __init__(self, message: str = "Automated discovery is not supported for this source."):
        super().__init__(message, code="unsupported", retryable=False)


@dataclass(frozen=True)
class ConnectorCapabilities:
    key: str
    name: str
    support_level: str  # "fully_supported" | "session_assisted" | "unsupported"
    automated_discovery: bool
    official_api: bool
    requires_auth: bool
    supports_pagination: bool
    supports_refresh: bool
    supports_custom_url: bool = False
    manual_fallback: bool = True
    limitations: str = ""
    website_url: str = ""


@dataclass
class RawDiscoveredJob:
    source: str
    external_id: str
    title: str
    listing_url: str
    company_name: str = ""
    description: str = ""
    employment_type: str = "unknown"
    seniority: str = "unknown"
    experience_text: str = ""
    salary_text: str = ""
    work_arrangement: str = "unknown"
    location: str = ""
    industry: str = ""
    skills: list[str] = field(default_factory=list)
    application_url: str = ""
    published_at: datetime | None = None
    source_updated_at: datetime | None = None
    application_deadline: datetime | None = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class DiscoveryPage:
    jobs: list[RawDiscoveredJob] = field(default_factory=list)
    page: int = 1
    next_cursor: str | None = None
    has_next: bool = False
    total_available: int | None = None
    warnings: list[str] = field(default_factory=list)


class BaseJobConnector:
    capabilities: ConnectorCapabilities

    @property
    def key(self) -> str:
        return self.capabilities.key

    @property
    def name(self) -> str:
        return self.capabilities.name

    def get_capabilities(self) -> dict[str, Any]:
        cap = self.capabilities
        return {
            "key": cap.key,
            "name": cap.name,
            "support_level": cap.support_level,
            "automated_discovery": cap.automated_discovery,
            "official_api": cap.official_api,
            "requires_auth": cap.requires_auth,
            "supports_pagination": cap.supports_pagination,
            "supports_refresh": cap.supports_refresh,
            "supports_custom_url": cap.supports_custom_url,
            "manual_fallback": cap.manual_fallback,
            "limitations": cap.limitations,
            "website_url": cap.website_url,
        }

    def validate_connection(self, user, *, connection=None, config: dict | None = None) -> tuple[str, str]:
        raise NotImplementedError

    def discover_jobs(
        self,
        criteria: dict[str, Any],
        *,
        connection=None,
        config: dict | None = None,
        page: int = 1,
        cursor: str | None = None,
    ) -> DiscoveryPage:
        raise NotImplementedError

    def get_job_details(
        self,
        external_id: str,
        listing_url: str,
        *,
        connection=None,
    ) -> RawDiscoveredJob:
        raise NotImplementedError

    def get_job_description(self, raw_job: RawDiscoveredJob, *, connection=None) -> str:
        return raw_job.description or ""

    @staticmethod
    def filter_jobs_by_criteria(jobs: list[RawDiscoveredJob], criteria: dict[str, Any]) -> tuple[list[RawDiscoveredJob], int]:
        excluded = {str(c).strip().lower() for c in criteria.get("excluded_companies") or [] if str(c).strip()}
        pref_locations = [str(loc).strip().lower() for loc in criteria.get("preferred_locations") or [] if str(loc).strip()]
        pref_work_modes = {str(m).strip().lower() for m in criteria.get("work_modes") or [] if str(m).strip()}
        pref_emp_types = {str(e).strip().lower() for e in criteria.get("employment_types") or [] if str(e).strip()}

        kept: list[RawDiscoveredJob] = []
        skipped = 0
        for job in jobs:
            comp_norm = (job.company_name or "").strip().lower()
            if comp_norm and any(ex in comp_norm for ex in excluded):
                skipped += 1
                continue

            if pref_work_modes and job.work_arrangement in {"remote", "hybrid", "onsite"}:
                if job.work_arrangement not in pref_work_modes:
                    skipped += 1
                    continue

            if pref_emp_types and job.employment_type not in {"unknown", ""} and job.employment_type not in pref_emp_types:
                skipped += 1
                continue

            # Location acts strictly as an optional search filter; remote jobs stay visible if remote is allowed.
            if pref_locations and job.location and job.work_arrangement != "remote":
                loc_low = job.location.lower()
                if not any(pref in loc_low or "anywhere" in loc_low or "worldwide" in loc_low for pref in pref_locations):
                    skipped += 1
                    continue

            kept.append(job)
        return kept, skipped
