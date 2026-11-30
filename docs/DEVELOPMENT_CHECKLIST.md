# CCIPA development checklist

Status key: `[x]` done and tested · `[~]` in progress · `[ ]` not started.
Work resumes from the first unchecked item. Working code is never replaced by stubs.

## Phase 1 – structure, database, API, authentication  ✅ complete (2026-11-29)

- [x] Project layout per spec (`backend/`, `frontend/`, `docker/`, `scripts/`, `docs/`, `storage/`)
- [x] Settings from environment with production safety guards
- [x] SQLAlchemy models for all 18 tables, constraints, indexes, relationships
- [x] Alembic migration `0001` (upgrade + downgrade verified; models == migrations check in tests)
- [x] Encrypted OAuth token column type (Fernet, key rotation)
- [x] FastAPI app: health/readiness, structured errors, request IDs, JSON logging
- [x] Security middleware: headers, CSP, HSTS (prod), trusted hosts, body-size limit, API rate limit
- [x] Auth: argon2id, login (OAuth2 password), refresh, logout (revokes all tokens), me, change password
- [x] Lockout after repeated failures; per-IP login rate limit
- [x] Roles: admin, rights_manager, editor, viewer; admin-only user management; last-admin protection
- [x] Audit logging service; auth and user events audited
- [x] CLI `python -m app.cli create-admin`
- [x] Backend Dockerfile, docker-compose (postgres, redis, api), `.env.example`, backup script
- [x] 40 automated tests passing; ruff lint + format clean
- [ ] Docker image build verified (not possible in the build sandbox; verify on first VPS/dev run)

## Phase 2 – creator and source management  ✅ complete (2026-11-29)

- [x] Creator CRUD API (permission contacts, platform handle uniqueness, search, deactivate → sources deactivated)
- [x] Source CRUD API with strict, type-specific config validation (RSS, creator API, partner feed, manual)
- [x] Source credentials only by env-var reference, restricted to `CCIPA_SOURCE_*`; no inline secrets
- [x] URL safety: http(s) only, no credentials, no localhost/private/link-local/metadata hosts
- [x] Licence API: create (always PENDING), edit, evidence upload/download, verify, block, reopen, revoke
- [x] Verification rules: evidence present, not expired, territory granted, attribution text, a platform allowed
- [x] Changing terms or evidence of a VERIFIED licence returns it to PENDING; REVOKED/EXPIRED immutable
- [x] Evidence validated by magic bytes (PDF/PNG/JPEG/text), size-limited, SHA-256, integrity check on read
- [x] Local storage backend with traversal protection (S3 backend in Phase 6)
- [x] Manual source-video registration with title fingerprint + duration-tolerance duplicate flagging
- [x] Roles: editors manage sources/videos; editors + rights managers manage creators; only rights managers manage licences and download evidence
- [x] Every change audited with a field-level diff
- [x] 113 tests passing; ruff clean

## Phase 3 – discovery and duplicate detection  ✅ complete (2026-11-30)

- [x] Celery app (`default`, `media` queues), Beat schedule 06:00 / 07:00 / 08:00 Asia/Kolkata
- [x] Advisory locks so a stage never runs twice concurrently; every stage idempotent
- [x] Safe fetcher: public hosts only (DNS checked, redirects re-checked), timeouts, size cap, conditional GET
- [x] RSS/Atom connector (feedparser); JSON creator-API / partner-feed connector with `items_path` + `field_map`
- [x] Env-var credentials (bearer or custom header); never stored or logged
- [x] Scanner: skip known (source, external_id), dedupe within a batch, fingerprint duplicates across sources
- [x] Failed scans recorded per source (status, error, consecutive failures) without affecting other sources
- [x] AI provider interface + OpenAI implementation (strict JSON schema). **Not yet tested against the live API**
- [x] Analysis: translation, category, educational score, reject off-topic / flagged / low score / low reliability / stale
- [x] Discovery rights pre-check with immutable `rights_checks` rows (Phase 4 adds the full engine)
- [x] Daily selection ≤ `DAILY_SOURCE_SELECTION_LIMIT` per Asia/Kolkata day, never filled with ineligible items
- [x] Manual triggers: `POST /sources/{id}/scan`, `POST /discovery/run/{stage}`, `GET /discovery/today`, `cli discover`
- [x] Docker Compose `worker` and `beat` services; SQLite trial databases upgraded in place
- [x] 187 tests passing on Python 3.12 and 3.13; ruff clean
- [ ] Perceptual-hash duplicate detection (needs media download; Phase 6)
- [ ] Live OpenAI verification (needs your API key and go-ahead)

