from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session as DB

from app.api.ai_schemas import AskInput, ConversationOut, EmptyInput, MessagesOut, TurnOut
from app.api.auth_dependencies import current_session
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.services.rag_proxy import RagProxy

router = APIRouter(prefix='/ai', tags=['AI chat'])


def identity(auth=Depends(current_session), db: DB = Depends(get_db)):
    user_id = auth[1].id
    # Authentication is complete. End the actor transaction and release its
    # connection before the potentially long upstream generation request.
    db.rollback()
    db.close()
    return user_id


def no_store(response: Response):
    response.headers['Cache-Control'] = 'no-store'


async def input_body(request: Request, model):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 32768:
            raise HTTPException(422, detail={'code': 'validation_error', 'message': 'Invalid request'},
                                headers={'Cache-Control': 'no-store'})
        body.extend(chunk)
    try:
        return model.model_validate_json(body)
    except (ValueError, ValidationError):
        raise HTTPException(422, detail={'code': 'validation_error', 'message': 'Invalid request'},
                            headers={'Cache-Control': 'no-store'}) from None


@router.post('/conversations', response_model=ConversationOut, status_code=201)
async def create_conversation(request: Request, response: Response,
                              user_id: UUID = Depends(identity),
                              settings: Settings = Depends(get_settings)):
    await input_body(request, EmptyInput)
    no_store(response)
    return await RagProxy(settings).request('POST', '/api/v1/conversations', user_id,
                                            ConversationOut, body={})


@router.post('/ask', response_model=TurnOut)
async def ask(request: Request, response: Response,
              idempotency_key: Annotated[str, Header(min_length=1, max_length=128,
                                                      pattern=r'^[a-zA-Z0-9._:-]+$')],
              user_id: UUID = Depends(identity), settings: Settings = Depends(get_settings)):
    body = await input_body(request, AskInput)
    no_store(response)
    return await RagProxy(settings).request(
        'POST', f'/api/v1/conversations/{body.conversation_id}/turns', user_id, TurnOut,
        body={'query': body.question, 'mode': 'hybrid', 'top_k': 5},
        headers={'Idempotency-Key': idempotency_key})


@router.get('/conversations/{conversation_id}/messages', response_model=MessagesOut)
async def messages(conversation_id: UUID, response: Response,
                   after: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
                   limit: Annotated[int, Query(ge=1, le=20)] = 20,
                   user_id: UUID = Depends(identity), settings: Settings = Depends(get_settings)):
    no_store(response)
    return await RagProxy(settings).request(
        'GET', f'/api/v1/conversations/{conversation_id}/messages', user_id, MessagesOut,
        params={'after': after, 'limit': limit})
