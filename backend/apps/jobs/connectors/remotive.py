import json
from typing import Any
import urllib.parse

from django.core.cache import cache

from ..network import SafeFetchError, UnsafeURLError, safe_fetch_url
from .base import (
    BaseJobConnector,
    ConnectorCapabilities,
    ConnectorError,
    DiscoveryPage,
    RateLimitError,
    RawDiscoveredJob,
    TemporarilyUnavailableError,
    parse_connector_datetime,
)

REMOTIVE_API_URL = "https://remotive.com/api/remote-jobs"
REMOTIVE_RATE_WINDOW_SECONDS = 35
REMOTIVE_MAX_LIMIT = 25


class RemotiveConnector(BaseJobConnector):
    capabilities = ConnectorCapabilities(
        key="remotive",
        name="Remotive Remote Jobs",
        support_level="fully_supported",
        automated_discovery=True,
        official_api=True,
        requires_auth=False,
        supports_pagination=True,
        supports_refresh=True,
        supports_custom_url=False,
        manual_fallback=True,
        website_url="https://remotive.com",
        limitations=(
            "Public remote-only API capped cleanly at 2 requests/minute; "
            "listings carry a ~24h upstream delay and preserve Remotive attribution URLs."
        ),
    )

    def validate_connection(self, user, *, connection=None, config: dict | None = None) -> tuple[str, str]:
        return "connected", "Public Remotive API ready (no login credentials required)."

    def _build_query_params(self, criteria: dict[str, Any], *, page: int) -> dict[str, str]:
        params: dict[str, str] = {"limit": str(REMOTIVE_MAX_LIMIT)}
        terms = [str(r).strip() for r in (criteria.get("target_roles") or []) if str(r).strip()]
        if not terms:
            terms = [str(s).strip() for s in (criteria.get("skills") or []) if str(s).strip()]
        if terms:
            params["search"] = terms[0][:80]
        if criteria.get("company_name"):
            params["company_name"] = str(criteria["company_name"])[:80]
        return params

    def _to_raw_job(self, item: dict[str, Any]) -> RawDiscoveredJob:
        pub_dt = parse_connector_datetime(item.get("publication_date"))
        url = str(item.get("url") or "").strip()
        return RawDiscoveredJob(
            source=self.key,
            external_id=str(item.get("id") or ""),
            title=str(item.get("title") or "").strip(),
            listing_url=url,
            company_name=str(item.get("company_name") or "").strip(),
            description=str(item.get("description") or ""),
            employment_type=str(item.get("job_type") or "unknown"),
            work_arrangement="remote",
            location=str(item.get("candidate_required_location") or "").strip(),
            salary_text=str(item.get("salary") or "").strip(),
            industry=str(item.get("category") or "").strip(),
            skills=list(item.get("tags") or []),
            application_url=url,
            published_at=pub_dt,
            raw_metadata={
                "category": str(item.get("category") or ""),
                "candidate_required_location": str(item.get("candidate_required_location") or ""),
                "attribution": "Remotive",
            },
        )

    def discover_jobs(
        self,
        criteria: dict[str, Any],
        *,
        connection=None,
        config: dict | None = None,
        page: int = 1,
        cursor: str | None = None,
    ) -> DiscoveryPage:
        rate_key = f"hireflow:remotive:cooldown:{criteria.get('user_id', 'anon')}"
        if not cache.add(rate_key, "1", timeout=REMOTIVE_RATE_WINDOW_SECONDS):
            raise RateLimitError("Remotive API cooldown active (max 2 requests/minute). Please wait briefly.")

        params = self._build_query_params(criteria, page=page)
        url = f"{REMOTIVE_API_URL}?{urllib.parse.urlencode(params)}"
        try:
            resp = safe_fetch_url(url)
            payload = json.loads(resp.body.decode("utf-8"))
        except SafeFetchError as exc:
            if exc.category == "rate_limit":
                raise RateLimitError("Remotive upstream rate limit exceeded.") from exc
            raise TemporarilyUnavailableError(str(exc), code=exc.category) from exc
        except (UnsafeURLError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConnectorError("Invalid response payload from Remotive API.", code="invalid_payload") from exc

        raw_items = payload.get("jobs") or []
        raw_jobs = [self._to_raw_job(item) for item in raw_items if isinstance(item, dict) and item.get("url")]

        # Client-side soft match filter when user supplied multiple roles/skills in criteria
        terms = [str(r).strip().lower() for r in (criteria.get("target_roles") or []) if str(r).strip()]
        if len(terms) > 1:
            matching = []
            for job in raw_jobs:
                hay = f"{job.title} {job.description}".lower()
                if any(t in hay for t in terms):
                    matching.append(job)
            if matching:
                raw_jobs = matching

        return DiscoveryPage(
            jobs=raw_jobs,
            page=page,
            has_next=False,
            total_available=len(raw_jobs),
        )

    def get_job_details(self, external_id: str, listing_url: str, *, connection=None) -> RawDiscoveredJob:
        # Remotive public API offers search by slug/title or returns latest feed; fetch using search keywords from URL slug.
        slug_words = urllib.parse.urlsplit(listing_url).path.strip("/").split("/")[-1].replace("-", " ")
        query = " ".join(w for w in slug_words.split() if not w.isdigit())[:60]
        url = f"{REMOTIVE_API_URL}?{urllib.parse.urlencode({'search': query, 'limit': '25'})}" if query else REMOTIVE_API_URL
        try:
            resp = safe_fetch_url(url)
            payload = json.loads(resp.body.decode("utf-8"))
        except SafeFetchError as exc:
            raise TemporarilyUnavailableError(str(exc), code=exc.category) from exc
        except (UnsafeURLError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConnectorError("Unable to parse Remotive job detail response.", code="invalid_payload") from exc

        for item in payload.get("jobs") or []:
            if str(item.get("id") or "") == str(external_id) or str(item.get("url") or "") == listing_url:
                return self._to_raw_job(item)
        raise ConnectorError("Job listing is no longer available on Remotive.", code="listing_not_found")
