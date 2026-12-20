# HireFlow

Job discovery, fit evaluation, and application automation platform built as a modular Django monolith with isolated background and browser workers.

Current status: **Phase 11 (Two-Stage Batch Automation & Reporting)**. Includes email OTP authentication, Candidate Profile management, Resume Library with background PDF/DOCX processing and Resume Intelligence, Job Preferences, encrypted Portal Connection and Portal Resume State management, a centralized Gemini/Groq AI service, structured Job Description Analysis, source-modular Job Discovery, candidate-job eligibility/suitability/priority scoring, job-specific resume recommendation and preparation, hash-bound execution authorization, isolated Playwright execution (`browser_worker/`), strict submission verification, and two-stage batch orchestration & reporting (`/jobs/batches/`) without persistent application history.

## Stack

- **Backend & API:** Python 3.13, Django 6, Django REST Framework
- **Database:** PostgreSQL 18
- **Background Tasks & Broker:** Celery, Redis (isolated local instance on port `6380`)
- **Resume Parsing & Storage:** PyMuPDF, python-docx, private local storage / Supabase Storage
- **Browser Automation:** Playwright (isolated `browser_worker/` environment)
- **Frontend:** HTML, CSS, JavaScript (Django templates)

## Repository Structure

```text
HireFlow/
├── backend/
│   ├── apps/               # Future domain apps
│   ├── config/             # Django settings, URLs, Celery app, ASGI/WSGI
│   ├── manage.py
│   └── requirements.txt
├── browser_worker/
│   ├── README.md
│   ├── handlers.py
│   ├── requirements.txt
│   ├── runner.py
│   └── verify_setup.py
├── docs/
│   ├── APPLICATION_EXECUTION.md
│   ├── APPLICATION_PREPARATION.md
│   ├── BATCH_AUTOMATION.md
│   ├── DISCOVERY_AND_CONNECTORS.md
│   ├── EVALUATION_AND_SCORING.md
│   └── SETUP.md
├── frontend/
│   ├── static/
│   │   ├── css/
│   │   └── js/
│   ├── templates/
│   └── README.md
├── scripts/
│   ├── redis.conf
│   └── start_redis.sh
├── .env.example
├── .gitignore
├── README.md
└── requirements.txt
```

## Prerequisites

- Python 3.13
- PostgreSQL 18 (configured in `.env`; local dev uses port `5433`)
- Redis (`redis-server` and `redis-cli` on `PATH`)

## Quick Start

1. **Configure environment variables:**

   ```bash
   cp .env.example .env
   ```

   Set `DJANGO_SECRET_KEY`, `POSTGRES_PORT`, and `POSTGRES_PASSWORD` in `.env`.

2. **Create the PostgreSQL role and database (`hireflow_db`):**

   ```sql
   CREATE ROLE hireflow WITH LOGIN CREATEDB PASSWORD 'change-me-locally';
   CREATE DATABASE hireflow_db OWNER hireflow;
   REVOKE ALL ON DATABASE hireflow_db FROM PUBLIC;
   ```

3. **Install backend dependencies and run migrations:**

   ```bash
   python3.13 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   python backend/manage.py check
   python backend/manage.py migrate
   python backend/manage.py test
   ```

4. **Start Django:**

   ```bash
   python backend/manage.py runserver
   ```

   Verify `http://127.0.0.1:8000/` (Overview), `/login/`, `/profile/`, `/resumes/`, `/jobs/discover/`, `/jobs/batches/`, `/jobs/analyze/`, `/preferences/`, `/portals/`, `/ai/`, and `/api/health/`.

5. **Start isolated Redis and Celery:**

   ```bash
   ./scripts/start_redis.sh --daemonize yes
   redis-cli -p 6380 ping
   celery --workdir backend -A config worker -l info
   ```

   For scheduled job discovery, run Celery Beat as well:

   ```bash
   celery --workdir backend -A config beat -l info
   ```

