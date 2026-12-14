# Application Preparation & Resume Selection (Phase 9)

Phase 9 adds job-specific resume recommendation, honest portal resume awareness, optional verifiable resume tailoring, verified field mapping, grounded application answer drafting, and strict pre-submission readiness checks.

HireFlow intentionally stops at application preparation in this phase: no automated portal submission, button clicking, or persistent application history exists yet.

## 1. Resume Recommendation

Evaluates all processed (`completed`) resumes in the user's Resume Library for a target `CanonicalJob` using configurable weights in `backend/apps/jobs/resume_recommendation.py` (`RECOMMENDATION_FACTOR_WEIGHTS`, totaling 100 points):

- `technical_skills` (24)
- `experience` (16)
- `projects` (14)
- `responsibilities` (12)
- `education` (10)
- `certifications` (6)
- `seniority` (6)
- `completeness` (6)
- `evidence_freshness` (6)

Location is excluded from recommendation scoring and staleness signatures. Resumes still `pending_processing`, `processing`, or `failed` are excluded and reported transparently alongside alternatives. If no completed resume meets the minimum fit threshold (`35.0`), the recommendation returns `no_suitable_resume`. Resumes with unreviewed extractions or unverified profile conflicts surface explicit warnings (`has_unverified_warnings`).

## 2. Portal Resume Awareness

Portal profile resume state (`apps.portals.models.PortalResumeState`) is tracked independently from the HireFlow Resume Library:

- External company ATS sites (`employer_career_page` / `external_ats` / `company_portal`) accept per-application resume selection and report `not_applicable`.
- Job boards without an authorized API to inspect profile resumes (`naukri`, `wellfound`, `instahyre`, `linkedin`, `indeed`) report `unknown` or `requires_user_action` until the user explicitly confirms which resume is active on that portal via `/api/portals/<portal_id>/resume-state/confirm/`.
- HireFlow never claims a portal resume is verified automatically without support, and never replaces a remote portal resume automatically. Mismatches block preparation readiness until resolved.

## 3. Optional Resume Tailoring

Generated asynchronously via `TailoredResume` (`backend/apps/jobs/resume_tailoring.py`) using the `resume_tailoring:v1` prompt (or deterministic section reordering fallback when AI is unavailable):

- Allowed operations are limited to reordering existing skills, prioritizing relevant verified experiences and projects, and refining wording without changing facts.
- Any AI-proposed skill, organization, or certification absent from verified candidate records and reviewed source resume text is stripped and recorded in `evidence_warnings`.
- Approving (`POST /api/tailored-resumes/<id>/approve/`) computes a SHA-256 content hash (`approved_content_hash`) and stores an application-ready Word (`.docx`) artifact via `get_resume_storage()` without touching the original `Resume`.
- Approved downloads (`GET /api/tailored-resumes/<id>/download/?export=docx|pdf|txt`) support formatted `.docx` (default), multi-page selectable `.pdf` via PyMuPDF, and `.txt` plain-text preview, enforcing ownership, approval hash validation (`409` on unapproved/edited drafts), and `X-Content-Type-Options: nosniff` / `Cache-Control: private, no-store` headers.
- Editing a proposal clears prior approval until re-approved; rejecting returns preparation cleanly to the original selected library resume.

## 4. Field Mapping, Answer Drafting & Readiness Rules

`ApplicationPreparation` (`backend/apps/jobs/preparation.py`) coordinates:

- `ApplicationFieldMapping`: maps verified `CandidateProfile` fields, confirmed extractions (`is_user_reviewed=True`), and `JobPreference` details; detects conflicts without overwriting `CandidateProfile`; marks location strictly as form-requested metadata; keeps sensitive declarations (`work_authorization`, `visa_sponsorship`, `background_check_consent`, `legal_attestation`) empty until entered and approved by the user, requiring them for readiness only when requested by the job.
- `ApplicationAnswer`: drafts concise answers via `application_answer_drafting:v1` or verified rule-based summaries, returns `needs_clarification` when verified profile facts are lacking, keeps sensitive legal questions blank until manually answered/approved, and clears prior approval whenever edited or regenerated.
- **Strict Readiness Rules**: `ApplicationPreparation` becomes `ready` only when eligibility is `eligible`, a suitable resume (or approved tailored version) is selected, required fields are valid, zero unresolved conflicts remain, any job-requested sensitive declarations (or user-filled sensitive entries) are approved, portal resume alignment is confirmed or `not_applicable`, and required answers are clarified and approved.
