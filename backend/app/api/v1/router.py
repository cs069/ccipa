from fastapi import APIRouter

from app.api.v1 import (
    auth,
    content,
    creators,
    dashboard,
    discovery,
    licences,
    publishing,
    rights,
    source_videos,
    sources,
    users,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(creators.router)
api_router.include_router(sources.router)
api_router.include_router(source_videos.router)
api_router.include_router(licences.router)
api_router.include_router(discovery.router)
api_router.include_router(rights.router)
api_router.include_router(content.router)
api_router.include_router(publishing.router)
api_router.include_router(dashboard.router)
