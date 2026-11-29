# CCIPA architecture

CCIPA discovers educational videos from **licensed** Chinese creators, produces original
English adaptations, and publishes them to a YouTube channel and a Facebook Page through
official APIs. This document records the design decisions that every phase builds on.

## Guiding rules

1. **Rights before throughput.** Nothing is produced or published unless the rights engine
   returns `VERIFIED` for that exact use (platform, territory, derivative, commercial).
   Missing or ambiguous data means `BLOCKED`. The daily target of five is a ceiling, never a quota.
2. **Deny by default.** Every licence permission column defaults to `false`; territories default
   to an empty list; public publishing is off globally (`ALLOW_PUBLIC_PUBLISHING=false`) and per
   account (`public_publishing_enabled=false`). Jobs default to `private`.
3. **Official channels only.** RSS, creator/partner APIs and manual registration for discovery;
   YouTube Data API v3 and Meta Graph API for publishing. No scraping behind logins, no CAPTCHA
   or DRM circumvention, no cookie-based personal-account automation.
4. **Everything is auditable.** Rights evaluations are stored as immutable `rights_checks` rows
   with per-check results and engine version; every state-changing action writes `audit_logs`.
5. **Tests never touch the outside world.** External clients sit behind interfaces with fakes.

## System overview

```
                 ┌──────────────┐  HTTPS   ┌──────────┐
 Admin browser ──┤  Nginx (TLS) ├─────────►│ React UI │ (static)
                 └──────┬───────┘          └──────────┘
                        │ /api
                 ┌──────▼───────┐         ┌──────────────┐
                 │ FastAPI (API)│◄───────►│ PostgreSQL 16│
                 └──────┬───────┘         └──────▲───────┘
                        │ enqueue                │
                 ┌──────▼───────┐                │
                 │    Redis     │ broker, rate   │
                 └──────┬───────┘ limits, locks  │
          ┌─────────────┼───────────────┐        │
   ┌──────▼─────┐ ┌─────▼──────┐  ┌─────▼──────┐ │
   │ Celery Beat│ │ Celery wkr │  │ Celery wkr │─┘
   │ (schedule) │ │ (default)  │  │ (media)    │── FFmpeg, Whisper, TTS
   └────────────┘ └─────┬──────┘  └─────┬──────┘
                        │               │
            OpenAI / YouTube / Meta   S3-compatible storage
```

* **API** – FastAPI, synchronous SQLAlchemy 2.0 sessions (psycopg3). Sync is deliberate: the
  same service layer is reused by Celery workers without an async/sync split.
* **Workers** – two queues: `default` (discovery, AI calls, publishing, analytics) and `media`
  (CPU-heavy FFmpeg/Whisper) so rendering cannot starve publishing.
* **Storage** – S3-compatible bucket; the DB stores keys + SHA-256, never blobs.

## Backend layout

| Package | Responsibility |
|---|---|
| `app/core` | settings, DB engine, JWT/argon2, Fernet encryption, middleware, errors, logging, rate limiting |
| `app/models` | SQLAlchemy models for all 18 tables |
| `app/schemas` | Pydantic request/response models |
| `app/api/v1` | HTTP routers (thin: validate, authorise, call a service, audit, commit) |
| `app/services` | business logic shared by API and tasks |
| `app/discovery` | source connectors (RSS, creator API, partner feed), dedupe, scoring |
| `app/rights` | rights engine, licence lifecycle, complaints and takedown |
| `app/ai` | transcription, translation, fact extraction, fact-check, script generation |
| `app/video` | TTS, FFmpeg render graphs (9:16 and 16:9), subtitles, thumbnails |
| `app/publishing` | YouTube and Meta clients, job state machine, retry policy |
| `app/analytics` | metrics collection and daily/monthly reports |
| `app/tasks` | Celery app, beat schedule, task wrappers |

## Content pipeline and state machines

```
SourceVideo: discovered → (duplicate | analysed) → (rejected | rights_blocked | eligible)
             eligible → selected (≤5/day) → in_production → produced

Content:     draft → transcribing → scripting → fact_checking → (fact_check_failed | awaiting_review)
             → narration → rendering → ready → publishing → published
             any → blocked | taken_down

PublishingJob: pending → scheduled → rights_check → uploading → processing → published
               rights_check → blocked          uploading → retry_wait → uploading (transient)
               uploading → failed (permanent; never auto-retried)     published → taken_down
```

