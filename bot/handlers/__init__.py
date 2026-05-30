from aiogram import Router

from .common import router as common_router
from .uploads import router as uploads_router


def build_router() -> Router:
    router = Router()
    router.include_router(common_router)
    router.include_router(uploads_router)
    return router
