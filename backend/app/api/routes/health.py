from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.services import health as checks

router = APIRouter()


@router.get("/health")
def health():
    dependencies = {}
    for name, check in (
        ("postgresql", checks.check_postgres),
        ("minio", checks.check_minio),
    ):
        try:
            check()
            dependencies[name] = "healthy"
        except Exception:
            # Never serialize exceptions: drivers may include credentials/URLs.
            dependencies[name] = "unhealthy"
    healthy = all(value == "healthy" for value in dependencies.values())
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={
            "status": "healthy" if healthy else "unhealthy",
            "dependencies": dependencies,
        },
    )