## Phase 4 – rights verification engine  ✅ complete (2026-11-30)

- [x] Rights engine (`app/rights/engine.py`): per-use evaluation (platform, territory, commercial, source clips, third-party assets, open complaints); most specific licence first; deny by default
- [x] Statuses VERIFIED / BLOCKED / EXPIRED / REVOKED propagate from the licence; every evaluation stored in `rights_checks`
- [x] Public uploads require WORLDWIDE distribution rights without exclusions
- [x] Discovery pre-check now uses the engine
- [x] Licence expiry job (hourly) and revocation cascade: re-assess covered videos, block content and queued jobs, make live uploads private
- [x] `copyright_complaints` + `takedown_actions` tables (migration 0003); intake, evidence, review, uphold (optional irreversible delete), reject, withdraw, emergency takedown
- [x] Takedown actions retried every 15 minutes; missing platform client flagged as manual action required
- [x] `POST /rights/evaluate`, `GET /rights/checks`, `/complaints/*` endpoints
- [x] 227 tests passing

## Phase 5 – AI translation, research, script generation ✅

- [x] Content-AI interface: OpenAI (Whisper, strict JSON schemas, Responses API web search) and an offline DEMO provider (content marked demo, never publishable). OpenAI not yet verified against the live API.
- [x] Licensed source media only: partner-feed media URL (SSRF-safe, size-capped) or manual upload (`POST /source-videos/{id}/media`, streamed, validated with FFmpeg)
- [x] Transcription of permitted source audio in 10-minute chunks (bundled FFmpeg)
- [x] Translation, key-fact extraction, questionable claims flagged and excluded from scripts
- [x] Original SHORT and LONG scripts (hook, body, conclusion, scene plan, description with attribution, tags)
- [x] Similarity guard (5-gram containment vs. translation; regenerate once, then fail)
- [x] Fact-check every script claim with references; CCIPA itself checks each URL is reachable and scores the publisher; unverifiable support is downgraded to UNCERTAIN
- [x] Regenerate once avoiding failed/uncertain claims, then FACT_CHECK_FAILED
- [x] Human review (default on): approve / reject / edit (new version, re-fact-checked); failed claims need an admin override with a reason
- [x] Pre-production rights check before any processing; blocked rights stop production
- [x] 09:00 prepare and 10:00 fact-check Celery stages + manual run endpoints
- [x] Tests with a fake AI provider and mocked HTTP (real tiny FFmpeg files)

## Phase 6 – narration, rendering, thumbnails ✅

- [x] TTS interface: OpenAI TTS (male/female voices, style instructions, speed; not yet verified live) and an offline demo tone
- [x] S3-compatible storage (AWS S3, R2, MinIO) with private, server-side-encrypted objects
- [x] Original scene graphics drawn with Pillow (no source footage; never crops or mirrors the source)
- [x] FFmpeg render: 1080×1920 SHORT (≤ 60 s enforced) and 1920×1080 LONG, intro and attribution outro, burned-in captions (switchable), SRT + VTT sidecars
- [x] Branded thumbnails (1280×720 and 1080×1920); demo renders are watermarked
- [x] Chinese creator names drawn with a CJK font when available, otherwise credited in the description
- [x] Rights re-check before rendering; 11:00–21:00 render stage (every 30 min); re-render endpoint; asset preview/download
- [x] Tests with small real FFmpeg renders

## Phase 7 – YouTube and Facebook publishing ✅

