import json
from typing import Any
import urllib.parse

from django.utils import timezone

from apps.portals.crypto import PortalSessionSecurityError, decrypt_session_payload
from apps.portals.models import PortalConnection
from apps.portals.services import _session_expired

from ..network import SafeFetchError, UnsafeURLError, safe_fetch_url
from .base import (
    AntiBotBlockedError,
    AuthenticationRequiredError,
    BaseJobConnector,
    ConnectorCapabilities,
    ConnectorError,
    DiscoveryPage,
    RawDiscoveredJob,
    SessionExpiredError,
    TemporarilyUnavailableError,
    parse_connector_datetime,
)
from .company_portal import extract_jsonld_job_postings

NAUKRI_SEARCH_API = "https://www.naukri.com/jobapi/v3/search"
ANTIBOT_MARKERS = ("captcha", "cloudflare", "access denied", "verify you are human", "challenge-platform")


def _mark_connection_expired(connection: PortalConnection, message: str) -> None:
    if connection is None:
        return
    connection.status = PortalConnection.STATUS_EXPIRED
    connection.last_verified_at = None
    connection.last_checked_at = timezone.now()
    connection.status_message = message[:255]
    connection.save(update_fields=["status", "last_verified_at", "last_checked_at", "status_message", "updated_at"])


