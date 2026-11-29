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

## Phase 2 – creator and source management

- [ ] Creator CRUD API (+ permission contact records), audit
- [ ] Source CRUD API with type-specific config validation (RSS URL, creator API, partner feed, manual)
- [ ] Licence CRUD + evidence upload (validated file types, size limits, SHA-256)
- [ ] Manual source-video registration
- [ ] Role checks: editors manage sources; rights managers manage licences
- [ ] Tests: creator registration, source registration, licence CRUD, permissions

## Phase 3 – discovery and duplicate detection

- [ ] Celery app, queues (`default`, `media`), Beat schedule in Asia/Kolkata
- [ ] RSS connector (feedparser, conditional GET, timeouts, size limits)
- [ ] Creator-API / partner-feed connector interface + JSON feed implementation
- [ ] Duplicate detection: (source, external_id), normalised-metadata fingerprint, perceptual hash
- [ ] Title translation (via AI interface; fake in tests), categorisation, educational score
- [ ] Daily selection ≤ `DAILY_SOURCE_SELECTION_LIMIT`, never filled with ineligible items
- [ ] Tests: RSS discovery, duplicates, translation, daily limit

## Phase 4 – rights verification engine

- [ ] Rights engine with per-check results and engine version; immutable `rights_checks`
- [ ] Licence lifecycle: verify, expire (scheduled), revoke
- [ ] Pre-production and pre-publish checks
- [ ] `copyright_complaints` table + complaint intake + emergency takedown workflow
- [ ] Tests: verification, expired rejection, missing permission, derivative rights, territory, revocation

## Phase 5 – AI translation, research, script generation

- [ ] AI provider interface (OpenAI implementation, structured outputs)
- [ ] Whisper transcription of permitted source audio
- [ ] Translation, fact extraction, inaccurate-claim flags
- [ ] Fact-check with references; reject unsupported/misleading claims
- [ ] Original script generation (hook/body/conclusion), source-similarity guard
- [ ] Human review step option before narration
- [ ] Tests with fake provider

## Phase 6 – narration, rendering, thumbnails

- [ ] TTS interface (male/female voices, styles, speed)
- [ ] S3 storage service
- [ ] FFmpeg render: 1080×1920 short, 1920×1080 long, intro/outro, subtitles (SRT/VTT, burned-in option)
- [ ] Only licensed footage + original graphics; no crop/mirror of source
- [ ] Thumbnail generator with branding
- [ ] Tests (small real FFmpeg renders)

## Phase 7 – YouTube and Facebook publishing

- [ ] OAuth connection flows (Google, Meta) storing encrypted tokens
- [ ] YouTube resumable upload, Shorts/long, thumbnails, privacy
- [ ] Meta Page video + Reels publishing, cover images
- [ ] Job state machine, rights re-check, idempotency, transient vs permanent errors, backoff
- [ ] Private/unlisted default; public only with global + account switches
- [ ] Tests with mocked HTTP: publishing, duplicate prevention, failed upload recovery
- [ ] Live verification with your credentials (requires your go-ahead)

## Phase 8 – dashboard and analytics

- [ ] React + TS + Tailwind dashboard, 13 pages per spec
- [ ] YouTube Analytics API + Meta Insights collection, daily/monthly reports
- [ ] Tests: analytics collection

## Phase 9 – testing and security hardening

- [ ] Coverage review, security review, dependency audit
- [ ] File validation (magic bytes), upload limits across endpoints

## Phase 10 – VPS deployment

- [ ] Compose: worker, beat, frontend, Nginx with HTTPS (Let's Encrypt)
- [ ] Deployment guide, backups cron, log rotation, monitoring
