# Architecture

[README](../README.md) · [Deployment](deployment.md) · [Database](database.md) · [Security](security.md)

Mock KB is a local, synthetic Persian documentation system. It provides source
documents and authoritative access APIs for an external RAG service. It contains
no RAG worker, embedding model, vector index, retriever, or answer generator;
its backend exposes a narrow authenticated chat proxy to that separate service.
This description follows the inspected source; runtime verification is tracked
in [Testing](testing.md) and [Limitations](limitations.md).

## Components and networks

```mermaid
flowchart LR
    Browser["Browser: Persian React UI"] -->|"localhost:5173"| Frontend["frontend: Vite / React / TypeScript"]
    Browser -->|"localhost:8000: API or OpenAPI"| Backend["backend: FastAPI modular monolith"]
    Frontend -->|"relative /api requests proxied to backend:8000"| Backend
    RAG["External RAG API"] -->|"service Bearer token: ingestion and permission checks"| Backend
    Backend -->|"short-lived user JWT: fixed chat operations"| RAG
    Worker["webhook-worker: optional notification delivery"] -->|"signed metadata-only POST"| RAG
    Default["Compose default network"]
    Private["Compose private network: internal=true"]
    DB["db: PostgreSQL 17"]
    Minio["minio: private PDF objects"]
    Tools["migrate / seed: explicit one-shot tools"]
    Frontend -.- Default
    Backend -.- Default
    Backend -.- Private
    Backend -.- Integration["External mock-kb-network"]
    RAG -.- Integration
    Worker -.- Default
    Worker -.- Private
    DB -.- Private
    Minio -.- Private
    Tools -.- Private
    Backend --> DB
    Backend --> Minio
    Worker --> DB
    Tools --> DB
    Tools -->|"seed only"| Minio
```

The undirected dotted network edges show membership; the backend joins both
networks. Only FastAPI and Vite publish host
ports, bound to `127.0.0.1`. PostgreSQL and MinIO have no published ports.
`migrate` and `seed` use the private network. Compose service names resolve
inside the relevant network, not in the browser. See [compose.yaml](../compose.yaml).

The Vite server proxies `/api` to `VITE_API_PROXY_TARGET`, normally
`http://backend:8000`. The browser uses its own origin and relative URLs.
There is no credentialed CORS configuration. The current frontend container
runs the Vite development server; it does not serve a production `dist` build.
Docker startup dependencies gate initial readiness, not subsequent recovery.

| Component | Responsibility and source |
| --- | --- |
| React frontend | Session restoration, Persian RTL forms, space/page navigation, chat lifecycle, citation actions, plain Markdown source view, edits and PDF actions; [frontend/src](../frontend/src). |
| FastAPI | Human authentication, admin actions, current content authorization, validated uploads, PDF proxy, integration API, and the fixed RAG chat proxy; [backend/app/api](../backend/app/api). |
| PostgreSQL | Users/groups, session/token hashes, page source, metadata, permissions, transactional events/audits; [models](../backend/app/db/models.py). |
| MinIO | Private immutable PDF bytes; no browser URLs or user access credentials. |
| One-shot tools | Explicit migration, bootstrap account provisioning, owned synthetic seed/reset; no startup seeding or schema creation. |
| Webhook worker | Optional asynchronous HTTPS notifications from the PostgreSQL outbox; no document payloads and no broker. |

## Human request processing

```mermaid
flowchart TD
    Request["Browser /api/v1 request"] --> Proxy["Vite proxy, or direct FastAPI HTTP client"]
    Proxy --> Session["Hash opaque cookie; load PostgreSQL session"]
    Session --> Active{"Unexpired, unrevoked session and active user?"}
    Active -->|no| Unauthorized["401"]
    Active -->|yes| Unsafe{"Unsafe method?"}
    Unsafe -->|yes| CSRF["Exact trusted Origin, Fetch Metadata, session-bound CSRF"]
    CSRF -->|failure| Forbidden["403"]
    CSRF -->|success| Role["Operational role gate where required"]
    Unsafe -->|no| Role
    Role -->|role denied| Forbidden
    Role --> Access["Resource access: space and every restricted page level"]
    Access -->|hidden or missing| Missing["404 with identical resource error"]
    Access -->|allowed| Operation["Read, mutation, or authorized PDF stream"]
    Operation --> Commit["Mutation commits with database events/audits"]
```

