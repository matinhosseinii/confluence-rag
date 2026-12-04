from fastapi import APIRouter

from app.api.routes.health import router as health_router

router = APIRouter(prefix="/api/v1")
router.include_router(health_router)

from app.api.routes.auth import router as auth_router
from app.api.routes.administration import router as administration_router
router.include_router(auth_router)
router.include_router(administration_router)

from app.api.routes.knowledge import router as knowledge_router
router.include_router(knowledge_router)

from app.api.routes.attachments import router as attachments_router
router.include_router(attachments_router)

from app.api.routes.integration import router as integration_router
router.include_router(integration_router)

from app.api.routes.webhooks import router as webhooks_router
router.include_router(webhooks_router)

from app.api.routes.ai import router as ai_router
router.include_router(ai_router)
