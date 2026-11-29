"""ORM models. Importing this package registers every table on Base.metadata."""

from app.models.base import Base
from app.models.content import Content, FactCheckResult, MediaAsset, Script, Subtitle, Thumbnail
from app.models.creator import Creator, Source, SourceVideo
from app.models.publishing import Analytics, PlatformAccount, PublishingJob, PublishingResult
from app.models.rights import Licence, RightsCheck
from app.models.system import AuditLog, SystemSetting
from app.models.user import User

__all__ = [
    "Analytics",
    "AuditLog",
    "Base",
    "Content",
    "Creator",
    "FactCheckResult",
    "Licence",
    "MediaAsset",
    "PlatformAccount",
    "PublishingJob",
    "PublishingResult",
    "RightsCheck",
    "Script",
    "Source",
    "SourceVideo",
    "Subtitle",
    "SystemSetting",
    "Thumbnail",
    "User",
]
