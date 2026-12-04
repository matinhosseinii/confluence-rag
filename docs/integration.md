# Service integration API

[Architecture](architecture.md) · [Database](database.md) · [Security](security.md) · [Testing](testing.md)

This is the source API for a **future** RAG backend, not an implemented RAG
pipeline. All routes below are relative to `/api/v1/integration` and defined in
[integration.py](../backend/app/api/routes/integration.py). Interactive schemas
are available at `/docs` and `/openapi.json` on the running backend.

## Webhook notification contract (version 1.0)

Webhooks are an optional low-latency hint. The durable change feed remains the
only authoritative source: on every valid notification, the receiver replays
`GET /changes?after=<its durable checkpoint>` until caught up. It must not treat
the notification as a document mutation or advance a checkpoint merely because
the webhook arrived.

The worker sends `POST` to the single backend-controlled `WEBHOOK_URL`, with
redirect following disabled and `Content-Type: application/json`. JSON is UTF-8,
sorted by key, compact (no insignificant whitespace), and contains exactly:

```json
{"checkpoint":42,"delivery_id":"11111111-1111-4111-8111-111111111111","event_timestamp":"2026-01-01T00:00:01Z","schema_version":"1.0"}
```

`delivery_id` is the stable outbox UUID and remains unchanged across attempts;
`checkpoint` is the strictly increasing, possibly non-consecutive change-event
sequence that caused this notification. `event_timestamp` is the UTC event time.
No body/title/user/group/permission/PDF data or credential is present.

Headers are:

- `X-Mock-KB-Webhook-Delivery`: the same stable UUID.
- `X-Mock-KB-Webhook-Timestamp`: Unix time in whole seconds as ASCII decimal.
- `X-Mock-KB-Webhook-Signature`: `v1=<lowercase hex HMAC-SHA256>`.

The exact signing input is `ASCII(timestamp) || 0x2e || exact_request_body_bytes`.
The HMAC key is the UTF-8 signing secret. Receivers must verify the timestamp is
within their configured window (the producer publishes
`WEBHOOK_TIMESTAMP_WINDOW_SECONDS`, default 300), calculate against the exact raw
body before JSON parsing, and use constant-time comparison. During rotation,
place the new secret first in `WEBHOOK_SIGNING_SECRETS` and retain old secrets
after it until the maximum delivery/replay window has elapsed. The producer signs
only with the first secret; the provided verifier accepts every configured secret.
Webhook secrets are independent of integration service-account tokens.

Any HTTP 2xx is an acknowledgment. All other statuses are failures. Only 408,
425, 429, 500, 502, 503 and 504 are retried; a valid `Retry-After` delta or HTTP
date is never shortened. A value beyond the configured maximum becomes terminal
instead of retrying early. Transport/timeouts retry with full-jitter exponential
backoff. Other statuses, invalid destinations, and retry exhaustion become terminal. Receivers must store/process by `delivery_id`
idempotently: a crash can produce the same signed notification more than once.

## Delivery configuration and operations

Set a URL only when a receiver exists. `WEBHOOK_ALLOWED_HOSTS` is a JSON list of
exact destination hostnames. HTTPS is mandatory and every resolved address must
be public unless `WEBHOOK_ALLOW_PRIVATE_DEV=true`; that development flag also
allows HTTP and private Compose service addresses. URL credentials/fragments are
rejected, resolution is checked before every attempt, and the connection is made
directly to the selected validated IP. HTTPS still uses the configured hostname
for `Host`, SNI and certificate verification. There is no second DNS lookup,
redirect following, connection pool, or environment-proxy use. Never enable the
development exception for an untrusted deployment.

One absolute wall-clock deadline covers DNS resolution, TCP connection, TLS
handshake, request transmission/backpressure and receipt of the complete HTTP
response-header block. TCP/TLS/write/read operations are nonblocking and are
cancelled by that deadline; timeout handling aborts the transport before the
database claim is released. A resolver call that outlives the deadline runs only
in a disposable daemon thread and cannot open a socket; resolver threads are
globally capped to prevent accumulation. Requests are capped at
16 KiB of payload and response headers at 64 KiB; response bodies are not read.

