"""Application configuration loaded from environment variables.

All secrets come from the environment (or a .env file in development). The
application refuses to start in production with insecure defaults.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_INSECURE_SECRET = "change-me-insecure-development-secret-key-0000"  # noqa: S105 (sentinel)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    # --- General -----------------------------------------------------------
    app_name: str = "CCIPA"
    environment: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    timezone: str = "Asia/Kolkata"
    log_level: str = "INFO"

    # --- Database / cache --------------------------------------------------
    database_url: str = "postgresql+psycopg://ccipa:ccipa@localhost:5432/ccipa"
    database_pool_size: int = 10
    database_max_overflow: int = 20
    redis_url: str | None = None

    # --- Auth ---------------------------------------------------------------
    secret_key: str = Field(default=_INSECURE_SECRET, min_length=32)
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    access_token_expire_minutes: int = Field(default=15, ge=1, le=240)
    refresh_token_expire_days: int = Field(default=7, ge=1, le=90)
    password_min_length: int = Field(default=12, ge=8)
    max_failed_logins: int = Field(default=5, ge=1)
    lockout_minutes: int = Field(default=15, ge=1)

    # Fernet key (urlsafe base64, 32 bytes) used to encrypt OAuth tokens at rest.
    # Comma-separated list allowed for key rotation: first key encrypts, all decrypt.
    token_encryption_keys: str = ""

    # --- HTTP ---------------------------------------------------------------
    # Accept either "a,b" or '["a","b"]' in the environment (NoDecode lets the
    # validator below parse it instead of pydantic-settings forcing JSON).
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173"]
    )
    trusted_hosts: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["*"])
    login_rate_limit_per_minute: int = Field(default=10, ge=1)
    api_rate_limit_per_minute: int = Field(default=300, ge=1)
    max_request_body_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)

    # --- Storage -------------------------------------------------------------
    # "local" stores files under LOCAL_STORAGE_ROOT; "s3" uses any S3-compatible service.
    storage_backend: Literal["local", "s3"] = "local"
    s3_bucket: str | None = None
    s3_prefix: str = ""
    s3_region: str | None = None
    s3_endpoint_url: str | None = None  # e.g. Cloudflare R2, MinIO, Wasabi
    s3_access_key_id: str | None = None  # optional: default AWS credential chain otherwise
    s3_secret_access_key: str | None = None
    local_storage_root: str = "./storage"
    max_evidence_upload_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)

    # --- Rights (Phase 4) -------------------------------------------------------
    # Monetised channels count as commercial use, so licences must allow it.
    channels_monetised: bool = True

    # --- Discovery (Phase 3) -------------------------------------------------
    feed_fetch_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    feed_max_bytes: int = Field(default=5 * 1024 * 1024, ge=1024)
    feed_max_redirects: int = Field(default=3, ge=0, le=10)
    feed_user_agent: str = "CCIPA-FeedFetcher/0.3 (+authorised-sources-only)"
    min_educational_score: float = Field(default=0.6, ge=0, le=1)
    min_reliability_score: float = Field(default=0.4, ge=0, le=1)
    # How far back the rights pre-check re-examines previously blocked videos.
    rights_recheck_days: int = Field(default=14, ge=1, le=365)
    # Videos older than this when discovered are not selected (stale content).
    max_video_age_days: int = Field(default=365, ge=1)

    # --- AI provider ----------------------------------------------------------
    # "none" disables AI: videos wait until configured.
    # "demo" is an offline stand-in for local testing only: its output is clearly marked,
    # it is refused in production, and demo content can never be published.
    ai_provider: Literal["none", "openai", "demo"] = "none"
    openai_api_key: str | None = None
    openai_model: str | None = None  # must be set explicitly when ai_provider=openai
    openai_base_url: str | None = None
    openai_timeout_seconds: float = Field(default=60.0, gt=0)
    openai_transcribe_model: str = "whisper-1"
    # Use the Responses API web-search tool so fact-checks cite real, current sources.
    openai_fact_check_web_search: bool = True
    openai_web_search_tool: str = "web_search"

    # --- Production (Phase 5/6) ---------------------------------------------------
    # A person approves each script before narration. Set false for fully automatic runs.
    require_script_review: bool = True
    media_max_bytes: int = Field(default=2 * 1024 * 1024 * 1024, ge=1024 * 1024)
    media_fetch_timeout_seconds: float = Field(default=300.0, gt=0)
    short_target_seconds: int = Field(default=50, ge=15, le=60)
    long_target_minutes: int = Field(default=6, ge=2, le=20)
    # Reject scripts whose word 5-gram containment against the translated source exceeds this.
    max_source_similarity: float = Field(default=0.2, ge=0, le=1)
    min_supported_claims: int = Field(default=2, ge=1)
    ffmpeg_path: str | None = None  # default: bundled imageio-ffmpeg binary, then PATH
    channel_name: str = "CCIPA Explains"

    # --- Narration & rendering (Phase 6) -------------------------------------------------
    # Defaults to AI_PROVIDER ("openai" -> OpenAI TTS, "demo" -> offline placeholder tone).
    tts_provider: Literal["none", "openai", "demo"] | None = None
    openai_tts_model: str = "gpt-4o-mini-tts"
    tts_voice_male: str = "onyx"
    tts_voice_female: str = "nova"
    default_narration_voice: Literal["male", "female"] = "female"
    default_narration_style: str = "warm, clear, curious documentary narrator"
    burn_in_subtitles: bool = True
    brand_primary_color: str = "#12355B"
    brand_accent_color: str = "#FFB703"
    font_path: str | None = None  # TTF/OTF; Pillow's bundled font otherwise
    cjk_font_path: str | None = None  # for Chinese names in attributions; auto-detected otherwise
    intro_seconds: float = Field(default=2.0, ge=0, le=10)
    outro_seconds: float = Field(default=4.0, ge=2, le=15)
    render_preset: str = "veryfast"

    # --- Celery ---------------------------------------------------------------
    # Defaults to REDIS_URL when unset.
    celery_broker_url: str | None = None

    # --- Publishing safety --------------------------------------------------
    # Global kill-switch: when False no job may be published publicly, whatever
    # the per-account configuration says. Uploads are forced to private.
    allow_public_publishing: bool = False
    # "live" uses the real YouTube / Meta APIs (needs OAuth credentials). "sandbox" uses an
    # offline stand-in that never contacts any platform: for local testing only.
    publishing_mode: Literal["live", "sandbox"] = "live"
    # Publication slots (local time, TIMEZONE). One upload per account per slot.
    publish_slots: Annotated[list[str], NoDecode] = ["13:00", "15:00", "17:00", "19:00", "21:00"]
    publish_max_attempts: int = Field(default=5, ge=1, le=20)
    publish_chunk_bytes: int = Field(default=8 * 1024 * 1024, ge=256 * 1024)
    public_base_url: str = "http://localhost:8000"  # used for OAuth redirect URIs

    # --- YouTube (Google OAuth) ---------------------------------------------
    google_client_id: str | None = None
    google_client_secret: str | None = None
    youtube_category_id: str = "27"  # Education
    youtube_declare_synthetic_media: bool = True  # AI narration disclosure

    # --- Facebook Page (Meta OAuth) -----------------------------------------
    meta_app_id: str | None = None
    meta_app_secret: str | None = None
    meta_graph_version: str = "v21.0"
    daily_source_selection_limit: int = Field(default=5, ge=0, le=5)

    @field_validator("cors_origins", "trusted_hosts", "publish_slots", mode="before")
    @classmethod
    def _split_csv(cls, v: object) -> object:
        if isinstance(v, str):
            text = v.strip()
            if text.startswith("["):
                try:
                    return json.loads(text)
                except json.JSONDecodeError as exc:
                    raise ValueError("must be a JSON list or a comma-separated string") from exc
            return [item.strip() for item in text.split(",") if item.strip()]
        return v

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.environment == "production":
            if self.secret_key == _INSECURE_SECRET:
                raise ValueError("SECRET_KEY must be set to a strong random value in production")
            if not self.token_encryption_keys:
                raise ValueError("TOKEN_ENCRYPTION_KEYS must be set in production")
            if self.debug:
                raise ValueError("DEBUG must be false in production")
            if self.ai_provider == "openai" and not (self.openai_api_key and self.openai_model):
                raise ValueError(
                    "OPENAI_API_KEY and OPENAI_MODEL are required for ai_provider=openai"
                )
            if self.storage_backend == "s3" and not self.s3_bucket:
                raise ValueError("S3_BUCKET is required with STORAGE_BACKEND=s3")
            if self.tts_provider == "demo":
                raise ValueError("TTS_PROVIDER=demo is for local testing only")
            if self.publishing_mode == "sandbox":
                raise ValueError("PUBLISHING_MODE=sandbox is for local testing only")
            if self.ai_provider == "demo":
                raise ValueError("AI_PROVIDER=demo is for local testing only")
            if self.database_url.startswith("sqlite"):
                raise ValueError("SQLite is for local trials only; use PostgreSQL in production")
            if "*" in self.trusted_hosts:
                raise ValueError("TRUSTED_HOSTS must list explicit hostnames in production")
        return self

    @field_validator("publish_slots")
    @classmethod
    def _check_slots(cls, v: list[str]) -> list[str]:
        import re as _re

        for slot in v:
            if not _re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", slot):
                raise ValueError(f"invalid publish slot {slot!r}; use HH:MM")
        return sorted(set(v))

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
