from fastapi import FastAPI

from app.api.router import router

app = FastAPI(title="Mock KB", version="0.1.0")
app.include_router(router)


from fastapi import Request, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "http_error", "message": str(exc.detail)}
    headers = dict(exc.headers or {})
    if request.url.path.startswith('/api/v1/ai/'):
        headers['Cache-Control'] = 'no-store'
    return JSONResponse({"error": detail}, status_code=exc.status_code, headers=headers)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Do not echo request input: it can contain passwords.
    headers = {'Cache-Control': 'no-store'} if request.url.path.startswith('/api/v1/ai/') else None
    return JSONResponse({"error": {"code": "validation_error", "message": "Invalid request"}},
                        status_code=422, headers=headers)


@app.exception_handler(SQLAlchemyError)
async def database_error(request: Request, exc: SQLAlchemyError):
    headers = {'Cache-Control': 'no-store'} if request.url.path.startswith('/api/v1/ai/') else None
    return JSONResponse({"error": {"code": "database_unavailable", "message": "Database operation failed"}},
                        status_code=503, headers=headers)
