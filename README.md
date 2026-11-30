# CCIPA – China Content Intelligence & Publishing Automation

CCIPA discovers educational videos from **licensed** Chinese creators and permitted feeds,
produces original English adaptations (script, narration, subtitles, thumbnails, 9:16 and 16:9
renders) and publishes them to a YouTube channel and a Facebook Page through official APIs.
Rights compliance, factual accuracy and security take priority over the daily volume target.

> **Status: all 10 phases built.** Authentication and roles; creators, sources, licences;
> daily discovery; the rights engine with complaints and takedowns; content production
> (transcription, translation, original scripts, fact-checking, human review, narration and
> rendering); YouTube / Facebook publishing; analytics and the dashboard; security hardening
> and CI; and the Docker + Nginx + HTTPS deployment are working and tested with mocked APIs.
> The live OpenAI, YouTube and Meta APIs have **not** yet been verified with real credentials.
> See [`docs/DEVELOPMENT_CHECKLIST.md`](docs/DEVELOPMENT_CHECKLIST.md),
> [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Repository layout

```
backend/        FastAPI app (app/), Alembic migrations, tests
frontend/       React + TypeScript + Tailwind dashboard (Phase 8)
docker/         Dockerfiles
deploy/         Nginx (HTTPS) and certbot configuration for the server
scripts/        server scripts: certificate setup, backup/restore, monitoring
docs/           architecture, deployment guide, security notes, development checklist
storage/        local media scratch space (git-ignored)
```

## Easiest: one-click local run (Windows, macOS, Linux)

You need only Python 3.12 or newer ([python.org](https://www.python.org/downloads/); on
Windows tick **"Add python.exe to PATH"**).

* **Windows:** double-click `run-local.bat` in the `ccipa` folder.
* **macOS / Linux:** `python3 run_local.py`

The first run installs everything into `backend/.venv` and writes `backend/.env` with fresh
secret keys. It asks where to keep data: **quick trial** (a local SQLite file, nothing to
install) or **PostgreSQL**. It then creates the tables, asks you for the first admin
account, offers to load **demo data** (one made-up video taken through every stage), starts
CCIPA and opens the dashboard at http://localhost:8000/app/. Later runs skip what is done.

The local `.env` uses `AI_PROVIDER=demo` and `PUBLISHING_MODE=sandbox`: offline stand-ins
for OpenAI and the YouTube / Facebook APIs, so a trial never calls an external service or
uploads anything. Demo output is labelled DEMO and can never be published for real. To load
the demo data later: `python -m app.cli demo-seed` (from `backend/`, with the venv's Python).

Quick-trial (SQLite) mode is for trying CCIPA on your own computer only. The application
refuses to start with SQLite when `ENVIRONMENT=production`, and the automated tests run on
PostgreSQL.

## Quick start (local, manual, without Docker)

Requirements: Python 3.12 or 3.13, PostgreSQL 16.

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate          # Windows Git Bash: source .venv/Scripts/activate
                                   # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt

cp ../.env.example .env          # then edit: DATABASE_URL, SECRET_KEY, TOKEN_ENCRYPTION_KEYS
alembic upgrade head
python -m app.cli create-admin --email you@example.com --name "Your Name"
python -m uvicorn app.main:app --reload
```

Open http://localhost:8000/docs for the interactive API.

## Quick start (Docker Compose)

```bash
cp .env.example .env             # set POSTGRES_PASSWORD, REDIS_PASSWORD, SECRET_KEY, TOKEN_ENCRYPTION_KEYS
docker compose up -d --build     # migrations run automatically on api start
docker compose exec api python -m app.cli create-admin --email you@example.com --name "You"
curl http://127.0.0.1:8000/health/ready
```

The API binds to `127.0.0.1:8000` only. For a server with a domain, Nginx and Let's Encrypt
HTTPS, follow [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Running tests

Tests use a real PostgreSQL database (they build it from the Alembic migrations) and never
call external services.

```bash
createdb ccipa_test
export TEST_DATABASE_URL=postgresql+psycopg://USER:PASS@localhost:5432/ccipa_test
cd backend && pytest
ruff check app tests migrations && ruff format --check app tests
```

## Environment variables

All configuration is environment-based; see [`.env.example`](.env.example) for the full,
commented list. The important ones now:

| Variable | Purpose |
|---|---|
| `ENVIRONMENT` | `production` enforces a real `SECRET_KEY`, encryption keys, `DEBUG=false` and explicit `TRUSTED_HOSTS`, and disables `/docs` |
| `DATABASE_URL` | SQLAlchemy URL (`postgresql+psycopg://…`) |
| `REDIS_URL` | rate limiting across workers (required in production); Celery broker later |
| `SECRET_KEY` | JWT signing key (≥ 32 chars) |
| `TOKEN_ENCRYPTION_KEYS` | Fernet key(s) encrypting OAuth tokens at rest; comma-separate for rotation |
| `ACCESS_TOKEN_EXPIRE_MINUTES` / `REFRESH_TOKEN_EXPIRE_DAYS` | token lifetimes |
| `MAX_FAILED_LOGINS` / `LOCKOUT_MINUTES` | account lockout policy |
| `LOGIN_RATE_LIMIT_PER_MINUTE` / `API_RATE_LIMIT_PER_MINUTE` | per-IP limits |
| `ALLOW_PUBLIC_PUBLISHING` | global kill-switch; while `false`, uploads are forced private |
| `DAILY_SOURCE_SELECTION_LIMIT` | hard cap on daily selections (0–5) |
| `LOCAL_STORAGE_ROOT` | where licence evidence and media are stored (local backend) |
| `MAX_EVIDENCE_UPLOAD_BYTES` | maximum licence-evidence file size |
| `CCIPA_SOURCE_*` | credentials for creator/partner APIs, referenced by name in a source's `credentials_env_var` |

## API

| Method | Path | Who |
|---|---|---|
| GET | `/health`, `/health/ready` | public |
| POST | `/api/v1/auth/login` (form: `username`=email, `password`) | public, rate limited |
| POST | `/api/v1/auth/refresh` | refresh token |
| POST | `/api/v1/auth/logout` | any user (revokes all their tokens) |
| GET | `/api/v1/auth/me` | any user |
| POST | `/api/v1/auth/change-password` | any user |
| GET/POST | `/api/v1/users` | admin |
| GET/PATCH | `/api/v1/users/{id}` | admin |
| GET | `/api/v1/creators`, `/creators/{id}` | any user |
| POST/PATCH | `/api/v1/creators`, `/creators/{id}` | editor, rights manager |
| GET | `/api/v1/sources`, `/sources/{id}` | any user |
| POST/PATCH | `/api/v1/sources`, `/sources/{id}` | editor |
| GET | `/api/v1/source-videos`, `/source-videos/{id}` | any user |
| POST | `/api/v1/source-videos` (manual registration) | editor |
| GET | `/api/v1/licences`, `/licences/{id}` | any user |
| POST/PATCH | `/api/v1/licences`, `/licences/{id}` | rights manager |
| POST/GET | `/api/v1/licences/{id}/evidence` | rights manager |
| POST | `/api/v1/licences/{id}/verify` · `/block` · `/reopen` · `/revoke` | rights manager |

| POST | `/api/v1/sources/{id}/scan` (scan one source now) | editor |
| POST | `/api/v1/discovery/run/{scan\|analyse\|select\|all}` | admin |
| GET | `/api/v1/discovery/today` (today's selection, status counts) | any user |

Admins can do everything. Licence status can only change through the action endpoints; new
licences always start `PENDING`.

Roles: `admin`, `rights_manager`, `editor`, `viewer`.

## Daily discovery (Phase 3)

| Time (Asia/Kolkata) | Stage | What it does |
|---|---|---|
| 06:00 | scan | Fetches every active RSS / creator-API / partner-feed source, stores new videos, skips known ones, flags reposts as duplicates |
| 07:00 | analyse | Translates titles/descriptions, assigns a category and educational score, rejects off-topic, political, sensational, stale or low-reliability items |
| 08:00 | rights + select | Marks videos ELIGIBLE only with a verified, valid licence granting translation, editing, derivative works and a platform; then selects at most 5 per day |

* With Docker Compose, the `worker` and `beat` services run this automatically.
* Without Celery (e.g. the one-click local run), trigger stages yourself:
  `POST /api/v1/discovery/run/all` in the docs page, or `python -m app.cli discover`.
* Analysis needs an AI provider: set `AI_PROVIDER=openai`, `OPENAI_API_KEY` and `OPENAI_MODEL`.
  Until then new videos wait in `discovered`. The OpenAI integration has **not yet been
  tested against the live API**.
* The fetcher only uses each source's normal, authorised endpoint: it never logs in, solves
  CAPTCHAs or retries around a 401/403/429. Hosts resolving to private addresses are refused.

## Content production (Phase 5)

| Time (Asia/Kolkata) | Stage | What it does |
|---|---|---|
| 09:00 | prepare | For each SELECTED video: pre-production rights check, licensed source media (partner media URL or manual upload), transcription, translation, key facts, then an original SHORT (~50 s) and LONG (~6 min) script |
| 10:00 | fact-check | Extracts every claim, researches it with references, verifies the reference URLs itself, regenerates once avoiding failed claims, then sends scripts to human review (or FACT_CHECK_FAILED) |

* Review endpoints: `GET /api/v1/content/{id}`, `POST /api/v1/scripts/{id}/approve|reject`,
  `PATCH /api/v1/scripts/{id}` (saves a new version that is fact-checked again).
* Upload licensed source media: `POST /api/v1/source-videos/{id}/media`.
* Run a stage now: `POST /api/v1/production/run/{prepare|fact_check}` (admin).
* `AI_PROVIDER=demo` runs everything offline with placeholder text marked DEMO, for trying the
  flow locally; demo content can never be published.

## Narration and rendering (Phase 6)

From 11:00 (every 30 minutes until 21:00) content whose SHORT and LONG scripts are approved is
narrated and rendered: a 1080×1920 short (max 60 s) and a 1920×1080 long video built from
original scene graphics, with intro, attribution outro, burned-in captions, SRT/VTT files and
thumbnails. Preview with `GET /api/v1/content/{id}/assets` and
`GET /api/v1/media-assets/{asset_id}/file`. Run now: `POST /api/v1/production/run/render`.

## Publishing (Phase 7)

1. Connect accounts (admin): `GET /api/v1/oauth/youtube/start` or `/oauth/facebook/start`
   returns the official consent URL. Register these redirect URIs in Google Cloud / Meta:
   `{PUBLIC_BASE_URL}/api/v1/oauth/youtube/callback` and `.../oauth/facebook/callback`.
2. `POST /api/v1/content/{id}/publish` schedules SHORT and LONG uploads to the next free
   slots (13:00, 15:00, 17:00, 19:00, 21:00 by default). Uploads are **private** unless
   `ALLOW_PUBLIC_PUBLISHING=true` *and* the account has `public_publishing_enabled`.
3. Due jobs run every 5 minutes (or `POST /api/v1/publishing/run`). Before each attempt the
   rights engine re-checks the licence for that platform; public uploads need WORLDWIDE.
4. Track jobs with `GET /api/v1/publishing-jobs`; cancel or retry failed ones.

`PUBLISHING_MODE=sandbox` replaces both platforms with an offline stand-in (create accounts
with `POST /api/v1/platform-accounts/sandbox`), so the flow can be tried without any account.

## Dashboard and analytics (Phase 8)

Open **http://localhost:8000/** (redirects to `/app/`) and sign in. The 13 pages cover
discovery, creators, sources, licences, rights checks, complaints, content review, videos,
publishing, channels, analytics and admin; see [`frontend/README.md`](frontend/README.md).
Analytics are collected daily at 23:30 from the YouTube Analytics API and Facebook video
insights (`POST /api/v1/analytics/collect` to run now); reports export to CSV.

## Security

See [`docs/SECURITY.md`](docs/SECURITY.md) for the threat model, controls and the
operational checklist. CI (`.github/workflows/ci.yml`) runs lint, tests with coverage,
migration checks, the dashboard build check and dependency audits on every pull request.

## Compliance principles

* Content is only used under a recorded licence that explicitly grants the intended use.
  Anything missing or ambiguous is blocked automatically.
* Discovery uses RSS, authorised APIs and manual registration only — no bypassing logins,
  CAPTCHAs, DRM or platform restrictions.
* Publishing uses the YouTube Data API v3 and Meta Graph API with OAuth; uploads default to
  private until you enable public publishing.
* Integrations are reported as working only after testing against the real API with your
  credentials.
