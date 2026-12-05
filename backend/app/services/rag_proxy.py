
import json
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import jwt
from fastapi import HTTPException
from pydantic import BaseModel, ValidationError

from app.core.config import Settings


logger = logging.getLogger(__name__)


def dependency_error(
    code="ai_unavailable",
    message="AI service is temporarily unavailable",
):
    raise HTTPException(
        503,
        detail={"code": code, "message": message},
        headers={"Cache-Control": "no-store"},
    )


class RagProxy:
    def __init__(self, settings: Settings):
        self.settings = settings

    def token(self, user_id: UUID) -> str:
        secret = self.settings.rag_identity_jwt_secret

        if secret is None:
            dependency_error(
                "ai_not_configured",
                "AI service is not configured",
            )

        now = datetime.now(UTC).replace(microsecond=0)

        return jwt.encode(
            {
                "sub": str(user_id),
                "iss": self.settings.rag_identity_jwt_issuer,
                "aud": self.settings.rag_identity_jwt_audience,
                "iat": int(now.timestamp()),
                "exp": int(
                    (
                        now
                        + timedelta(
                            seconds=self.settings.rag_jwt_lifetime_seconds
                        )
                    ).timestamp()
                ),
                "jti": str(uuid4()),
            },
            secret.get_secret_value(),
            algorithm="HS256",
        )

    async def request(
        self,
        method: str,
        path: str,
        user_id: UUID,
        output: type[BaseModel],
        *,
        body=None,
        headers=None,
        params=None,
    ):
        timeout = httpx.Timeout(
            connect=self.settings.rag_connect_timeout_seconds,
            read=self.settings.rag_read_timeout_seconds,
            write=5,
            pool=3,
        )

        request_headers = {
            "Authorization": f"Bearer {self.token(user_id)}",
            "Accept": "application/json",
        }

        if headers:
            request_headers.update(headers)

        try:
            async with httpx.AsyncClient(
                base_url=self.settings.rag_api_origin,
                follow_redirects=False,
                trust_env=False,
                timeout=timeout,
            ) as client:
                async with client.stream(
                    method,
                    path,
                    json=body,
                    params=params,
                    headers=request_headers,
                ) as response:
                    status = response.status_code

                    if status >= 400:
                        logger.warning(
                            "rag_proxy_upstream_failed status=%s",
                            status,
                        )

                    data = bytearray()

                    async for chunk in response.aiter_bytes():
                        if (
                            len(data) + len(chunk)
                            > self.settings.rag_response_max_bytes
                        ):
                            logger.warning(
                                "rag_proxy_invalid_response category=oversized"
                            )
                            dependency_error(
                                "ai_invalid_response",
                                "AI service returned an invalid response",
                            )

                        data.extend(chunk)

        except HTTPException:
            raise

        except (
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.ProtocolError,
        ) as exc:
            logger.warning(
                "rag_proxy_transport_failed category=%s",
                type(exc).__name__,
            )
            dependency_error()

        if status in {401, 403}:
            dependency_error(
                "ai_dependency_auth_failed",
                "AI service authentication failed",
            )

        if status == 404:
            raise HTTPException(
                404,
                detail={
                    "code": "conversation_not_found",
                    "message": "Conversation not found",
                },
                headers={"Cache-Control": "no-store"},
            )

        if status == 409:
            raise HTTPException(
                409,
                detail={
                    "code": "conversation_conflict",
                    "message": "Conversation request conflict",
                },
                headers={"Cache-Control": "no-store"},
            )

        if status == 429 or status >= 500:
            dependency_error()

        if status < 200 or status >= 300:
            raise HTTPException(
                502,
                detail={
                    "code": "ai_invalid_response",
                    "message": "AI service rejected the request",
                },
                headers={"Cache-Control": "no-store"},
            )

        try:
            return output.model_validate(json.loads(data))

        except (ValueError, UnicodeDecodeError, ValidationError) as exc:
            logger.warning(
                "rag_proxy_invalid_response category=%s",
                type(exc).__name__,
            )
            dependency_error(
                "ai_invalid_response",
                "AI service returned an invalid response",
            )