6. **Set up the isolated browser worker:**

   ```bash
   python3.13 -m venv browser_worker/.venv
   source browser_worker/.venv/bin/activate
   pip install -r browser_worker/requirements.txt
   playwright install chromium
   python browser_worker/verify_setup.py
   ```

## Phase 6–11 Features

- **Resume Intelligence (`/resumes/`):** Runs AI analysis on extracted resume text (via Celery and the central `AIService`), separating explicit findings, AI observations, and unverified profile comparison highlights (`matching`, `missing from profile`, `absent from resume`, `conflicts`, `clarifications`).
- **Job Description Analysis (`/jobs/analyze/`):** Extracts structured requirements from pasted or connector-supplied job descriptions (`mandatory`, `preferred`, `informational`, `unknown`) with supporting evidence quotes, deduplicates repeated descriptions per user, and preserves missing details as `unknown`.
- **Job Discovery and Connectors (`/jobs/discover/`):** Discovers listings asynchronously from modular sources (`remotive` public API and `company_portal` Greenhouse/Lever/JSON-LD boards, plus user-assisted session status for `naukri` and honest unsupported indicators for `wellfound`, `instahyre`, `linkedin`, and `indeed`), deduplicates jobs across portals, preserves missing fields as unknown, and tracks discovery sources separately from resolved application destinations. See [docs/DISCOVERY_AND_CONNECTORS.md](docs/DISCOVERY_AND_CONNECTORS.md).
- **Eligibility, Suitability & Application Priority Scoring (`/jobs/discover/`):** Independently evaluates mandatory eligibility (`eligible`, `ineligible`, `unknown`), 11-factor normalized suitability scores with completeness/provisional indicators, verified evidence citations, and location-free application priority (`high`, `medium`, `low`, `not_actionable`). See [docs/EVALUATION_AND_SCORING.md](docs/EVALUATION_AND_SCORING.md).
- **Resume Selection & Application Preparation (`/jobs/<id>/prepare/`):** Recommends the strongest processed library resume for each role (excluding location), tracks portal profile resume state separately with user confirmation (`/portals/`), generates optional verifiable tailored resume proposals requiring approval before download, maps verified profile fields and sensitive declarations, and drafts grounded screening answers with strict readiness gates. See [docs/APPLICATION_PREPARATION.md](docs/APPLICATION_PREPARATION.md).
- **Application Submission & Verification (`/jobs/<id>/prepare/`):** Revalidates Phase 9 readiness, binds authorization to an exact SHA-256 content hash (invalidating approval on any material edit), dispatches isolated Playwright execution via `browser_worker/` (supporting public Greenhouse/Lever ATS forms and conditional employer forms while honestly refusing unsupported portals), pauses cleanly on CAPTCHA/MFA/session expiry/missing fields, verifies explicit submission evidence (`confirmed`, `failed`, `uncertain`, `pending_approval`, `skipped`), blocks blind retries on uncertain outcomes, and automatically expires temporary execution records without storing persistent application history. See [docs/APPLICATION_EXECUTION.md](docs/APPLICATION_EXECUTION.md).
- **Two-Stage Batch Automation & Reporting (`/jobs/batches/`):** Orchestrates scheduled or manual discovery, deduplication, Phase 8 filtering (excluding `ineligible` and `unknown` jobs), rule-bounded Stage 1 submissions respecting atomic daily/batch/concurrency caps, derived non-double-counted Stage 2 batch reports, Stage 2 remaining-job actions (`apply-all`, `apply-selected`, `skip-remaining`) with fresh safety/session/hash revalidation, worker crash recovery, and safe TTL cleanup protecting unresolved/uncertain records. See [docs/BATCH_AUTOMATION.md](docs/BATCH_AUTOMATION.md).

## Troubleshooting

- **PostgreSQL port mismatch:** Update `POSTGRES_PORT` in `.env` to match your local PostgreSQL instance.
- **Redis startup fails on default port `6379`:** Use `./scripts/start_redis.sh --daemonize yes`, which binds an isolated Redis instance on `127.0.0.1:6380`.

See [docs/SETUP.md](docs/SETUP.md) for detailed configuration and troubleshooting notes.