`WEBHOOK_CONCURRENCY`, `WEBHOOK_MAX_ATTEMPTS`, base/maximum backoff, poll/lease
intervals, cleanup margin, and connect/read/write/overall timeouts are independently bounded
in `.env.example`. Start with:

```bash
docker compose --profile webhook up -d --no-build webhook-worker
```

SIGTERM/SIGINT stops new claims and allows active bounded requests to finish.
Thus shutdown waits no longer than active real request deadlines plus database
cleanup; abandoned claims remain recoverable by lease expiry.
The worker does not need the frontend. PostgreSQL retains pending/retry/terminal
state over restarts; an expired lease recovers a claim abandoned by a killed
worker. Multiple workers safely use `SKIP LOCKED`.

An authenticated administrator can read safe counters from
`GET /api/v1/webhooks/status`. It reports pending, in-progress, succeeded,
retryable and terminal counts, oldest pending age, and attempt totals/maxima.
`POST /api/v1/webhooks/{delivery_id}/retry` resets only a terminal delivery to
pending; it never edits or recreates the authoritative change event. These human
operations use the normal session, trusted Origin and CSRF controls. Persisted
errors and worker logs contain categories only, never response bodies, payloads,
URLs or secrets.

## Authenticate as a service

Provision/revoke explicitly against the intended database:

```bash
docker compose run --rm --no-deps backend python -m app.cli create-service rag-local-reader
docker compose run --rm --no-deps backend python -m app.cli revoke-service rag-local-reader
```

These are separate operations: do not revoke until the credential is no longer
needed. Creation prints the opaque token once after commit; store it securely,
using a trusted terminal without transcript recording. Names are unique and
revocation does not free the name. Only a SHA-256 hash is stored. There is no
service-management REST API. For the demo, substitute `demo-backend` and the
explicit two-file Compose invocation from [Demo](demo.md).

Requests require `Authorization: Bearer <service-token>`. Human cookies alone
receive 401. Service credentials do not grant human administration or content
mutation capability. Integration GETs are read-only; the batch-check POST is a
read-only query with a separate service authentication dependency. It does not
use human cookies, Origin or CSRF for authentication. Never embed this secret
in React, browser storage, query strings or request logs.

## Routes and pagination

| Method and route | Parameters | Response |
| --- | --- | --- |
| GET `/documents` | `cursor` optional string, max 64 chars; `limit` default 50, range 1–100 | `{items: [...], next_cursor: string \| null}` |
| GET `/documents/{kind}/{resource_id}` | `kind`: page or attachment; UUID | Safe metadata with `type`, excluding page content/object key |
| GET `/documents/{kind}/{resource_id}/content` | Same kind/UUID | UTF-8 Markdown text or proxied PDF bytes |
| GET `/changes` | `after` default 0, nonnegative; `limit` default 100, range 1–500 | `{items: [...], next_after, checkpoint}` |
| POST `/permissions/check-batch` | JSON user_id UUID and documents list, at most 100 entries | `{results: [{type,id,allowed}, ...]}` |
| GET `/users/{user_id}` | UUID | Current safe user identity/status/role/groups |

Document enumeration is privileged: it includes private/restricted live
documents regardless of human group membership. Deleted pages, attachments and
resources under deleted ancestors are excluded, including for service content
fetches. Metadata is obtained in the enumeration query itself. No object key,
password/session/service hash, or credential is returned.

Enumeration orders by `(type, UUID)`: attachments precede pages. Its keyset
cursor has the current implementation form `type:uuid`; consumers should store
and resend `next_cursor`, not construct or interpret it as a change checkpoint.
When `next_cursor` is null the scan is complete. It is not a snapshot across
requests. Human list APIs instead use offset/limit (defaults 0/50, maximum 100)
after authorization filtering; they are not the ingestion interface.

## Request and response examples

The following UUIDs/timestamps are illustrative schema examples, not stable
seed IDs. Obtain real IDs from enumeration. A page metadata response contains:

