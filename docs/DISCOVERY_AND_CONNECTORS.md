# Job Discovery and Connectors

Phase 7 introduces automated job discovery, source normalization, multi-source deduplication, scheduled background runs, and separation between discovery sources and application destinations.

## 1. Architecture

Discovery logic lives under `backend/apps/jobs/` and separates source integration from normalization, persistence, and scheduling:

- **`apps.jobs.connectors`**: `BaseJobConnector` interface, `ConnectorCapabilities`, `RawDiscoveredJob`, typed `ConnectorError` exceptions, and `CONNECTOR_REGISTRY` (`get_connector`, `list_connectors`). Each source runs independently so one connector failure marks only its `DiscoverySourceResult` as failed/expired without blocking other sources.
- **`apps.jobs.network`**: Public HTTPS validation (`validate_public_https_url`), tracking parameter stripping (`canonicalize_url`), bounded SSRF-safe HTTP fetching (`safe_fetch_url`), and application destination resolution (`resolve_application_destination`).
- **`apps.jobs.normalization`**: HTML stripping (`html_to_plain_text`), factual field normalization (`normalize_raw_job`), SHA-256 `dedup_fingerprint`, and transactional 3-tier deduplication (`upsert_normalized_job`).
- **`apps.jobs.discovery` & `apps.jobs.tasks`**: Preference-driven criteria (`build_discovery_criteria`), overlapping-run protection (`create_discovery_run`), Celery per-source task execution (`run_source_discovery_task`), Phase 6 JD analysis dispatch, and Celery Beat dispatching (`dispatch_due_discovery_schedules_task`).

## 2. Source Capabilities and Limitations

| Key | Source | Support Level | Mechanism | Auth | Notes & Limitations |
|---|---|---|---|---|---|
| `remotive` | Remotive Remote Jobs | `fully_supported` | Official public JSON API (`remotive.com/api/remote-jobs`) | No | Remote-only roles; client-side cache cooldown caps requests cleanly (`35s` window / max `2 req/min`); upstream API has a ~24h listing delay and preserves Remotive attribution URLs. |
| `company_portal` | Company Career Portals | `fully_supported` | Greenhouse Board API (`boards-api.greenhouse.io`), Lever Postings API (`api[.eu].lever.co`), and schema.org `JobPosting` JSON-LD | No | Discovers from user-configured public HTTPS URLs (up to 10 URLs in `DiscoverySchedule.source_configs["company_portal"]["urls"]` or `PortalConnection.portal_url`), paginated at 25 listings/page. Large Greenhouse boards fall back from `?content=true` to per-listing detail fetches. Private login-gated ATS boards require manual JD analysis. |
| `naukri` | Naukri | `session_assisted` | User-assisted browser session health only | Yes | Encrypted browser session health and expiry alerts are retained under `/portals/`. Automated API crawling is disabled because Naukri provides no official public job API and Terms of Service prohibit automated crawling; inspect listings directly in your browser and paste JDs into `/jobs/analyze/`. |
| `wellfound` | Wellfound | `unsupported` | Manual fallback only | Yes | Strict anti-bot protection and login gating prevent reliable unauthenticated or automated API discovery. |
| `instahyre` | Instahyre | `unsupported` | Manual fallback only | Yes | No documented public discovery API; login-gated curated portal automation is unsupported. |
| `linkedin` | LinkedIn | `unsupported` | Manual fallback only | Yes | No open consumer job discovery API; automated scraping violates ToS and hits MFA/CAPTCHA gates. |
| `indeed` | Indeed | `unsupported` | Manual fallback only | Yes | Public discovery is gated behind Cloudflare/anti-bot controls and partner-only APIs. |

Unsupported sources can still be pasted manually into `/jobs/analyze/` (Phase 6) for structured requirement extraction.

## 3. Discovery Source vs. Application Destination

HireFlow tracks where a job was found independently from where the candidate applies:

- **Discovery source metadata**: `CanonicalJob.primary_source`, `CanonicalJob.canonical_url`, and all observed portal sightings in `JobSourceListing` (`source`, `external_id`, `listing_url`, `canonical_listing_url`).
- **Application destination metadata**: `CanonicalJob.application_url`, `destination_type` (`same_portal`, `employer_career_page`, `external_ats`, `external_unknown`, `unknown`), `destination_source` (e.g. `greenhouse`, `lever`, `ashby`, `workday`, or destination hostname), `destination_connector`, `redirect_chain`, and `destination_verified_at`.

Resolving an application destination validates redirect chains safely without submitting or initiating any application.

## 4. Normalization and Deduplication

