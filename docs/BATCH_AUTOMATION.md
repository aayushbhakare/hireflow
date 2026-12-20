# Batch Automation & Reporting (Phase 11)

HireFlow Phase 11 provides a two-stage operational batch workflow built cleanly atop Phase 7 discovery, Phase 8 evaluation/priority scoring, Phase 9 preparation/readiness, and Phase 10 execution/verification.

## Two-Stage Workflow

1. **Stage 1 (`ApplicationBatch` lifecycle):**
   - Triggered manually (`POST /api/jobs/batches/`) or on user schedule (`dispatch_due_batch_runs_task`).
   - Runs configured discovery connectors independently (`run_source_discovery`); failures in one source do not block peer sources.
   - Deduplicates discovered jobs by canonical listing (`ApplicationBatchItem` unique constraint on `(batch, canonical_job)`), preventing double evaluation, double submission, or double reporting.
   - Runs Phase 8 `run_job_evaluation` and strictly excludes `ineligible` and `unknown` jobs from automatic submission.
   - Ranks `eligible` jobs using only Phase 8 priority and suitability rules (`BatchAutomationRule`); location never alters suitability score or priority.
   - Executes top qualifying jobs up to `max_applications_per_batch` via Phase 9 preparation and Phase 10 execution within `max_applications_per_day` (`DailyBatchQuota` atomic IST lock) and `max_concurrent_executions`.
   - **Mode A (`require_user_authorization=True`, default):** Scheduled Stage 1 runs prepare ready jobs and pause them cleanly in `pending_approval` (`user_authorization_required`) so nothing submits without explicit per-job authorization.
   - **Mode B (`require_user_authorization=False`, explicitly configured unattended mode):** Eligible high-priority packages that already satisfy every Phase 9 readiness check (and contain no pending answers, sensitive declarations, invalidated hashes, expired portal sessions, or unsupported destinations) obtain a fresh single-use SHA-256 content-hash-bound Phase 10 authorization strictly at execution time. Consumed authorizations are never reused, newly drafted unapproved answers (`STATUS_NEEDS_APPROVAL`) still pause in `pending_approval`, and sensitive declarations always pause until explicitly acknowledged on the preparation page.

2. **Stage 2 (Temporary Report & Remaining Jobs Decision):**
   - Produces an exact operational report (`GET /api/jobs/batches/<id>/report/`) from actual discovery and execution records.
   - Eligible jobs not submitted in Stage 1 remain available in `remaining_eligible_jobs` (`stage_2_ready`).
   - Users decide between:
     - `POST /api/jobs/batches/<id>/apply-all/`
     - `POST /api/jobs/batches/<id>/apply-selected/`
     - `POST /api/jobs/batches/<id>/skip-remaining/`
   - Before queueing any Stage 2 execution, HireFlow revalidates job deadline, live eligibility/evaluation freshness, Phase 9 preparation readiness, payload hash matching, individual sensitive declaration approvals, destination support & rule policy, connected portal session expiry, fresh single-use Phase 10 authorization, and daily/batch limits.

## Temporary Retention & Safety Guarantees

- HireFlow intentionally stores **no persistent application status history, interview stages, rejections, offers, or withdrawn tracking**.
- `ApplicationBatch` and `ApplicationBatchItem` records carry TTL expiration (`EXECUTION_RESULT_TTL_SECONDS`) cleaned periodically by `cleanup_expired_executions_task` -> `cleanup_expired_batches`.
- Cleanup and new-batch creation **strictly protect** batches and records in `queued`, `executing`, `uncertain`, `retry_blocked`, or `stage_2_ready`.
- Worker interrupts and timeouts recover active batches via `recover_stale_batches` without blind-retrying `uncertain` submissions.
- Batch cancellation marks unstarted and `queued` items as `skipped` while allowing in-flight browser submissions (`executing`) to complete verification safely.

## Endpoints (`/api/jobs/batches/`)

- `GET, PATCH /api/jobs/batches/rules/` — configure selection thresholds, daily/batch/concurrency caps, allowed destinations, and schedule.
- `GET, POST /api/jobs/batches/` — view current unexpired temporary batch & daily quota, or start Stage 1 (`202 Accepted`).
- `GET /api/jobs/batches/current/` — retrieve current operational batch & report.
- `GET, DELETE /api/jobs/batches/<batch_id>/` — retrieve progress or safely clear an expired/finished unprotected batch.
- `GET /api/jobs/batches/<batch_id>/report/` — retrieve derived Stage 2 counts and categorized outcomes.
- `GET /api/jobs/batches/<batch_id>/remaining/` — list eligible remaining jobs and items pending approval.
- `POST /api/jobs/batches/<batch_id>/apply-all/` — submit remaining eligible jobs after full revalidation.
- `POST /api/jobs/batches/<batch_id>/apply-selected/` — submit chosen `item_ids` after full revalidation.
- `POST /api/jobs/batches/<batch_id>/skip-remaining/` — mark remaining eligible jobs skipped and finalize the batch.
- `POST /api/jobs/batches/<batch_id>/cancel/` — cancel unstarted items without aborting active browser submissions.

Page UI route: `/jobs/batches/`.

## Limitations

- Automated submission execution remains verified against local/synthetic destination harnesses and unit/mocked connectors unless live credentials are explicitly provided and tested against permitted boards.
- Portals classified as unsupported (`linkedin`, `indeed`, `naukri`, `wellfound`, `instahyre`, external ATS such as `workday`) are skipped honestly rather than bypassed.
