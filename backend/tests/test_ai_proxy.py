"""Focused BFF security tests; PostgreSQL remains opt-in through conftest.py."""
import json
from uuid import UUID

import jwt
import pytest
from pydantic import SecretStr, ValidationError

from app.api.ai_schemas import Citation, MessagesOut, TurnOut, TurnResponse

from test_auth import login


CONVERSATION = '11111111-1111-4111-8111-111111111111'
QUESTION = 'شناسهٔ بستهٔ ورود و راهنمای دریافت آن چیست؟'


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self.body = json.dumps(body).encode()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def aiter_bytes(self):
        yield self.body


class FakeClient:
    calls = []
    responses = []

    def __init__(self, **options):
        self.options = options

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    def stream(self, method, path, **options):
        self.calls.append((method, path, options, self.options))
        return FakeResponse(*self.responses.pop(0))


def configured(database, monkeypatch):
    settings = database[1]
    settings.rag_identity_jwt_secret = SecretStr('test-rag-secret-that-is-at-least-32-characters')
    FakeClient.calls = []
    FakeClient.responses = []
    monkeypatch.setattr('app.services.rag_proxy.httpx.AsyncClient', FakeClient)
    return settings


def turn():
    return {
        'sequence_number': 1, 'question': QUESTION, 'created_at': '2026-01-01T00:00:00Z',
        'unavailable': False, 'response': {
            'status': 'answered', 'answer': 'راهنمای ورود را بخوانید. [E1]\nشناسهٔ بسته سپهر-۷۱ است. [E2]',
            'generation_source': 'llm', 'citations': [
                {'citation_id': 'E1', 'document_type': 'page',
                 'document_id': '22222222-2222-4222-8222-222222222222', 'chunk_id': 'a' * 64,
                 'title': 'راهنمای ورود', 'filename': None, 'heading_path': ['ورود', 'راهنما'],
                 'page_number': None, 'page_numbers': None},
                {'citation_id': 'E2', 'document_type': 'attachment',
                 'document_id': '33333333-3333-4333-8333-333333333333', 'chunk_id': 'b' * 64,
                 'title': None, 'filename': 'راهنمای-ورود.pdf', 'heading_path': [],
                 'page_number': 2, 'page_numbers': [2, 3]},
            ],
        },
    }


def test_answered_turn_contract():
    body = turn()
    result = TurnOut.model_validate(body)
    assert result.response.status == 'answered'
    assert result.response.generation_source == 'llm'
    assert result.model_dump(mode='json') == body


def test_answered_history_contract():
    body = {'messages': [turn()], 'next_after': None}
    result = MessagesOut.model_validate(body)
    assert result.messages[0].response.status == 'answered'
    assert result.model_dump(mode='json') == body


def test_exact_public_rag_statuses():
    assert set(TurnResponse.model_json_schema()['properties']['status']['enum']) == {
        'answered', 'partial', 'conflicting_evidence', 'insufficient_evidence', 'clarification',
    }


@pytest.mark.parametrize('index', [0, 1], ids=['page', 'pdf'])
def test_page_and_pdf_citation_contract(index):
    body = turn()['response']['citations'][index]
    result = Citation.model_validate(body)
    assert result.document_id == UUID(body['document_id'])
    assert result.model_dump(mode='json') == body


def test_withheld_turn_and_history_contract():
    body = {**turn(), 'unavailable': True, 'response': None}
    result = TurnOut.model_validate(body)
    assert result.unavailable is True and result.response is None
    history = MessagesOut.model_validate({'messages': [body], 'next_after': None})
    assert history.messages[0].unavailable is True
    assert history.messages[0].response is None


@pytest.mark.parametrize('status', ['complete', 'unknown', 'ANSWERED'])
def test_unknown_response_status_is_rejected_in_turn_and_history(status):
    body = turn()
    body['response']['status'] = status
    for model, payload in ((TurnOut, body), (MessagesOut, {'messages': [body], 'next_after': None})):
        with pytest.raises(ValidationError) as exc:
            model.model_validate(payload)
        assert exc.value.errors()[0]['type'] == 'literal_error'


@pytest.mark.parametrize('model,path', [
    (TurnOut, ()),
    (TurnOut, ('response',)),
    (TurnOut, ('response', 'citations', 0)),
    (MessagesOut, ()),
    (MessagesOut, ('messages', 0)),
    (MessagesOut, ('messages', 0, 'response', 'citations', 1)),
])
def test_unexpected_response_fields_are_forbidden(model, path):
    body = turn() if model is TurnOut else {'messages': [turn()], 'next_after': None}
    target = body
    for key in path:
        target = target[key]
    target['provider_debug'] = 'must not pass through'
    with pytest.raises(ValidationError) as exc:
        model.model_validate(body)
    assert [(error['loc'], error['type']) for error in exc.value.errors()] == [
        ((*path, 'provider_debug'), 'extra_forbidden'),
    ]


