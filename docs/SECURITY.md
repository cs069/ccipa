# Security and compliance controls

This is a summary of how CCIPA protects accounts, data, platforms and rights holders. Report
problems privately to the project owner, not in a public issue.

## Threats and controls

| Area | Threat | Control |
|---|---|---|
| Sign-in | Password guessing | Argon2id hashes, strength rules, per-IP and per-account rate limits, temporary lockout |
| Sessions | Stolen or stale tokens | Short-lived JWT access tokens with refresh tokens; `token_version` revokes all of a user's tokens on logout or password change; the user (role, active flag) is re-read from the database on every request, so role changes and deactivation apply immediately |
| Authorisation | Privilege escalation | Explicit role checks per endpoint (admin, rights manager, editor, viewer). Connecting accounts, enabling public publishing, running stages and the audit log are admin-only. |
| Platform tokens | Database leak | OAuth tokens encrypted at rest (Fernet, key rotation via `TOKEN_ENCRYPTION_KEYS`), never returned by the API, redacted from logs |
| OAuth | CSRF / account mix-up | Signed, 10-minute `state` bound to the admin user and platform; only an active admin can complete a connection |
| Outbound HTTP | SSRF | All feed, media and reference fetches go through `SafeFetcher`: http(s) only, DNS-resolved public addresses only (re-checked on each redirect), size caps, timeouts |
| Uploads | Malicious files | Evidence: magic-byte allow-list (PDF, PNG, JPEG, text), size cap. Media: container signature check (MP4/MOV, MKV/WebM, WAV/AVI, MP3/AAC, Ogg, FLAC, FLV, MPEG-TS), streamed to disk with a size cap, then validated by FFmpeg. Playlists (HLS/DASH/ffconcat) are rejected. |
| FFmpeg | Crafted media reading other files/URLs | Untrusted inputs are opened with `-protocol_whitelist file`; every FFmpeg call has a timeout |
| Web app | XSS / clickjacking | Strict CSP (dashboard: same-origin scripts/styles only, no inline code; API: `default-src 'none'`), `X-Frame-Options: DENY`, `nosniff`, HSTS in production |
| Requests | Abuse / large bodies | Global API rate limit, request body cap (except the streamed media upload, which has its own cap), trusted hosts |
| Reports | CSV formula injection | Cells starting with `= + - @` are prefixed |
| Logs | Credential leakage | Sensitive keys masked; tokens in URLs/headers redacted; HTTP client request logging disabled |
| Production config | Unsafe defaults | Startup fails in production with the default secret, missing encryption keys, debug on, wildcard hosts, SQLite, demo AI/TTS or sandbox publishing |
| Containers | Escalation | Non-root user, `tini` init, minimal base image |

## Rights and platform compliance

* Deny by default: the rights engine requires a verified, unexpired licence that explicitly
  grants translation, editing, derivative works, the platform, the territory and (for
  monetised channels) commercial use. Anything missing or ambiguous blocks automatically.
* Rights are re-checked at discovery, before production, before rendering and before every
  upload attempt. A public upload needs a WORLDWIDE grant with no exclusions.
* Copyright complaints block queued uploads immediately; emergency takedown makes live
  uploads private; upheld complaints can delete them. Where a platform client is not
  configured the action is flagged for manual removal rather than reported as done.
* Only official APIs and OAuth are used. CCIPA never logs in with passwords, uses browser
  cookies, solves CAPTCHAs, bypasses DRM or downloads from platforms without permission.
* Uploads are private by default. Public needs `ALLOW_PUBLIC_PUBLISHING=true` **and** the
  account's own switch, and is re-checked at upload time.
* Demo AI output, demo narration and sandbox publishing are refused in production, and demo
  content can never be published to a real platform.

## Verification

* `pytest` (300+ tests, external APIs mocked) and `ruff` (including the bandit `S` rules)
  run in CI on Python 3.12 and 3.13, with a coverage floor of 85 %.
* `alembic check` confirms the migrations match the models.
* `pip-audit` and `npm audit` run in CI.
* Live YouTube, Meta and OpenAI integrations are **not yet verified** against the real APIs.
  Verify them with private uploads on your own channel/Page before relying on them.

## Operational checklist

1. Generate secrets with `python -m app.cli init-env` (or by hand) and keep `.env` out of git.
2. Rotate `TOKEN_ENCRYPTION_KEYS` by prepending a new key; keep the old one until tokens have
   been re-saved.
3. Back up the database **and** the media volume (`scripts/backup_db.sh`, see the deployment
   guide); test a restore.
4. Review the audit log and the rights-checks page regularly; act on manual takedown flags.
