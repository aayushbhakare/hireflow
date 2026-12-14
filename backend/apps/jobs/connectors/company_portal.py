from html.parser import HTMLParser
import json
import re
from typing import Any
import urllib.parse

from ..network import SafeFetchError, UnsafeURLError, safe_fetch_url, validate_public_https_url
from .base import (
    BaseJobConnector,
    ConnectorCapabilities,
    ConnectorError,
    DiscoveryPage,
    RawDiscoveredJob,
    TemporarilyUnavailableError,
    parse_connector_datetime,
)

GREENHOUSE_HOST_RE = re.compile(r"^(?:boards|job-boards|boards-api)\.greenhouse\.io$", re.IGNORECASE)
LEVER_HOST_RE = re.compile(r"^(?:jobs|api)(?:\.eu)?\.lever\.co$", re.IGNORECASE)
COMPANY_PAGE_SIZE = 25


class _JSONLDParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_jsonld = False
        self._buf: list[str] = []
        self.blocks: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() != "script":
            return
        attr_map = {str(k).lower(): str(v or "").lower() for k, v in attrs}
        if "application/ld+json" in attr_map.get("type", ""):
            self._in_jsonld = True
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_jsonld:
            self._in_jsonld = False
            content = "".join(self._buf).strip()
            if content:
                self.blocks.append(content)
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._in_jsonld:
            self._buf.append(data)