- [x] OAuth connection flows (Google, Meta) with signed short-lived state; tokens encrypted at rest and never returned by the API
- [x] YouTube resumable upload (chunked, resumable after a crash), Shorts/long, thumbnails, captions, AI-narration disclosure, made-for-kids=false
- [x] Meta Page video (resumable upload session) and Reels publishing, thumbnails, captions
- [x] Job state machine; rights re-check per platform before every attempt (public needs WORLDWIDE); idempotency; transient vs permanent errors; exponential backoff; stuck-upload recovery
- [x] Private default; public only with global + account switches, re-checked at upload time; demo content refused
- [x] Publication slots (13:00–21:00 by default), one per account per slot; due jobs every 5 min
- [x] Takedown clients registered for both platforms (make private / delete)
- [x] Offline sandbox mode (PUBLISHING_MODE=sandbox) for testing the whole flow locally
- [x] Tests with httpx MockTransport (no live calls). Live APIs not yet verified: test with private uploads on your own channel/Page first.

## Phase 8 – dashboard and analytics ✅

- [x] React 19 + TS + Tailwind 4 dashboard with 13 pages (see `frontend/README.md`), served by FastAPI at `/app/` from committed build output (no Node needed to run)
- [x] Strict CSP for the dashboard (no inline script/style, same-origin only); authenticated blob previews of videos and thumbnails
- [x] YouTube Analytics API + Facebook video insights collection (23:30, refreshes the last 3 days); sandbox synthetic metrics
- [x] Overview, summary, daily and monthly reports with CSV export (formula-injection safe); audit-log API
- [x] Offline demo analysis provider so AI_PROVIDER=demo runs the whole pipeline
- [x] Tests: analytics collection with mocked APIs, reports, dashboard serving; full pipeline exercised in a real browser (Playwright) with no console/CSP errors

## Phase 9 – testing and security hardening ✅

- [x] Coverage review: 89 %+ overall; added mocked tests for the OpenAI content/TTS providers, Google/Meta OAuth exchanges, Celery tasks and production guards
- [x] Security review (see `docs/SECURITY.md`): FFmpeg restricted to local files for untrusted input; media container signature check (playlists rejected); token redaction in logs and HTTP client request logging off
- [x] Upload limits across endpoints (general body cap, streamed media cap, evidence cap)
- [x] Dependency audit: `pip-audit` and `npm audit` clean
- [x] GitHub Actions CI: ruff (lint + format), pytest on Python 3.12/3.13 against PostgreSQL 16 with an 85 % coverage floor, `alembic check`, dashboard build up-to-date check, dependency audits

## Phase 10 – VPS deployment ✅

- [x] `docker-compose.prod.yml`: Nginx (HTTPS, HTTP/2, HTTP→HTTPS redirect, unknown hosts dropped, login rate limit, streamed media uploads) and certbot renewal; the API is no longer published on the host
- [x] Let's Encrypt bootstrap (`scripts/init_letsencrypt.sh`): ACME-only config until the certificate exists, then automatic switch to HTTPS; Nginx reloads twice a day for renewals
- [x] Worker (`default` + `media` queues) and a single beat; the dashboard is served by the API image
- [x] Container health probe that works with explicit `TRUSTED_HOSTS` (`python -m app.healthcheck`); `.dockerignore` keeps `.env` and local data out of the image
- [x] Backups of the database **and** media/evidence volume with verification and retention (`scripts/backup.sh`), and `scripts/restore.sh`
- [x] Docker log rotation for every service; `scripts/monitor.sh` (API via HTTPS, Celery ping, beat, disk, certificate expiry, optional webhook alert)
- [x] Deployment guide: `docs/DEPLOYMENT.md` (VPS, DNS, firewall, `.env`, OAuth redirect URIs, first private upload, going public)
- [x] Verified in Docker: full stack up with the production layer and a test certificate; HTTPS, redirects, host filtering, headers, rate limiting, Celery, backup → wipe → restore
- [x] CI job: shellcheck, `docker compose config`, rendered Nginx config passes `nginx -t`, image build
- [ ] Not yet verified: a real Let's Encrypt issuance on a public domain (needs your server)
