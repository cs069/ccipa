"""Domain enumerations.

Stored as VARCHAR with CHECK constraints (native_enum=False) so new values can
be added with a simple migration instead of ALTER TYPE.
"""

from __future__ import annotations

import enum

from sqlalchemy import Enum as SAEnum


def db_enum(enum_cls: type[enum.Enum], name: str) -> SAEnum:
    return SAEnum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class UserRole(enum.StrEnum):
    ADMIN = "admin"  # everything, incl. users, platform connections, settings
    RIGHTS_MANAGER = "rights_manager"  # licences, rights decisions, takedowns
    EDITOR = "editor"  # sources, content, scripts, publishing queue
    VIEWER = "viewer"  # read-only


class SourceType(enum.StrEnum):
    RSS = "rss"
    CREATOR_API = "creator_api"
    PARTNER_FEED = "partner_feed"
    MANUAL = "manual"


class ContentCategory(enum.StrEnum):
    INTERESTING_FACTS = "interesting_facts"
    SCIENCE_TECHNOLOGY = "science_technology"
    SPACE_ASTRONOMY = "space_astronomy"
    HISTORY_GEOGRAPHY = "history_geography"
    ENGINEERING_INVENTIONS = "engineering_inventions"
    ARTIFICIAL_INTELLIGENCE = "artificial_intelligence"
    EDUCATIONAL_DISCOVERIES = "educational_discoveries"
    EVERYDAY_PHENOMENA = "everyday_phenomena"
    OTHER = "other"  # out of scope; never auto-selected


class SourceVideoStatus(enum.StrEnum):
    DISCOVERED = "discovered"
    DUPLICATE = "duplicate"
    ANALYSED = "analysed"
    REJECTED = "rejected"  # off-topic, low quality, unreliable
    RIGHTS_BLOCKED = "rights_blocked"
    ELIGIBLE = "eligible"
    SELECTED = "selected"  # counted against the daily limit
    IN_PRODUCTION = "in_production"
    PRODUCED = "produced"


class RightsStatus(enum.StrEnum):
    PENDING = "PENDING"
    VERIFIED = "VERIFIED"
    BLOCKED = "BLOCKED"
    EXPIRED = "EXPIRED"
    REVOKED = "REVOKED"


class RightsCheckContext(enum.StrEnum):
    DISCOVERY = "discovery"
    PRE_PRODUCTION = "pre_production"
    PRE_PUBLISH = "pre_publish"
    MANUAL = "manual"
    PERIODIC = "periodic"


class ContentStatus(enum.StrEnum):
    DRAFT = "draft"
    TRANSCRIBING = "transcribing"
    SCRIPTING = "scripting"
    FACT_CHECKING = "fact_checking"
    FACT_CHECK_FAILED = "fact_check_failed"
    AWAITING_REVIEW = "awaiting_review"
    NARRATION = "narration"
    RENDERING = "rendering"
    READY = "ready"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    FAILED = "failed"
    BLOCKED = "blocked"
    TAKEN_DOWN = "taken_down"


class VideoFormat(enum.StrEnum):
    SHORT = "short"  # 1080x1920, 9:16
    LONG = "long"  # 1920x1080, 16:9


class ScriptStatus(enum.StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class FactCheckVerdict(enum.StrEnum):
    SUPPORTED = "supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    UNSUPPORTED = "unsupported"
    MISLEADING = "misleading"
    UNCERTAIN = "uncertain"


class MediaAssetType(enum.StrEnum):
    SOURCE_VIDEO = "source_video"
    SOURCE_AUDIO = "source_audio"
    NARRATION_AUDIO = "narration_audio"
    LICENSED_FOOTAGE = "licensed_footage"
    ORIGINAL_GRAPHIC = "original_graphic"
    MUSIC = "music"
    RENDERED_VIDEO = "rendered_video"
    THUMBNAIL_IMAGE = "thumbnail_image"
    SUBTITLE_FILE = "subtitle_file"
    LICENCE_EVIDENCE = "licence_evidence"


class Platform(enum.StrEnum):
    YOUTUBE = "youtube"
    FACEBOOK = "facebook"


class PublishTarget(enum.StrEnum):
    YOUTUBE_SHORT = "youtube_short"
    YOUTUBE_LONG = "youtube_long"
    FACEBOOK_REEL = "facebook_reel"
    FACEBOOK_VIDEO = "facebook_video"

    @property
    def platform(self) -> Platform:
        return Platform.YOUTUBE if self.value.startswith("youtube") else Platform.FACEBOOK

    @property
    def video_format(self) -> VideoFormat:
        return (
            VideoFormat.SHORT
            if self in (PublishTarget.YOUTUBE_SHORT, PublishTarget.FACEBOOK_REEL)
            else VideoFormat.LONG
        )


class PrivacyStatus(enum.StrEnum):
    PRIVATE = "private"
    UNLISTED = "unlisted"
    PUBLIC = "public"


class PublishingJobStatus(enum.StrEnum):
    PENDING = "pending"
    SCHEDULED = "scheduled"
    RIGHTS_CHECK = "rights_check"
    UPLOADING = "uploading"
    PROCESSING = "processing"  # uploaded, platform still processing
    PUBLISHED = "published"
    RETRY_WAIT = "retry_wait"
    FAILED = "failed"  # permanent failure, never auto-retried
    BLOCKED = "blocked"  # rights/policy block
    CANCELLED = "cancelled"
    TAKEN_DOWN = "taken_down"


class PublishAttemptOutcome(enum.StrEnum):
    SUCCESS = "success"
    TRANSIENT_ERROR = "transient_error"
    PERMANENT_ERROR = "permanent_error"


class ActorType(enum.StrEnum):
    USER = "user"
    SYSTEM = "system"


class ComplaintStatus(enum.StrEnum):
    OPEN = "open"  # received; affected content is blocked from further publishing
    UNDER_REVIEW = "under_review"
    UPHELD = "upheld"  # complaint valid: content stays down
    REJECTED = "rejected"  # complaint invalid: a person may restore publishing
    WITHDRAWN = "withdrawn"


class TakedownActionType(enum.StrEnum):
    MAKE_PRIVATE = "make_private"  # emergency, reversible
    DELETE = "delete"  # final, irreversible


class TakedownActionStatus(enum.StrEnum):
    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"
    NOT_CONFIGURED = "not_configured"  # no platform client available yet
