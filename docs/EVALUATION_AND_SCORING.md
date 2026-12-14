# Eligibility, Suitability, and Application Priority Scoring

Phase 8 evaluates each discovered `CanonicalJob` against the user's verified `CandidateProfile`, `JobPreference`, optional Phase 6 `JobDescriptionAnalysis`, and non-stale `ResumeIntelligence` supporting context.

## 1. Module Organization

All evaluation logic resides under `backend/apps/jobs/` outside views and serializers:

- **`evaluation_evidence.py`**: Builds `CandidateEvidenceSnapshot` (verified profile facts, non-overlapping merged experience durations, education tiers, active certifications, conflict flags, and unverified resume hints) and `JobEvidenceSnapshot` (mandated vs. preferred vs. unknown criteria). Excludes candidate PII (`full_name`, `email`, `phone`) and excludes location everywhere.
- **`eligibility.py`**: Produces independent `eligible`, `ineligible`, or `unknown` outcomes for mandatory requirements (`education`, `minimum experience`, `compulsory technical skills`, `certifications`, `additional_conditions`). Preferred criteria never cause ineligibility; missing or conflicting candidate facts mark `unknown` with clarification flags rather than failing.
- **`suitability.py`**: Evaluates 11 weighted factors summing to `100` using central `SUITABILITY_FACTOR_WEIGHTS` (`SCORING_CONFIG_VERSION = "score-v1"`). Unknown factors are excluded from `evaluated_weight` and `suitability_score = (earned_points / evaluated_weight) * 100`.
- **`priority.py`**: Computes actionable application priority (`high`, `medium`, `low`, `not_actionable`) separately from suitability using central `PRIORITY_CONFIG` (`PRIORITY_CONFIG_VERSION = "prio-v1"`). Ineligible and `unknown`-eligibility jobs always receive `not_actionable` (`0.00` priority score).
- **`evaluation_validators.py`**: Registers `job_candidate_evaluation` (`v1`) on Phase 5 `AIService`, strips PII/location from prompt inputs, and validates/scrubs AI evidence quotes against both the original JD and verified candidate corpus (`scrub_semantic_ai_response`).
- **`evaluation.py` & `tasks.py`**: Handles input/scoring version hashing, idempotent reuse (`request_job_evaluation`), graceful fallback to deterministic evaluation on AI errors, Django signal invalidation (`STATUS_STALE` when relevant profile/preference/job/resume inputs change), and Celery `evaluate_job_task`.

## 2. Suitability Factor Weights

| Factor | Weight |
|---|---:|
| Technical Skills | 25 |
| Projects & Practical Work | 15 |
| Experience | 15 |
| Education | 10 |
| Responsibilities | 10 |
| Salary Compatibility | 8 |
| Seniority Alignment | 5 |
| Employment Type | 4 |
| Certifications | 3 |
| Industry Relevance | 3 |
| Additional Requirements | 2 |
| **Total** | **100** |

**Location exclusion:** Location is strictly excluded from `eligibility`, `suitability`, `priority`, AI prompt inputs, and evaluation input-hash invalidation. Changing `preferred_locations`, `CandidateProfile.city/state/country`, or `CanonicalJob.location` does not alter scores or mark evaluations stale.

**Provisional scoring & completeness:** Missing JD fields (such as undisclosed salary) or missing candidate sections become `unknown`, contributing `0` to `evaluated_weight` instead of receiving `0` points or free points. `completeness_pct` reports `evaluated_weight` out of `100`, and `is_provisional` is marked `true` when important core factors or eligibility are `unknown` or `evaluated_weight < 75`.

## 3. Application Priority Model

`PRIORITY_CONFIG` prioritizes verified `eligible` roles across independent signals (`suitability_fit: 40`, `role_preference_match: 25`, `completeness_confidence: 15`, `salary_readiness: 10`, `employment_type_match: 5`, `application_readiness: 5`):

- `ineligible` -> `not_actionable` (`0.00`), regardless of suitability score.
- `unknown` eligibility -> `not_actionable` (`0.00`), awaiting clarification.
- `eligible` with `priority_score >= 75`, `completeness_pct >= 65`, and non-provisional -> `high`.
- `eligible` with `priority_score >= 50` (or provisional high fits) -> `medium`.
- Otherwise `eligible` -> `low`.

## 4. API Endpoints & UI Integration

All endpoints require authentication and enforce `user=request.user` ownership:

- `POST /api/jobs/<uuid:job_id>/evaluate/` — Queue async Celery evaluation (`202`) or reuse an unchanged valid evaluation (`200`, `reused: true`). Supports `{"refresh": true}`.
- `GET /api/jobs/<uuid:job_id>/evaluation/` — Retrieve full factor-level assessments, eligibility checks, evidence sources, priority reasoning, and live staleness state (`is_stale`, `stale_reasons`).
- `POST /api/jobs/<uuid:job_id>/evaluation/retry/` — Retry a failed, stale, or timed-out evaluation (`202`).
- `GET /api/jobs/evaluations/` — Paginated evaluation list supporting validated filters (`eligibility`, `priority`, `status`, `min_score`, `max_score`, `q`).
- `GET /api/jobs/discovered/` — Returns nested `evaluation_summary` and supports `eligibility`, `priority`, `min_score`, and `evaluation_status` filters.

UI integration: `/jobs/discover/` renders eligibility/suitability/provisional/priority badges, evaluation filters, one-click `Evaluate Fit` / `Re-evaluate` actions, and the full factor-breakdown modal.