One `content` row per source video (unique). Each content produces up to two master renders
(short 1080×1920, long 1920×1080) and four `publishing_jobs` (YouTube Short, Facebook Reel,
YouTube long, Facebook video). The short master is reused for both short targets and the long
master for both long targets, so 20 jobs/day need at most 10 renders.

## Rights engine (Phase 4)

Input: source video, intended use (platform, territory, format), optional third-party assets.
It resolves the most specific applicable licence (video → source → creator) and evaluates
independent checks, each recorded with pass/fail and detail:

`licence_exists`, `licence_status_verified`, `within_validity_window`, `creator_permission`,
`translation`, `editing`, `derivative_works`, `commercial_use` (if the account is monetised),
`platform_youtube` / `platform_facebook`, `territory`, `music_cleared`,
`third_party_footage_cleared`, `attribution_available` (if required), `evidence_present`.

Result: `VERIFIED` only if every check passes. `EXPIRED`/`REVOKED` propagate from the licence;
anything else is `BLOCKED`. Checks run at discovery, before production, and **again
immediately before each upload**. A periodic job expires licences and blocks pending jobs.

**Takedown workflow**: a complaint (adds a `copyright_complaints` table in the Phase 4
migration) immediately blocks queued jobs for the content, and an admin action
deletes/unpublishes live uploads through the platform APIs, sets jobs to `taken_down`, and
records everything in the audit log.

## Data model

All 18 required tables exist from migration `0001`. Highlights:

* Enums are stored as `VARCHAR` + `CHECK` constraints (easy to extend by migration).
* Deterministic constraint names via a naming convention, so migrations are stable.
* `platform_accounts.access_token/refresh_token` use an `EncryptedText` column type (Fernet,
  rotatable via `MultiFernet`); ciphertext only in the database.
* Duplicate-upload prevention at the database level: `UNIQUE(content_id, target,
  platform_account_id)`, `UNIQUE(idempotency_key)`, partial unique index on
  `(platform_account_id, external_video_id)`.
* Licence integrity: `expires_at > valid_from`; `REVOKED` requires `revoked_at`.
* Only one approved script per (content, format) and one selected thumbnail per
  (content, format), via partial unique indexes.
* `audit_logs` is append-only by convention (no update/delete code paths).

## Security

* Argon2id password hashing; strength policy; per-account lockout; per-IP login rate limit.
* Short-lived access JWT (15 min) + refresh JWT (7 days). `users.token_version` is embedded in
  both: logout, password change, demotion or deactivation revokes all tokens immediately.
* Roles: `admin`, `rights_manager`, `editor`, `viewer`. Rights decisions are limited to
  `rights_manager`/`admin`; publishing configuration to `admin`.
* Security headers, CSP, HSTS in production, trusted-host checks, body-size limit, generic error
  bodies with request IDs (no stack traces), JSON logs that mask sensitive keys.
* Production start-up refuses default `SECRET_KEY`, empty encryption keys, `DEBUG=true` or
  wildcard hosts. API docs are disabled in production.

## Schedule (Asia/Kolkata, Celery Beat, Phase 3+)

| Time | Task |
|---|---|
| 06:00 | scan active sources |
| 07:00 | analyse/translate titles, categorise, score, dedupe |
| 08:00 | rights verification, select ≤5 eligible |
| 09:00 | transcribe, translate, generate scripts |
| 10:00 | fact-check |
| 11:00 | narration and rendering |
| 13:00+ | publish in scheduled slots (rights re-checked per job) |
| hourly | retry transient failures, expire licences |
| 02:30 | analytics collection, DB backup |

Each stage only processes items the previous stage approved, and is idempotent so a re-run
or late run is safe.

## External dependencies needing your configuration

| Integration | Needed from you | Phase |
|---|---|---|
| OpenAI | API key, model choice | 5 |
| Whisper | local model (no key) or OpenAI transcription | 5 |
| TTS | provider choice + key | 6 |
| S3 storage | endpoint, bucket, keys | 6 |
| YouTube | Google Cloud project, OAuth client, verified app / quota | 7 |
| Facebook | Meta app with `pages_manage_posts`, `pages_read_engagement`, `pages_show_list`, `publish_video` (app review) | 7 |
| Content | real licence agreements with creators | 2/4 |

Until those exist, integrations are implemented behind interfaces and tested with fakes; they
will be reported as "untested against the live API" until verified with your credentials.
