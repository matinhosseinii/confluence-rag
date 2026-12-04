"""Focused BFF security tests; PostgreSQL remains opt-in through conftest.py."""
import json

import jwt
from pydantic import SecretStr

from test_auth import login


CONVERSATION = '11111111-1111-4111-8111-111111111111'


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
        'sequence_number': 1, 'question': 'پرسش', 'created_at': '2026-01-01T00:00:00Z',
        'unavailable': False, 'response': {'status': 'complete', 'answer': 'پاسخ',
        'generation_source': 'system', 'citations': []},
    }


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
                           json={'conversation_id': CONVERSATION, 'question': 'پرسش'})
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert client.get(f'/api/v1/ai/conversations/{CONVERSATION}/messages?after=0&limit=20').status_code == 200

    assert [(method, path) for method, path, *_ in FakeClient.calls] == [
        ('POST', '/api/v1/conversations'),
        ('POST', f'/api/v1/conversations/{CONVERSATION}/turns'),
        ('GET', f'/api/v1/conversations/{CONVERSATION}/messages'),
    ]
    ask = FakeClient.calls[1][2]
    assert ask['json'] == {'query': 'پرسش', 'mode': 'hybrid', 'top_k': 5}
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
