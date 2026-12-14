# Application Submission & Verification (Phase 10)

Phase 10 adds destination-aware application execution, hash-bound user authorization, isolated Playwright form filling via `browser_worker/`, strict post-submit confirmation verification, uncertain-outcome protection, and ephemeral execution state cleanup.

HireFlow intentionally keeps execution results temporary and scoped to the active workflow. No persistent application history table, submission log, or hiring stage tracker (interview/rejection/offer) exists.

## 1. Execution & Authorization Lifecycle

1. **Pre-flight Revalidation (`apps.jobs.execution_auth`)**:
   - Re-evaluates all Phase 9 readiness gates (`compute_preparation_readiness`), checks job existence and `application_deadline`, detects stale upstream inputs (`profile`, `preferences`, `resumes`, `job`, `evaluation`, `portal_state`), validates public HTTPS destination URLs (`validate_public_https_url`), and confirms approved resume artifact availability (`read_approved_resume_bytes`).
2. **Exact Content-Hash Authorization (`compute_execution_payload_hash`)**:
   - Computes a deterministic SHA-256 hash covering job identity & destination URL, selected or approved tailored resume identity/hash, portal resume alignment state, ordered field mappings (including sensitive declarations), approved screening answers, and verified candidate profile hash.
   - `POST /api/application-preparations/<id>/execution/authorize/` verifies readiness (`ready`), optional reviewed `expected_content_hash`, and explicit `sensitive_acknowledged=True` when sensitive declarations are present or requested.
   - Signal listeners (`register_execution_signals`) and pre-run revalidation immediately invalidate authorization whenever any material item changes after authorization.
3. **Celery Execution (`execute_application_task`)**:
   - Acquires a transactional database row lock (`select_for_update`), transitions `ApplicationExecution` to `executing`, writes the approved resume bytes only to an isolated `0o700` temporary directory for the worker lifetime, and delegates browser automation to `browser_worker/runner.py` (never inside Django request handlers).
   - `execute_application_task` uses `max_retries=0` so transient worker aborts never auto-retry a potentially submitted application behind the user's back.

## 2. Destination Connector Capabilities & Limitations

Execution routes by **resolved destination** (`CanonicalJob.destination_source`, `destination_type`, `application_url`), never assuming discovery source equals submission target:

| Connector Key | Destination | Support Level | Behavior & Limitations |
|---|---|---|---|
| `greenhouse` | Greenhouse (`boards.greenhouse.io`, `job-boards.greenhouse.io`) | `supported` | Pre-checks listing availability via Greenhouse Boards API, runs isolated headless Chromium form filling, attaches approved resume, handles multi-step navigation, stops on CAPTCHA/MFA/verification codes, verifies explicit confirmation DOM/text/URL signals. |
| `lever` | Lever (`jobs.lever.co`, `jobs.eu.lever.co`) | `supported` | Pre-checks posting availability via Lever Postings API, fills standard/custom fields + resume upload in Chromium, stops on hCaptcha/anti-bot checks, verifies explicit confirmation evidence. |
| `company_portal` | Employer career pages (public HTTPS HTML forms) | `assisted` | Inspects form controls and populates verified non-sensitive fields + resume; pauses immediately (`pending_approval`) on login walls, CAPTCHA/MFA, unsupported widgets, or unmapped mandatory questions. |
| `naukri`, `wellfound`, `instahyre`, `linkedin`, `indeed`, `workday`, `ashby`, `smartrecruiters`, `icims`, `workable`, `breezy` | Unsupported portals & unverified enterprise ATS hosts | `unsupported` | Never pretends automation works or bypasses WAF/CAPTCHA/ToS gates. Returns `unsupported_destination` with honest manual instructions unless the job's resolved `application_url` points to a supported destination (`greenhouse`/`lever`). |

## 3. Browser Worker Isolation (`browser_worker/`)

Playwright runs inside its own virtual environment (`browser_worker/.venv`), invoked cleanly via `stdin`/`stdout` JSON (`BROWSER_WORKER_PYTHON`):

- Each run creates an ephemeral incognito browser context (`accept_downloads=False`).
- Route interception blocks non-HTTPS requests, `localhost`, `.local`/`.internal` hostnames, and private/loopback/metadata IP ranges.
- Encrypted portal cookies (when applicable to matching `allowed_domains`) are decrypted strictly backend-side, passed only via `stdin`, never logged, and never persisted to disk.
- `browser_worker/handlers.py` detects CAPTCHA (`reCAPTCHA`, `hCaptcha`, `Turnstile`), OTP/MFA, anti-bot pages, and password walls without ever attempting bypasses.

## 4. Submission Verification & Duplicate Protection

`apps.jobs.submission_verifier.verify_submission_outcome` classifies outcomes strictly:

- `confirmed`: requires explicit confirmation text, confirmation DOM selector, confirmation URL with HTTP 2xx/3xx, or structured confirmation reference without error signals. Clicking Submit or form disappearance alone is **never** accepted as confirmation.
- `failed`: pre-submit closure (`job_closed`), unsupported destination, HTTP 4xx/5xx validation errors, missing resume file, or crash/timeout prior to Submit click.
- `uncertain`: Submit was clicked (or worker aborted/timed out after entering execution) without conclusive confirmation evidence. Sets `retry_blocked=True`, preventing automatic or duplicate retries until resolved via `/execution/resolve-uncertain/` (`check_destination`, `confirm_submitted`, `allow_retry`, `mark_skipped`).
- `pending_approval`: human intervention required (`captcha_required`, `mfa_required`, `session_expired`, `missing_mandatory_field`, `unsupported_field`, or invalidated authorization).
- `skipped`: explicitly skipped by user.

## 5. Temporary Result Lifecycle & Cleanup

`ApplicationExecution` records expire automatically after `EXECUTION_RESULT_TTL_SECONDS` (default `86400` seconds / 24 hours):

- `CELERY_BEAT_SCHEDULE["cleanup-expired-application-executions"]` runs `cleanup_expired_executions_task` hourly.
- Expired records are also cleaned on read (`GET /api/application-preparations/<id>/execution/`) and before new authorizations.
- Users can clear non-running/non-uncertain temporary results immediately via `DELETE /api/application-preparations/<id>/execution/`.

## 6. API Endpoints

Under `/api/application-preparations/<uuid:preparation_id>/`:

- `GET, DELETE execution/` — Retrieve live execution preview/temporary status or clear finished/skipped/failed result.
- `POST execution/authorize/` — Authorize exact content hash (`expected_content_hash`, `sensitive_acknowledged`).
- `POST execution/start/` — Revalidate readiness + exact hash, acquire DB lock, and enqueue Celery execution (`202 Accepted`).
- `POST execution/skip/` — Mark active application intentionally `skipped`.
- `POST execution/resolve-uncertain/` — Resolve `uncertain` outcome safely (`check_destination`, `confirm_submitted`, `allow_retry`, `mark_skipped`).

Frontend controls live in `/jobs/<uuid:job_id>/prepare/`.

## 7. Local Testing & Safety Note

All Django automated tests validate execution rules, connector routing, hash invalidation, security/cross-user checks, uncertain retry prevention, and ephemeral cleanup with mocked connector runners and deterministic HTML/Playwright unit checks so live external applications are never submitted during CI or local test runs.
