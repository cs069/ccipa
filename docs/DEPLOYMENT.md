# Deploying CCIPA to a VPS

This guide takes a fresh Ubuntu server to a running CCIPA behind HTTPS, then makes the first
**private** test upload. Nothing is published publicly until you turn on two separate switches
(step 9), and you should not do that until private uploads have been checked by a person.

What runs on the server (all in Docker Compose):

| Service  | Role |
|----------|------|
| nginx    | Terminates HTTPS (Let's Encrypt), forwards to the API, drops unknown host names |
| certbot  | Renews the certificate (checks twice a day) |
| api      | FastAPI + the dashboard at `/app/`; runs database migrations on start |
| worker   | Celery worker for the `default` and `media` queues (transcription, rendering, uploads) |
| beat     | Celery Beat: the daily schedule in Asia/Kolkata time (exactly one instance) |
| postgres | PostgreSQL 16 (data in the `pgdata` volume) |
| redis    | Celery broker and rate-limit store (password protected, internal only) |

Only ports 80 and 443 (Nginx) are published. The API, PostgreSQL and Redis are reachable only
on the internal Docker network.

## 1. Server

- Ubuntu 24.04 LTS, 4 vCPU / 8 GB RAM / 80 GB SSD or more. Rendering is CPU heavy; with 2 vCPU
  expect each 6-minute 16:9 render to take several minutes.
- A domain name, for example `ccipa.example.com`, with an **A record** pointing at the server's
  IPv4 address (and AAAA for IPv6 if the server has one). Wait until `dig +short ccipa.example.com`
  returns the server's address.

```bash
# as root, once
adduser ccipa && usermod -aG sudo ccipa
apt-get update && apt-get -y upgrade
apt-get install -y ca-certificates curl git ufw unattended-upgrades
dpkg-reconfigure -plow unattended-upgrades

# Firewall: SSH, HTTP (certificate challenge + redirect) and HTTPS only
ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443/tcp && ufw enable

# Docker Engine + Compose plugin (official repository)
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" > /etc/apt/sources.list.d/docker.list
apt-get update && apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
usermod -aG docker ccipa
```

Use SSH keys and disable password login (`PasswordAuthentication no` in `/etc/ssh/sshd_config`).
Docker publishes ports past `ufw`, which is why the compose files bind nothing except 80/443.

## 2. Code

```bash
sudo mkdir -p /opt/ccipa && sudo chown ccipa: /opt/ccipa
git clone https://github.com/cs069/ccipa.git /opt/ccipa
cd /opt/ccipa
```

## 3. Configuration (`/opt/ccipa/.env`)

```bash
cp .env.example .env
chmod 600 .env
python3 -c "import secrets; print('SECRET_KEY=' + secrets.token_urlsafe(64))"
python3 -c "import secrets; print(secrets.token_hex(24))"        # use for POSTGRES_PASSWORD, then again for REDIS_PASSWORD
docker run --rm python:3.12-slim sh -c "pip -q install cryptography && python -c 'from cryptography.fernet import Fernet; print(\"TOKEN_ENCRYPTION_KEYS=\" + Fernet.generate_key().decode())'"
```

Set at least these (the API refuses to start in production if any safety setting is wrong):

```ini
COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml
ENVIRONMENT=production
DOMAIN=ccipa.example.com
LETSENCRYPT_EMAIL=you@example.com
PUBLIC_BASE_URL=https://ccipa.example.com
TRUSTED_HOSTS=ccipa.example.com
CORS_ORIGINS=https://ccipa.example.com
SECRET_KEY=...                 # generated above
TOKEN_ENCRYPTION_KEYS=...      # generated above; back this up separately, tokens cannot be decrypted without it
POSTGRES_PASSWORD=...
REDIS_PASSWORD=...
PUBLISHING_MODE=live
ALLOW_PUBLIC_PUBLISHING=false  # keep false until step 9
```

`COMPOSE_FILE` makes every plain `docker compose ...` command include the Nginx/HTTPS layer.

AI and narration (leave `AI_PROVIDER=none` until you are ready; new videos then wait in
DISCOVERED and nothing calls OpenAI):

```ini
AI_PROVIDER=openai
OPENAI_API_KEY=...
OPENAI_MODEL=...               # choose explicitly; there is no default
TTS_PROVIDER=openai
```

`AI_PROVIDER=demo`, `TTS_PROVIDER=demo`, `PUBLISHING_MODE=sandbox` and SQLite are refused in
production. Optional: `STORAGE_BACKEND=s3` with the `S3_*` settings to keep media off the VPS
disk, and `ALERT_WEBHOOK_URL` for monitoring alerts (step 8).

## 4. Start and get the certificate

```bash
docker compose up -d --build          # builds the image, runs migrations, starts everything
docker compose ps                     # api should become "healthy"
scripts/init_letsencrypt.sh --staging # optional dry run against the staging CA
scripts/init_letsencrypt.sh           # real certificate; Nginx switches to HTTPS automatically
```

Before the certificate exists Nginx serves only the ACME challenge (every other path answers
503), so the app is never reachable over plain HTTP. If `init_letsencrypt.sh` says the domain
did not answer, check the DNS record and that ports 80 and 443 are open at your provider's
firewall as well as in `ufw`. If you used `--staging`, delete it and run without the flag:
`docker compose run --rm --entrypoint certbot certbot delete --cert-name $DOMAIN`, then rerun.

## 5. First administrator

```bash
docker compose exec api python -m app.cli create-admin --email you@example.com --name "Your Name"
```

Open `https://ccipa.example.com/app/` and sign in. The interactive API docs (`/docs`) are
switched off in production.

## 6. Connect YouTube and Facebook (OAuth)

Both use the redirect URIs that CCIPA shows on the **Accounts** page; they are built from
`PUBLIC_BASE_URL`:

| Platform | Redirect URI |
|----------|--------------|
| YouTube  | `https://ccipa.example.com/api/v1/oauth/youtube/callback` |
| Facebook | `https://ccipa.example.com/api/v1/oauth/facebook/callback` |

**Google / YouTube**
1. Google Cloud console → new project → enable *YouTube Data API v3* and *YouTube Analytics API*.
2. OAuth consent screen: External, add yourself as a test user. Scopes used by CCIPA:
   `youtube.upload`, `youtube.force-ssl` (captions, edits, takedown deletes) and
   `yt-analytics.readonly`.
3. Credentials → OAuth client ID → *Web application*, add the redirect URI above.
4. Put `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in `.env`, then `docker compose up -d`.
5. Note: until Google completes an API audit of your project, uploads from unverified API
   projects are locked to **private** by YouTube itself, whatever CCIPA requests.

**Meta / Facebook Page**
1. developers.facebook.com → create an app (type *Business*), add *Facebook Login for Business*.
2. Add the redirect URI above to *Valid OAuth Redirect URIs*.
3. Permissions used: `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`,
   `pages_read_user_content`, `read_insights`, `business_management`. While the app is in
   development mode they work for app admins and testers only; publishing for real requires
   Meta App Review.
4. Put `META_APP_ID` and `META_APP_SECRET` in `.env`, then `docker compose up -d`.

Then, in the dashboard, **Accounts → Connect** for each platform. Tokens are stored encrypted
(Fernet, `TOKEN_ENCRYPTION_KEYS`).

## 7. First private test upload

1. Register a creator, a source and a **verified licence** with evidence (Licences page). The
   licence must cover the platform and WORLDWIDE territory, or the rights engine blocks it.
2. Register or discover one video, run it through analysis, rights and selection.
3. Production: prepare → fact-check → review and approve the script → render.
4. Watch both renders on the Content page. Check the attribution to the original creator, the
   subtitles, the description and the fact-check references.
5. Publishing → create jobs for one account. With `ALLOW_PUBLIC_PUBLISHING=false` the job is
   forced to **private** (YouTube) / unpublished draft (Facebook). Run it from the Publishing page
   or wait for the next slot.
6. Open the uploaded video in YouTube Studio / Meta Business Suite and check it there (on YouTube,
   the "altered or synthetic content" disclosure should be set). Optionally exercise the takedown
   path on this private test upload from the Complaints page (emergency takedown).

## 8. Backups, monitoring and logs

```bash
sudo mkdir -p /var/backups/ccipa && sudo chown ccipa: /var/backups/ccipa
crontab -e
```

```cron
# Nightly database + media/evidence backup at 02:30, kept 14 days
30 2 * * * cd /opt/ccipa && scripts/backup.sh /var/backups/ccipa >> /var/log/ccipa/backup.log 2>&1
# Health check every 5 minutes (API via HTTPS, Celery worker, beat, disk, certificate expiry)
*/5 * * * * cd /opt/ccipa && scripts/monitor.sh >> /var/log/ccipa/monitor.log 2>&1
```

Create `/var/log/ccipa` (owned by `ccipa`) and rotate those two files with
`/etc/logrotate.d/ccipa`:

```
/var/log/ccipa/*.log {
    weekly
    rotate 8
    compress
    missingok
    notifempty
    copytruncate
}
```

- **Backups** (`scripts/backup.sh`): a PostgreSQL custom-format dump and a tarball of the media
  volume (licence evidence, source media, renders), both verified after writing. Copy
  `/var/backups/ccipa` **off the server** too (restic, rclone or your provider's snapshots),
  and keep `.env` (especially `TOKEN_ENCRYPTION_KEYS`) in a password manager.
- **Restore**: `scripts/restore.sh /var/backups/ccipa/ccipa-<stamp>.dump /var/backups/ccipa/ccipa-media-<stamp>.tar.gz`
  stops the app, restores both and starts it again. Test a restore on a spare server once.
- **Monitoring** (`scripts/monitor.sh`): prints `ok` or the problems and exits 1; with
  `ALERT_WEBHOOK_URL` set it posts `{"text": "..."}` to that URL (works with Slack and Discord
  incoming webhooks; Discord needs `/slack` appended to the webhook URL). Add an external uptime
  check on `https://ccipa.example.com/health/ready` as well, since cron cannot report a dead server.
- **Container logs** are JSON (one line per request, tokens redacted) and rotated by Docker at
  5 × 20 MB per service: `docker compose logs -f api worker`.

## 9. Going public (only after private uploads look right)

Public visibility needs **both** switches; either one off keeps everything private:

1. `ALLOW_PUBLIC_PUBLISHING=true` in `.env`, then `docker compose up -d`.
2. The per-account *public publishing* switch on the Accounts page (admin only, audited).

Licences are rechecked right before each upload; an expired, revoked or ambiguous licence
blocks the upload, and a takedown request removes published copies.

## Updating

```bash
cd /opt/ccipa
scripts/backup.sh /var/backups/ccipa
git pull
docker compose up -d --build      # migrations run on api start
docker image prune -f
```

## Troubleshooting

| Symptom | Check |
|---------|-------|
| `api` stays unhealthy | `docker compose logs api`; a production guard message names the bad setting |
| 400 "Invalid host header" | `TRUSTED_HOSTS` must contain `DOMAIN` |
| Browser shows 503 "waiting for its TLS certificate" | run `scripts/init_letsencrypt.sh` |
| OAuth "redirect_uri_mismatch" | the URI in Google/Meta must equal the one on the Accounts page; check `PUBLIC_BASE_URL` |
| Jobs stay queued | `docker compose logs worker beat`; `scripts/monitor.sh` |
| Disk filling up | renders live in the `mediastore` volume; consider `STORAGE_BACKEND=s3` |