@pytest.mark.parametrize('field,value', [
    ('citation_id', 'E0'), ('document_type', 'pdf'), ('document_id', 'not-a-uuid'),
    ('chunk_id', 'not-a-sha256'), ('page_number', 0),
])
def test_invalid_citation_fields_are_rejected(field, value):
    body = turn()['response']['citations'][1]
    body[field] = value
    with pytest.raises(ValidationError):
        Citation.model_validate(body)


def test_fixed_routes_jwt_and_idempotency(client, database, monkeypatch):
    settings = configured(database, monkeypatch)
    user_id = login(client).json()['id']
    FakeClient.responses = [
        (201, {'id': CONVERSATION, 'created_at': '2026-01-01T00:00:00Z',
               'expires_at': '2026-02-01T00:00:00Z'}),
        (200, turn()),
        (200, {'messages': [turn()], 'next_after': None}),
    ]
    assert client.post('/api/v1/ai/conversations', json={}).status_code == 201
    response = client.post('/api/v1/ai/ask', headers={'Idempotency-Key': 'same-key'},
                           json={'conversation_id': CONVERSATION, 'question': QUESTION})
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert response.json() == turn()
    history = client.get(f'/api/v1/ai/conversations/{CONVERSATION}/messages?after=0&limit=20')
    assert history.status_code == 200
    assert history.json() == {'messages': [turn()], 'next_after': None}

    assert [(method, path) for method, path, *_ in FakeClient.calls] == [
        ('POST', '/api/v1/conversations'),
        ('POST', f'/api/v1/conversations/{CONVERSATION}/turns'),
        ('GET', f'/api/v1/conversations/{CONVERSATION}/messages'),
    ]
    ask = FakeClient.calls[1][2]
    assert ask['json'] == {'query': QUESTION, 'mode': 'hybrid', 'top_k': 5}
    assert ask['headers']['Idempotency-Key'] == 'same-key'
    token = ask['headers']['Authorization'].removeprefix('Bearer ')
    claims = jwt.decode(token, settings.rag_identity_jwt_secret.get_secret_value(),
                        algorithms=['HS256'], issuer=settings.rag_identity_jwt_issuer,
                        audience=settings.rag_identity_jwt_audience)
    assert claims['sub'] == user_id and claims['exp'] - claims['iat'] == 30 and claims['jti']
    assert FakeClient.calls[0][3]['follow_redirects'] is False
    assert FakeClient.calls[0][3]['trust_env'] is False


def test_spoofed_fields_and_csrf_never_reach_rag(client, database, monkeypatch):
    configured(database, monkeypatch)
    login(client)
    response = client.post('/api/v1/ai/ask', headers={'Idempotency-Key': 'key'}, json={
        'conversation_id': CONVERSATION, 'question': 'q', 'user_id': CONVERSATION,
        'role': 'admin', 'model': 'x', 'upstream_url': 'https://evil.example',
    })
    assert response.status_code == 422 and not FakeClient.calls
    client.headers['X-CSRF-Token'] = 'wrong'
    assert client.post('/api/v1/ai/conversations', json={}).status_code == 403
    assert not FakeClient.calls


@pytest.mark.parametrize('invalid', ['status', 'extra'])
def test_invalid_upstream_contract_is_rejected_without_leaking_inputs(client, database, monkeypatch, caplog, invalid):
    configured(database, monkeypatch)
    login(client)
    body = turn()
    body['response']['answer'] = 'SENSITIVE provider answer'
    if invalid == 'status':
        body['response']['status'] = 'SENSITIVE unknown status'
    else:
        body['response']['provider_debug'] = 'SENSITIVE provider input'
    FakeClient.responses = [(200, body)]
    response = client.post('/api/v1/ai/ask', headers={'Idempotency-Key': 'key'},
                           json={'conversation_id': CONVERSATION, 'question': QUESTION})
    assert response.status_code == 503
    assert response.json()['error']['code'] == 'ai_invalid_response'
    assert response.headers['cache-control'] == 'no-store'
    assert 'SENSITIVE' not in response.text
    assert 'SENSITIVE' not in caplog.text


def test_upstream_auth_failure_does_not_expire_browser_session(client, database, monkeypatch):
    configured(database, monkeypatch)
    login(client)
    FakeClient.responses = [(401, {'detail': 'raw upstream secret'})]
    response = client.post('/api/v1/ai/ask', headers={'Idempotency-Key': 'key'},
                           json={'conversation_id': CONVERSATION, 'question': 'q'})
    assert response.status_code == 503
    assert response.json()['error']['code'] == 'ai_dependency_auth_failed'
    assert 'raw upstream secret' not in response.text
    assert client.get('/api/v1/auth/me').status_code == 200