Login is a separate unauthenticated path: it checks Origin/Fetch Metadata and
password, then issues a new session and CSRF token. It does not require a prior
CSRF token. Gate order varies by route: admin-only ACL routes reject non-admins
before resource lookup, while content writes check effective visibility and
then editor/admin role. [Security](security.md) explains the resulting status codes.

## Service request processing

```mermaid
flowchart TD
    Caller["Trusted backend service"] --> Token["Authorization: Bearer token"]
    Token --> Account["Hash lookup: active service_accounts row"]
    Account -->|invalid or inactive| Reject["401"]
    Account -->|valid| Route{"Integration route"}
    Route --> Scan["Privileged live document enumeration/content"]
    Route --> Feed["Committed change feed with bounded checkpoint"]
    Route --> Batch["POST permissions/check-batch: read-only query"]
    Batch --> User["Load supplied user's current role, active status and memberships"]
    User --> Decisions["Per-document current access; missing/disabled/deleted denied"]
    Decisions --> Consumer["Future consumer decides what may be disclosed"]
    User -->|database failure| Closed["503; consumer must fail closed"]
```

Service tokens are privileged ingestion credentials. They may read restricted
documents without impersonating a human. The batch `user_id` is trusted only
because the caller is an authenticated backend. Human cookies alone do not
grant this capability. No integration token belongs in frontend code.

## Knowledge and UI model

Spaces contain root pages and nested children. A page's space and parent are
immutable; PostgreSQL enforces same-space relationships and rejects cycles.
Pages keep only the latest Markdown source and integer version. PATCH requires
`expected_version`; a stale write receives 409. Deleting a page logically
deletes its full subtree and attachments, including more restricted children.
There is no general restore API.

An operational role controls actions, while group memberships control content.
The shared recursive PostgreSQL visibility query evaluates live roots and
descendants against current permissions. It also supports PDF and batch checks.
The frontend displays Markdown as escaped source inside `pre`, not rendered
HTML. `lang=fa`, `dir=rtl`, ZWNJ-preserving strings, bidirectional text and an
iterative navigation traversal support the Persian fixture set. UI controls
reflect the loaded role; the backend remains authoritative after role changes.

## PDF upload and download

```mermaid
sequenceDiagram
    participant B as Authenticated browser
    participant A as FastAPI
    participant P as PostgreSQL
    participant V as Bounded PDF subprocess
    participant M as Private MinIO
    B->>A: POST page attachments (one multipart file)
    A->>P: Authorize page; lock containing space; check writer role
    A->>V: Size-bounded temporary PDF; strict structural validation
    V-->>A: Valid or sanitized rejection
    A->>P: Recheck page access
    A->>M: Ensure no bucket policy; upload opaque random key
    A->>P: Commit metadata, event and audit atomically
    Note over A,M: Upload/commit failure: reconcile before object cleanup
    A-->>B: Safe attachment metadata (no object key)
    B->>A: GET attachment download
    A->>P: Current session, page ancestry, permissions and deletion check
    A->>M: GET private object; verify size and prefetch chunk
    A-->>B: Proxied application/pdf; attachment; private, no-store
    Note over A,M: Close response, release connection and clear pool on completion/error/disconnect
```

MinIO cannot join the PostgreSQL transaction. An unknown commit outcome retains
possibly referenced bytes and returns an error; crashes can leave orphan
objects. [Security](security.md#pdf-storage-boundary) describes validation and
[Deployment](deployment.md#private-storage-reconciliation) describes maintenance.

## Change capture and the future integration boundary

PostgreSQL row triggers emit metadata-only change events and audit records in
the mutation transaction. Before allocating a sequence they take transaction
advisory lock `42005001`, held through commit/rollback. This prevents a late
commit from appearing behind a consumed cursor; rollback gaps are allowed.
The mechanism serializes event writers and is not a throughput optimization.

An independent trigger on `change_events` inserts one webhook outbox row for
each event without modifying the authoritative capture function. A separate
bounded-concurrency worker leases rows with PostgreSQL locking and sends a signed
notification containing only a stable delivery ID, sequence watermark and time.
Delivery failure cannot roll back the mutation. Webhooks only wake the consumer;
loss, delay and duplication are repaired through authoritative change-feed replay.

The future RAG service must use the [integration API](integration.md), maintain
its own index and checkpoints, and check current permissions before exposing
source content. It must not query these tables or fetch MinIO objects directly.
Those future components and their security decisions are not implemented here.