def extract_jsonld_job_postings(html_text: str, base_url: str, *, source_key: str) -> list[RawDiscoveredJob]:
    """Parse schema.org JobPosting JSON-LD blocks into RawDiscoveredJob instances."""
    parser = _JSONLDParser()
    parser.feed(html_text)
    parser.close()

    found: list[RawDiscoveredJob] = []

    def _collect(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                _collect(item)
            return
        if not isinstance(node, dict):
            return
        node_type = node.get("@type")
        is_posting = node_type == "JobPosting" or (isinstance(node_type, list) and "JobPosting" in node_type)
        if is_posting:
            org = node.get("hiringOrganization") or {}
            company = org.get("name", "") if isinstance(org, dict) else ""
            loc = node.get("jobLocation")
            loc_str = ""
            if isinstance(loc, dict):
                addr = loc.get("address") or {}
                if isinstance(addr, dict):
                    loc_str = ", ".join(str(addr.get(k) or "") for k in ("addressLocality", "addressRegion", "addressCountry") if addr.get(k))
            work_mode = "remote" if str(node.get("jobLocationType") or "").upper() == "TELECOMMUTE" else "unknown"
            raw_url = str(node.get("url") or base_url).strip()
            resolved_url = urllib.parse.urljoin(base_url, raw_url)
            salary = node.get("baseSalary")
            salary_txt = json.dumps(salary) if isinstance(salary, dict) else str(salary or "")
            found.append(
                RawDiscoveredJob(
                    source=source_key,
                    external_id=str(node.get("identifier", {}).get("value") if isinstance(node.get("identifier"), dict) else node.get("identifier") or ""),
                    title=str(node.get("title") or "").strip(),
                    listing_url=resolved_url,
                    company_name=str(company).strip(),
                    description=str(node.get("description") or ""),
                    employment_type=str(node.get("employmentType") or "unknown"),
                    work_arrangement=work_mode,
                    location=loc_str,
                    salary_text=salary_txt[:160],
                    application_url=resolved_url,
                    published_at=parse_connector_datetime(node.get("datePosted")),
                    application_deadline=parse_connector_datetime(node.get("validThrough")),
                    raw_metadata={"schema": "jsonld"},
                )
            )
        for v in node.values():
            if isinstance(v, (dict, list)):
                _collect(v)

    for block in parser.blocks:
        try:
            _collect(json.loads(block))
        except json.JSONDecodeError:
            continue
    return found


def _detect_board_provider(url: str) -> tuple[str, str, str]:
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    parts = [p for p in parsed.path.split("/") if p]
    if GREENHOUSE_HOST_RE.match(host):
        if host.startswith("boards-api") and len(parts) >= 3 and parts[0] == "v1" and parts[1] == "boards":
            return "greenhouse", parts[2], "global"
        if parts:
            return "greenhouse", parts[0], "global"
    if LEVER_HOST_RE.match(host):
        region = "eu" if ".eu." in host else "global"
        if host.startswith("api") and len(parts) >= 3 and parts[0] == "v0" and parts[1] == "postings":
            return "lever", parts[2], region
        if parts:
            return "lever", parts[0], region
    return "jsonld", host, "global"


class CompanyCareerConnector(BaseJobConnector):
    capabilities = ConnectorCapabilities(
        key="company_portal",
        name="Company Career Portals",
        support_level="fully_supported",
        automated_discovery=True,
        official_api=True,
        requires_auth=False,
        supports_pagination=True,
        supports_refresh=True,
        supports_custom_url=True,
        manual_fallback=True,
        website_url="",
        limitations=(
            "Supports configured HTTPS company career pages exposing Greenhouse public APIs, "
            "Lever public Postings APIs, or schema.org JobPosting JSON-LD. Private login-gated ATS portals require manual entry."
        ),
    )

    def _collect_urls(self, *, connection=None, config: dict | None = None) -> list[str]:
        raw_urls: list[str] = []
        if connection is not None and getattr(connection, "portal_url", ""):
            raw_urls.append(connection.portal_url)
        if config and isinstance(config.get("urls"), list):
            raw_urls.extend(str(u) for u in config["urls"] if str(u).strip())
        seen: list[str] = []
        for url in raw_urls:
            cleaned = url.strip()
            if cleaned and cleaned not in seen:
                seen.append(cleaned)
        return seen[:10]

    def validate_connection(self, user, *, connection=None, config: dict | None = None) -> tuple[str, str]:
        urls = self._collect_urls(connection=connection, config=config)
        if not urls:
            return "authentication_required", "Add at least one public HTTPS Greenhouse, Lever, or career-page URL to discover company jobs."
        for u in urls:
            try:
                validate_public_https_url(u)
            except UnsafeURLError as exc:
                return "error", f"Configured URL rejected ({exc})."
        return "connected", f"Configured {len(urls)} company career URL(s) cleanly."

    def _fetch_greenhouse(self, token: str, *, job_id: str = "") -> list[RawDiscoveredJob]:
        safe_token = urllib.parse.quote(token, safe="")
        url = (
            f"https://boards-api.greenhouse.io/v1/boards/{safe_token}/jobs/{urllib.parse.quote(job_id, safe='')}"
            if job_id
            else f"https://boards-api.greenhouse.io/v1/boards/{safe_token}/jobs?content=true"
        )
        try:
            resp = safe_fetch_url(url)
        except SafeFetchError as exc:
            if not job_id and exc.category == "response_too_large":
                resp = safe_fetch_url(f"https://boards-api.greenhouse.io/v1/boards/{safe_token}/jobs")
            else:
                raise
        data = json.loads(resp.body.decode("utf-8"))
        items = [data] if job_id else (data.get("jobs") or [])
        jobs: list[RawDiscoveredJob] = []
        for item in items:
            if not isinstance(item, dict) or not item.get("absolute_url"):
                continue
            loc_name = ""
            if isinstance(item.get("location"), dict):
                loc_name = str(item["location"].get("name") or "").strip()
            jobs.append(
                RawDiscoveredJob(
                    source=self.key,
                    external_id=str(item.get("id") or ""),
                    title=str(item.get("title") or "").strip(),
                    listing_url=str(item.get("absolute_url") or "").strip(),
                    company_name=token.replace("-", " ").title(),
                    description=str(item.get("content") or ""),
                    location=loc_name,
                    application_url=str(item.get("absolute_url") or "").strip(),
                    source_updated_at=parse_connector_datetime(item.get("updated_at")),
                    raw_metadata={"ats": "greenhouse", "board": token},
                )
            )
        return jobs

    def _fetch_lever(
        self,
        client: str,
        region: str,
        *,
        job_id: str = "",
        skip: int = 0,
        limit: int = COMPANY_PAGE_SIZE + 1,
    ) -> list[RawDiscoveredJob]:
        host = "api.eu.lever.co" if region == "eu" else "api.lever.co"
        safe_client = urllib.parse.quote(client, safe="")
        url = (
            f"https://{host}/v0/postings/{safe_client}/{urllib.parse.quote(job_id, safe='')}?mode=json"
            if job_id
            else f"https://{host}/v0/postings/{safe_client}?mode=json&skip={max(0, skip)}&limit={max(1, limit)}"
        )
        resp = safe_fetch_url(url)
        data = json.loads(resp.body.decode("utf-8"))
        items = [data] if isinstance(data, dict) else (data if isinstance(data, list) else [])
        jobs: list[RawDiscoveredJob] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            cats = item.get("categories") or {}
            listing_url = str(item.get("hostedUrl") or item.get("applyUrl") or "").strip()
            if not listing_url:
                continue
            desc_parts = [str(item.get("descriptionPlain") or item.get("description") or "")]
            for lst in item.get("lists") or []:
                if isinstance(lst, dict) and lst.get("text"):
                    desc_parts.append(f"{lst['text']}: {lst.get('content', '')}")
            jobs.append(
                RawDiscoveredJob(
                    source=self.key,
                    external_id=str(item.get("id") or ""),
                    title=str(item.get("text") or "").strip(),
                    listing_url=listing_url,
                    company_name=client.replace("-", " ").title(),
                    description="\n\n".join(p for p in desc_parts if p),
                    employment_type=str(cats.get("commitment") or "unknown"),
                    location=str(cats.get("location") or "").strip(),
                    work_arrangement=str(item.get("workplaceType") or "unknown").lower(),
                    industry=str(cats.get("department") or cats.get("team") or "").strip(),
                    application_url=str(item.get("applyUrl") or listing_url).strip(),
                    published_at=parse_connector_datetime(item.get("createdAt")),
                    raw_metadata={"ats": "lever", "board": client},
                )
            )
        return jobs

    def _fetch_from_url(
        self,
        board_url: str,
        *,
        page_num: int = 1,
        page_size: int = COMPANY_PAGE_SIZE,
    ) -> tuple[list[RawDiscoveredJob], bool, int | None]:
        validate_public_https_url(board_url)
        provider, slug, region = _detect_board_provider(board_url)
        start = (max(1, page_num) - 1) * page_size
        if provider == "lever":
            items = self._fetch_lever(slug, region, skip=start, limit=page_size + 1)
            return items[:page_size], len(items) > page_size, None
        if provider == "greenhouse":
            all_items = self._fetch_greenhouse(slug)
        else:
            resp = safe_fetch_url(board_url)
            all_items = extract_jsonld_job_postings(resp.body.decode("utf-8", errors="replace"), resp.final_url, source_key=self.key)
        end = start + page_size
        return all_items[start:end], len(all_items) > end, len(all_items)

    def discover_jobs(
        self,
        criteria: dict[str, Any],
        *,
        connection=None,
        config: dict | None = None,
        page: int = 1,
        cursor: str | None = None,
    ) -> DiscoveryPage:
        urls = self._collect_urls(connection=connection, config=config)
        if not urls:
            return DiscoveryPage(jobs=[], page=page, warnings=["No company career URLs configured."])

        page_num = max(1, int(cursor) if cursor and str(cursor).isdigit() else page)
        collected: list[RawDiscoveredJob] = []
        warnings: list[str] = []
        has_next = False
        total_known = 0
        all_totals_known = True

        for url in urls:
            try:
                page_jobs, board_has_next, board_total = self._fetch_from_url(url, page_num=page_num, page_size=COMPANY_PAGE_SIZE)
                collected.extend(page_jobs)
                has_next = has_next or board_has_next
                if board_total is None:
                    all_totals_known = False
                else:
                    total_known += board_total
            except (UnsafeURLError, SafeFetchError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                warnings.append(f"{url}: {exc}")

        if not collected and warnings and len(warnings) == len(urls):
            raise TemporarilyUnavailableError(f"All configured company career URLs failed: {warnings[0]}")

        roles = [str(r).strip().lower() for r in (criteria.get("target_roles") or []) if str(r).strip()]
        if roles:
            filtered = [j for j in collected if any(r in f"{j.title} {j.description}".lower() for r in roles)]
            if filtered:
                collected = filtered

        return DiscoveryPage(
            jobs=collected,
            page=page_num,
            has_next=has_next,
            next_cursor=str(page_num + 1) if has_next else None,
            total_available=total_known if all_totals_known else None,
            warnings=warnings,
        )

    def get_job_description(self, raw_job: RawDiscoveredJob, *, connection=None) -> str:
        if (raw_job.description or "").strip():
            return raw_job.description
        if raw_job.listing_url:
            try:
                detailed = self.get_job_details(raw_job.external_id, raw_job.listing_url, connection=connection)
                return detailed.description or ""
            except ConnectorError:
                return ""
        return ""

    def get_job_details(self, external_id: str, listing_url: str, *, connection=None) -> RawDiscoveredJob:
        try:
            validate_public_https_url(listing_url)
            provider, slug, region = _detect_board_provider(listing_url)
            if provider == "greenhouse" and external_id:
                items = self._fetch_greenhouse(slug, job_id=external_id)
            elif provider == "lever" and external_id:
                items = self._fetch_lever(slug, region, job_id=external_id)
            else:
                items, _, _ = self._fetch_from_url(listing_url)
        except SafeFetchError as exc:
            raise TemporarilyUnavailableError(str(exc), code=exc.category) from exc
        except (UnsafeURLError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConnectorError(f"Unable to refresh company listing: {exc}", code="invalid_payload") from exc

        for job in items:
            if (external_id and job.external_id == external_id) or job.listing_url == listing_url:
                return job
        if len(items) == 1:
            return items[0]
        raise ConnectorError("Job listing could not be located at configured career page.", code="listing_not_found")