```json
{
  "type": "page",
  "id": "11111111-1111-4111-8111-111111111111",
  "space_id": "22222222-2222-4222-8222-222222222222",
  "parent_id": null,
  "title": "راهنمای آزمایشی",
  "version": 1,
  "author_id": "33333333-3333-4333-8333-333333333333",
  "restriction_enabled": false,
  "created_at": "2026-01-01T00:00:00Z",
  "updated_at": "2026-01-01T00:00:00Z",
  "deleted_at": null
}
```

`GET /documents?limit=1` wraps metadata in `items` and may return
`"next_cursor":"page:11111111-1111-4111-8111-111111111111"` if more items remain.
An attachment item contains exactly `type`, `id`, `page_id`, `filename`,
`content_type`, `size_bytes`, `uploaded_by`, `created_at`, and `deleted_at`.
Individual metadata endpoints have the same fields as enumeration items.

`GET /documents/page/{id}/content` returns the actual Markdown source with
`Content-Type: text/markdown; charset=utf-8` and no-store. It is not a JSON
envelope or rendered HTML. PDF content returns `application/pdf`, safe
attachment disposition, Content-Length, nosniff and private/no-store through
FastAPI. It never redirects to MinIO. Close streaming responses even after
cancellation; setup failures are sanitized 503s and midstream failures truncate.

Batch request:

```json
{
  "user_id": "33333333-3333-4333-8333-333333333333",
  "documents": [
    {"type": "page", "id": "11111111-1111-4111-8111-111111111111"},
    {"type": "attachment", "id": "44444444-4444-4444-8444-444444444444"}
  ]
}
```

Response (illustrative decisions):

```json
{"results":[
  {"type":"page","id":"11111111-1111-4111-8111-111111111111","allowed":true},
  {"type":"attachment","id":"44444444-4444-4444-8444-444444444444","allowed":false}
]}
```

Results preserve input order and duplicates; empty batches are accepted.
Unknown fields, invalid types/UUIDs, null documents or more than 100 entries
are rejected with 422. `type` is always page or attachment. Unknown/disabled
users and absent/deleted/inaccessible documents return false without document
metadata. Admin still cannot access deleted resources. Reads use current
PostgreSQL memberships/permissions, independently of synchronization freshness.

`GET /users/{id}` returns `id`, `username`, `role`, `is_active`, `created_at`
and `groups:[{id,name}]`. A disabled existing user returns `is_active:false`;
a nonexistent user returns 404. This endpoint provides identity state, not a
permission grant or a way for an untrusted browser to assert identity.

## Change feed and event semantics

Example after a page update:

```json
{
  "items": [{
    "sequence": 42,
    "event_type": "page.update",
    "resource_type": "page",
    "resource_id": "11111111-1111-4111-8111-111111111111",
    "payload": {
      "space_id": "22222222-2222-4222-8222-222222222222",
      "version": 2,
      "restriction_enabled": false
    },
    "created_at": "2026-01-01T00:00:01Z"
  }],
  "next_after": 42,
  "checkpoint": 45
}
```

Items have `sequence > after`, in ascending order, bounded by a committed
high-water `checkpoint` captured at request start. `next_after` is the last
returned sequence, or the supplied `after` when empty. A limited page may end
before checkpoint; **do not advance to checkpoint while unprocessed events
remain**. Sequence gaps from rollback are normal. Use `>`, not cursor+1.

Event types are `<resource>.insert`, `.update`, `.delete`, and
`.permissions_changed` for membership/allowlist rows. Resource types are page,
attachment, space, user, group, service_account. A soft-deletion transition
emits `.delete`; a page restriction flag change is a page update; space mode
and user role/status changes are updates. Cascades identify each affected page
and PDF. Replacing an allowlist can emit several invalidations for one ID.
Identical row updates and empty-to-empty allowlist replacements produce no
effective change event.

Payload fields are allowlisted metadata: space_id, page_id, group_id, version,
is_active, role, access_mode, restriction_enabled, deleted_at when present.
They contain no document bodies, titles, usernames, storage keys or credentials.
Events are invalidation signals; fetch current state rather than interpreting
them as full documents or a dependency-ordered transaction log.