class NaukriConnector(BaseJobConnector):
    capabilities = ConnectorCapabilities(
        key="naukri",
        name="Naukri",
        support_level="session_assisted",
        automated_discovery=True,
        official_api=False,
        requires_auth=True,
        supports_pagination=True,
        supports_refresh=True,
        supports_custom_url=False,
        manual_fallback=True,
        website_url="https://www.naukri.com",
        limitations=(
            "Requires a valid, user-authorized encrypted browser session. "
            "No public API; live automated access may be restricted by WAF/OTP/CAPTCHA gates and stops safely without bypassing checks."
        ),
    )

    def _decrypt_valid_cookies(self, connection: PortalConnection | None) -> list[dict]:
        if connection is None or connection.status in {PortalConnection.STATUS_DISCONNECTED, PortalConnection.STATUS_NOT_CONNECTED}:
            raise AuthenticationRequiredError("Connect your Naukri session in Portals before running Naukri discovery.")
        if connection.status == PortalConnection.STATUS_EXPIRED:
            raise SessionExpiredError("Naukri session has expired. Reconnect before retrying.")
        if not connection.encrypted_session_data:
            raise AuthenticationRequiredError("No encrypted Naukri session data is stored. Complete browser login in Portals.")

        try:
            payload = decrypt_session_payload(connection.encrypted_session_data)
        except PortalSessionSecurityError as exc:
            _mark_connection_expired(connection, "Stored Naukri session could not be decrypted. Reconnect required.")
            raise SessionExpiredError("Stored Naukri session could not be decrypted. Reconnect required.") from exc

        if _session_expired(payload, connection.session_expires_at, timezone.now()):
            _mark_connection_expired(connection, "Naukri session expired during check. Reconnect required.")
            raise SessionExpiredError("Naukri session has expired. Reconnect required.")

        return list(payload.get("cookies") or [])

    def validate_connection(self, user, *, connection=None, config: dict | None = None) -> tuple[str, str]:
        try:
            self._decrypt_valid_cookies(connection)
        except AuthenticationRequiredError as exc:
            return "authentication_required", str(exc)
        except SessionExpiredError as exc:
            return "session_expired", str(exc)

        if connection.status == PortalConnection.STATUS_CONNECTED:
            return "connected", "Encrypted Naukri session present and valid."
        return "authentication_required", "Encrypted session saved; verify session status in Portals before automated runs."

    def _parse_naukri_payload(self, body_text: str) -> list[RawDiscoveredJob]:
        data = json.loads(body_text)
        items = data.get("jobDetails") or []
        jobs: list[RawDiscoveredJob] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rel_or_abs = str(item.get("jdURL") or "").strip()
            listing_url = urllib.parse.urljoin("https://www.naukri.com/", rel_or_abs) if rel_or_abs else ""
            if not listing_url:
                continue
            placeholders = {str(p.get("type") or "").lower(): str(p.get("label") or "") for p in (item.get("placeholders") or []) if isinstance(p, dict)}
            app_url = str(item.get("applyRedirectUrl") or item.get("staticUrl") or listing_url).strip()
            if app_url and not app_url.startswith("http"):
                app_url = urllib.parse.urljoin("https://www.naukri.com/", app_url)
            skills_raw = str(item.get("tagsAndSkills") or "")
            skills = [s.strip() for s in skills_raw.split(",") if s.strip()]
            jobs.append(
                RawDiscoveredJob(
                    source=self.key,
                    external_id=str(item.get("jobId") or ""),
                    title=str(item.get("title") or "").strip(),
                    listing_url=listing_url,
                    company_name=str(item.get("companyName") or "").strip(),
                    description=str(item.get("jobDescription") or ""),
                    experience_text=placeholders.get("experience", ""),
                    salary_text=placeholders.get("salary", ""),
                    location=placeholders.get("location", ""),
                    skills=skills,
                    application_url=app_url,
                    published_at=parse_connector_datetime(item.get("createdDate")),
                    raw_metadata={"portal": "naukri"},
                )
            )
        return jobs

    def discover_jobs(
        self,
        criteria: dict[str, Any],
        *,
        connection=None,
        config: dict | None = None,
        page: int = 1,
        cursor: str | None = None,
    ) -> DiscoveryPage:
        cookies = self._decrypt_valid_cookies(connection)
        roles = [str(r).strip() for r in (criteria.get("target_roles") or []) if str(r).strip()]
        keyword = roles[0] if roles else "software engineer"
        params = {"noOfResults": "20", "urlType": "search_by_keyword", "searchType": "adv", "keyword": keyword, "pageNo": str(page)}
        if criteria.get("preferred_locations"):
            params["location"] = str(criteria["preferred_locations"][0])[:60]

        url = f"{NAUKRI_SEARCH_API}?{urllib.parse.urlencode(params)}"
        try:
            resp = safe_fetch_url(
                url,
                headers={"Accept": "application/json", "appid": "109", "systemid": "109"},
                cookies=cookies,
                allowed_cookie_domains=("naukri.com",),
            )
            body_text = resp.body.decode("utf-8", errors="replace")
        except SafeFetchError as exc:
            if exc.category == "access_denied":
                _mark_connection_expired(connection, "Naukri rejected session during discovery. Reconnect required.")
                raise SessionExpiredError("Naukri rejected the stored session. Reconnect required.") from exc
            raise TemporarilyUnavailableError(str(exc), code=exc.category) from exc
        except UnsafeURLError as exc:
            raise ConnectorError(str(exc), code="unsafe_url") from exc

        lowered = body_text.lower()
        if any(marker in lowered for marker in ANTIBOT_MARKERS):
            raise AntiBotBlockedError("Naukri returned anti-bot/CAPTCHA challenge; stopping automated discovery cleanly.")

        try:
            jobs = self._parse_naukri_payload(body_text)
        except json.JSONDecodeError as exc:
            if "login" in lowered or "signin" in lowered:
                _mark_connection_expired(connection, "Naukri redirected to login. Reconnect required.")
                raise SessionExpiredError("Naukri session expired (login required).") from exc
            raise TemporarilyUnavailableError("Naukri did not return parseable job JSON.", code="unexpected_response") from exc

        return DiscoveryPage(jobs=jobs, page=page, has_next=len(jobs) >= 20, next_cursor=str(page + 1) if len(jobs) >= 20 else None)

    def get_job_details(self, external_id: str, listing_url: str, *, connection=None) -> RawDiscoveredJob:
        cookies = self._decrypt_valid_cookies(connection)
        try:
            resp = safe_fetch_url(listing_url, cookies=cookies, allowed_cookie_domains=("naukri.com",))
        except SafeFetchError as exc:
            if exc.category == "access_denied":
                _mark_connection_expired(connection, "Naukri rejected session during listing refresh.")
                raise SessionExpiredError("Naukri session rejected during refresh.") from exc
            raise TemporarilyUnavailableError(str(exc), code=exc.category) from exc
        html_text = resp.body.decode("utf-8", errors="replace")
        if any(marker in html_text.lower() for marker in ANTIBOT_MARKERS):
            raise AntiBotBlockedError("Naukri returned CAPTCHA/anti-bot check.")
        jobs = extract_jsonld_job_postings(html_text, listing_url, source_key=self.key)
        if jobs:
            job = jobs[0]
            if external_id and not job.external_id:
                job.external_id = external_id
            return job
        raise ConnectorError("Unable to extract updated job details from Naukri page.", code="listing_not_found")