- **Unknown preservation**: Missing fields (salary, experience, employment type, seniority, work arrangement, deadlines) remain empty or `unknown`. Job preference values are never copied into discovered job records to fill gaps. Location is stored strictly as factual filter metadata and is excluded from future suitability scoring.
- **Deterministic pre-AI extraction**: HTML descriptions are converted to plain text and checked for explicit technology tokens (`programming_languages`, `frameworks`, `databases`, `tools`). When `DiscoverySchedule.run_ai_analysis` is enabled and a job description is present, Celery runs Phase 6 `JobDescriptionAnalysis` asynchronously, deduplicated per user by normalized description hash, and syncs structured requirements via `sync_canonical_job_from_analysis`.
- **3-tier concurrency-safe deduplication (`upsert_normalized_job`)**:
  1. Match existing `JobSourceListing` for `(user, source, external_id)`.
  2. Match existing `JobSourceListing` for `(user, source, canonical_listing_url)`.
  3. Cross-source match on `CanonicalJob` for `(user, dedup_fingerprint)` (SHA-256 over normalized `company | title | location | description_hash`), plus near-duplicate description matching (`SequenceMatcher` ratio `>= 0.85` for >=60-char descriptions within identical `(company, title, location)`) to absorb minor repost/portal wording edits while keeping distinct roles and locations separate.
- When a listing's description changes (`description_hash`), `CanonicalJob.description` is updated and `CanonicalJob.analysis` is cleared so updated descriptions trigger fresh JD analysis.

## 5. Scheduled Discovery

Each user has one `DiscoverySchedule` record (paused by default):

- `interval_minutes`: configurable between `60` and `10080` minutes (default `360`).
- `enabled_sources`: list of registry keys to run (defaults to `remotive`, plus `company_portal` if URLs are configured).
- `source_configs`: optional per-source config (currently `{"company_portal": {"urls": [...]}}` validated as public HTTPS URLs).
- `CELERY_BEAT_SCHEDULE` runs `apps.jobs.tasks.dispatch_due_discovery_schedules_task` every `900` seconds (`15` minutes), dispatching due enabled schedules through `create_discovery_run(..., trigger_type="scheduled")` with active-run locking (`STALE_DISCOVERY_SECONDS = 180`).

Start Celery Beat alongside the Celery worker when testing scheduled execution:

```bash
celery --workdir backend -A config beat -l info
```

## 6. Database Models and API Endpoints

All Phase 7 discovery models (`CanonicalJob`, `JobSourceListing`, `DiscoverySchedule`, `DiscoveryRun`, `DiscoverySourceResult`) are scoped per authenticated user.

Authenticated endpoints under `/api/jobs/`:

- `GET /api/jobs/discovery/connectors/` — Connector capability catalog, portal connection health, configured URLs, and reconnection alerts.
- `GET, PATCH /api/jobs/discovery/schedule/` — Read or update automated schedule settings and `company_portal` URLs.
- `POST /api/jobs/discovery/schedule/pause/` — Pause scheduled discovery.
- `POST /api/jobs/discovery/schedule/resume/` — Enable scheduled discovery and set `next_run_at`.
- `GET, POST /api/jobs/discovery/runs/` — List recent `DiscoveryRun` reports (latest 20 with per-source `source_results`) or trigger a manual run (`{"sources": [...]}` optional).
- `GET /api/jobs/discovery/runs/<uuid:run_id>/` — Poll run progress and per-source outcome counts.
- `GET /api/jobs/discovered/` — Paginated list (`page_size=20`, max `50`) supporting factual filters: `q`, `source`, `company`, `role` / `title`, `location`, `work_arrangement`, `employment_type`, `description_status`, `published_after` (`YYYY-MM-DD`), and `discovered_after` (`YYYY-MM-DD`).
- `GET /api/jobs/discovered/<uuid:job_id>/` — Normalized job details, technical lists, destination metadata, linked Phase 6 JD analysis, and source sightings.
- `GET /api/jobs/discovered/<uuid:job_id>/sources/` — Discovery source sightings and separated application destination metadata.
- `POST /api/jobs/discovered/<uuid:job_id>/refresh/` — Re-fetch single listing from its `primary_source` connector when `supports_refresh=True` and resolve application destination redirects.

Frontend UI: `/jobs/discover/`.

## 7. Security Controls

- **SSRF & DNS rebinding protection**: User-supplied company URLs, fetched API/board URLs, and every redirect hop (`MAX_REDIRECT_HOPS = 5`) resolve DNS once through `_resolve_public_targets`, reject non-HTTPS/credentials/custom-ports/IPv4&IPv6 private/loopback/link-local/metadata/transition ranges, and connect sockets directly to the validated pinned IP (`_PinnedHTTPSConnection`) while preserving TLS certificate & SNI verification against the original hostname. Response payloads are bounded (`MAX_RESPONSE_BYTES = 2 MB`, `10s` timeout).
- **Session cookie isolation**: Encrypted portal session cookies reject control characters and non-portal domains during upload and formatting (`_cookie_header_for_host`), and credentials or raw `encrypted_session_data` are never returned in API responses or logs.
- **No scoring or application submission**: Phase 7 collects, normalizes, and deduplicates factual job data only. Suitability scoring and application submission belong to later phases.