The [database trigger mechanism](database.md#transactions-and-synchronization-ordering)
locks before sequence allocation until commit/rollback. This prevents lower
sequence events becoming visible after a higher committed checkpoint. It
depends on intact triggers/history and does not eliminate deadlocks/timeouts.
No retention/pruning job is implemented; operators must preserve unprocessed events.

## Initial scan, replay and ongoing synchronization

1. Call `/changes?after=0&limit=1` and record its **checkpoint C** as a scan
   boundary. Its next_after is not that boundary when history contains many events.
2. Scan `/documents`, following every next_cursor. Retrieve Markdown/PDF content
   by `(type,id)` and maintain the future consumer's own index. A 404 during
   scanning can be a concurrent deletion; reconcile through replay.
3. Replay all events after C, following next_after until caught up. This covers
   inserts behind a document cursor, updates, permission changes and deletions
   during the non-snapshot scan. A cursor alone is not a consistent snapshot.
4. Apply upserts/deletes idempotently by document type and stable UUID. Permission
   and ancestor/space changes can invalidate descendants; membership/status
   changes invalidate affected users. Re-fetch current state when needed.
5. Persist the index, processing state and successful checkpoint across consumer
   restarts. Advance a contiguous successful watermark only after work is durable.
   If processing later events despite failures, retain durable per-event retry
   records so advancing a polling cursor cannot silently lose failed work.
6. Poll incrementally at a chosen interval (the plan suggests 10–30 seconds;
   Mock KB provides no worker or polling configuration). Replay on restart;
   repeated full enumeration is not a requirement if index/checkpoints persist.
7. Before retrieved content reaches an answer model or user, batch-check current
   human permissions and deletion state. Obtain user identity from a trusted
   authentication path. Exclude denied documents from content, citations and
   explanations. Errors, timeouts and incomplete decisions must fail closed.

Indexing, extraction fidelity, embeddings, retrieval, reranking, answer quality,
hallucination/abstention decisions and LLM prompt-injection defenses belong to
the future RAG implementation. The awareness fixture is ordinary source text.
Permission checks are request-time decisions, not permanent grants or a promise
to cancel a stream after a concurrent revocation.

## Safe local HTTP examples

Run against a chosen local backend with an already provisioned token. The
function sends the token through curl configuration on stdin rather than in
argv; do not enable shell tracing or curl verbose/request tracing.

```bash
KB_API=http://localhost:8000/api/v1/integration
read -r -s -p 'Service token: ' KB_SERVICE_TOKEN
printf '\n'
kb_service() {
  curl --fail-with-body --silent --show-error --config - "$@" <<EOF
header = "Authorization: Bearer ${KB_SERVICE_TOKEN}"
EOF
}
kb_service "$KB_API/documents?limit=50"
kb_service "$KB_API/changes?after=0&limit=100"
read -r -p 'Enumerated page UUID: ' KB_PAGE_ID
kb_service "$KB_API/documents/page/$KB_PAGE_ID"
kb_service "$KB_API/documents/page/$KB_PAGE_ID/content"
read -r -p 'Current human user UUID: ' KB_USER_ID
kb_service --request POST --header 'Content-Type: application/json' \
  --data "{\"user_id\":\"$KB_USER_ID\",\"documents\":[{\"type\":\"page\",\"id\":\"$KB_PAGE_ID\"}]}" \
  "$KB_API/permissions/check-batch"
kb_service "$KB_API/users/$KB_USER_ID"
unset KB_SERVICE_TOKEN
unset -f kb_service
```

Use only actual UUIDs returned by trusted APIs, and avoid sharing confidential
response bodies. Application errors use `{"error":{"code":"...","message":"..."}}`;
401 means invalid/missing/revoked credentials, 404 missing/deleted resource,
422 invalid input/cursor, and 503 database/storage unavailability. Consumers
should handle non-success and interrupted transport generically rather than
depend on every framework-generated error having the same body shape.
These examples are source-reviewed and still require runtime verification.
