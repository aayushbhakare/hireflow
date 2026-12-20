# Local Development Setup

## Prerequisites

- Python 3.13
- PostgreSQL 18 (local instance running on port `5433` or your configured port)
- Redis (`redis-server` and `redis-cli` installed)

## 1. Environment File

Copy `.env.example` to `.env` and fill in `DJANGO_SECRET_KEY`, `POSTGRES_PASSWORD`, and `POSTGRES_PORT`:

```bash
cp .env.example .env
```

Leave `GEMINI_API_KEY`, `GROQ_API_KEY`, and `SUPABASE_*` blank until later phases require them.

For email verification and password reset OTPs in local development, leaving `EMAIL_HOST_USER` and `EMAIL_HOST_PASSWORD` blank uses Django's console email backend. Add your Gmail address and App Password in `.env` to send via Google SMTP (required in production).

For portal session encryption, leaving `PORTAL_ENCRYPTION_KEY` blank in local development derives a domain-separated Fernet key from `DJANGO_SECRET_KEY`. Set an explicit Fernet key in production (required):

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Uploaded resumes are stored privately under `private_storage/` locally when `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `SUPABASE_STORAGE_BUCKET` are left blank, or in Supabase Storage when all three are configured.

## 2. PostgreSQL Database

Verify your PostgreSQL server is accepting connections (for example on port `5433`), then create the dedicated role and database matching `.env`:

```sql
CREATE ROLE hireflow WITH LOGIN CREATEDB PASSWORD 'change-me-locally';
CREATE DATABASE hireflow_db OWNER hireflow;
REVOKE ALL ON DATABASE hireflow_db FROM PUBLIC;
```

`CREATEDB` is granted locally only so `python backend/manage.py test` can create and tear down its temporary `test_hireflow_db` database. Use `NOCREATEDB` for non-test / production database roles.

Check connectivity:

```bash
psql -h 127.0.0.1 -p 5433 -U hireflow -d hireflow_db -c "SELECT current_database();"
```

## 3. Backend Virtual Environment

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
```

Apply initial migrations and run checks:

```bash
python backend/manage.py check
python backend/manage.py migrate
python backend/manage.py test
```

Start the Django server:

```bash
python backend/manage.py runserver
```

Endpoints and pages available:

- `http://127.0.0.1:8000/` (Overview)
- `http://127.0.0.1:8000/login/`, `/register/`, `/verify-email/`, `/reset-password/` (Auth)
- `http://127.0.0.1:8000/profile/` (Candidate Profile)
- `http://127.0.0.1:8000/resumes/` (Resume Library & Resume Intelligence)
- `http://127.0.0.1:8000/jobs/discover/` (Job Discovery, Eligibility, Suitability & Priority — see [DISCOVERY_AND_CONNECTORS.md](DISCOVERY_AND_CONNECTORS.md), [EVALUATION_AND_SCORING.md](EVALUATION_AND_SCORING.md), [APPLICATION_PREPARATION.md](APPLICATION_PREPARATION.md), and [APPLICATION_EXECUTION.md](APPLICATION_EXECUTION.md))
- `http://127.0.0.1:8000/jobs/analyze/` (Job Description Analysis)
- `http://127.0.0.1:8000/preferences/` (Job Preferences)
- `http://127.0.0.1:8000/portals/` (Portal Connections)
- `http://127.0.0.1:8000/ai/` (Central AI Provider Status & Usage)
- `http://127.0.0.1:8000/api/health/`

## 4. Isolated Redis and Celery

HireFlow runs its own Redis instance on `127.0.0.1:6380` via `scripts/redis.conf` (keeping runtime files in `.redis/` and avoiding conflicts with a global `6379` Redis service).

Start Redis in the background and check connectivity:

```bash
./scripts/start_redis.sh --daemonize yes
redis-cli -p 6380 ping
```

Start a Celery worker from the repository root (with `.venv` activated):

```bash
celery --workdir backend -A config worker -l info
```

For scheduled job discovery and hourly temporary execution cleanup (`CELERY_BEAT_SCHEDULE`), also run Celery Beat in a second terminal:

```bash
celery --workdir backend -A config beat -l info
```

To stop the isolated Redis instance later:

```bash
redis-cli -p 6380 shutdown
```

For non-local deployments, enable Redis authentication (`requirepass`/ACLs) and TLS (`rediss://`).

## 5. Browser Worker (Playwright)

Playwright runs in its own virtual environment separate from the Django backend:

```bash
python3.13 -m venv browser_worker/.venv
source browser_worker/.venv/bin/activate
pip install -r browser_worker/requirements.txt
playwright install chromium
python browser_worker/verify_setup.py
python browser_worker/tests_worker.py
```

## 6. Production Hardening Notes

When deploying with `DJANGO_SETTINGS_MODULE=config.settings.production`:

- Restrict `.env` permissions locally (`chmod 600 .env`).
- Set `DJANGO_CSRF_TRUSTED_ORIGINS` (for example `https://hireflow.example.com`) and `DJANGO_NUM_PROXIES` to the number of trusted reverse proxies in front of Django (`0` when direct so spoofed `X-Forwarded-For` headers cannot bypass rate limits).
- Production uses `REDIS_URL` for shared DRF throttling (`django.core.cache.backends.redis.RedisCache`).
- Configure `AI_USER_RATE_LIMIT_PER_MINUTE` and `AI_USER_DAILY_REQUEST_LIMIT` alongside the global `AI_RATE_LIMIT_PER_MINUTE` and `AI_DAILY_REQUEST_LIMIT` caps to keep per-user AI usage bounded.

## 7. Frontend Build (React + Vite + Tailwind)

Django serves the compiled React SPA from `frontend/dist/`.

```bash
cd frontend
npm install
npm run build
```

For local hot-reload development, run Django on port `8000` and Vite on port `5173` (which proxies `/api` requests to `http://127.0.0.1:8000`):

```bash
cd frontend
npm run dev
```
