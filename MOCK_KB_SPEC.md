# Mock Knowledge Base — Implementation Specification

Status: Approved design baseline, consolidated from the requirements conversation. Scope: local, synthetic, Persian-language Confluence-like knowledge base for a future secure RAG system. **Do not implement RAG here.** Timebox: two working days; prioritize security-critical backend behavior over UI polish.

## 1. Purpose and boundaries

The Mock KB is an independent documentation system exposing authenticated APIs for future ingestion, synchronization, and authoritative access checks. The future RAG service must use these APIs, not direct database or MinIO access. The mock does not implement embeddings, retrieval, answer generation, hallucination prevention, abstention, or prompt-injection defenses; it supplies test content for those future evaluations.

## 2. Approved stack and deployment

- Backend: Python FastAPI, modular monolith; SQLAlchemy ORM, Alembic migrations.
- Database: PostgreSQL for structured data, Markdown content, sessions, audit records, and durable change events.
- PDF objects: private MinIO bucket; PostgreSQL stores metadata and opaque object keys.
- Frontend: minimal React + TypeScript + Vite, Persian RTL; AI-assisted development; no elaborate editor or animations.
- Docker Compose: separate FastAPI, React, PostgreSQL, MinIO containers; localhost-only exposed app ports; private DB and MinIO networking; health checks; separate one-shot Alembic migration step.
- Config: environment variables / ignored `.env`, committed `.env.example` without secrets. No automated backup for synthetic MVP; persistent volumes are not backups.

## 3. Functional model

- Spaces contain root pages; pages may contain nested child pages to arbitrary logical depth. Every page belongs to one space; parent and child must share a space. No page movement in MVP; reject cycles.
- Pages support create, read, edit, cascade soft-delete; Markdown source stored in PostgreSQL `TEXT`, rendered safely; latest version only, integer version starts at 1. Updates require expected version; stale writes return HTTP 409.
- PDFs attach to pages, are immutable, uploaded/downloaded/deleted, and inherit parent page access. To replace, soft-delete and upload a new attachment with new ID. PDFs served via authorized FastAPI proxy, not public MinIO URLs.
- Cascade soft deletion of page descendants and attachments. Deleted resources unavailable through normal APIs immediately; deletion events remain visible to privileged sync.
- Admin can create/disable users, manage groups/memberships, create spaces, and change all permissions. Editors can create/edit/delete content only where authorized; viewers can only read. Permission administration is admin-only.
- Seed synthetic data idempotently; separate explicit reset command. Target: 4 spaces (General, HR, Engineering, Projects), 20 Persian pages, 5 Persian PDFs, 8 users, 3 functional groups (HR, Engineering, Project Alpha). Users: admin; HR editor/viewer; Engineering editor/viewer; Project Alpha editor/viewer; HR+Engineering viewer. Include deliberately conflicting, incomplete, outdated, and prompt-injection test content. Evaluation questions and expected behavior in Persian, with human review. Support ZWNJ, Persian Arabic letter variants, mixed technical English.

## 4. Authentication and authorization

- Human users: local username/password, strong password hash (Argon2id recommended); PostgreSQL-backed server-managed sessions; random opaque cookie tokens, only hashed in DB; HttpOnly, SameSite, Secure in HTTPS; CSRF protection for state-changing browser requests. Logout invalidates session; disabled user immediately loses active access. Recheck account active state and current memberships/permissions for requests.
- One operational role per user: `admin`, `editor`, `viewer`; role stored on `users`. Groups are independent and many-to-many.
- Admin bypasses content restrictions. Non-admin access: must satisfy space policy AND every restricted ancestor AND current page restriction. At each restriction, membership in any allowed group suffices. A page without a direct restriction inherits; an enabled restriction with zero groups denies all non-admins. Spaces can be `private`, `all_authenticated`, or `restricted`; new spaces private by default. Attachment access equals page effective access.
- Group membership changes and permission changes affect access immediately, without waiting for index synchronization. Do not trust browser-supplied user IDs or roles. For unauthorized/nonexistent document lookup, use indistinguishable 404 responses in user APIs. Ensure lists, metadata, PDF bytes, and direct-ID endpoints are trimmed.
- Separate dedicated `service_accounts` table for privileged read-only RAG integration token; store token hash, allow revocation. It may enumerate/index eligible restricted documents and call batch access checks, but cannot mutate content. Integration `user_id` is accepted only from authenticated trusted backend service; do not expose token or integration endpoints to browser clients as a credentialed user capability.

## 5. Database baseline (12 tables)

1. `users`: `id UUID PK`, `username VARCHAR(100) UNIQUE`, `password_hash TEXT`, `role ENUM(admin,editor,viewer)`, `is_active BOOLEAN`, `created_at TIMESTAMPTZ`.
2. `groups`: `id UUID PK`, `name VARCHAR(100) UNIQUE`.
3. `user_groups`: `user_id UUID FK`, `group_id UUID FK`, composite PK.
4. `sessions`: `id UUID PK`, `user_id UUID FK`, `token_hash TEXT UNIQUE`, `expires_at TIMESTAMPTZ`, `revoked_at TIMESTAMPTZ NULL`.
5. `service_accounts`: `id UUID PK`, `name VARCHAR(100) UNIQUE`, `token_hash TEXT UNIQUE`, `is_active BOOLEAN`, `created_at TIMESTAMPTZ`.
6. `spaces`: `id UUID PK`, `key VARCHAR(50) UNIQUE`, `name VARCHAR(200)`, `description TEXT NULL`, `access_mode ENUM(private,all_authenticated,restricted)`, `created_at TIMESTAMPTZ`.
7. `pages`: `id UUID PK`, `space_id UUID FK`, `parent_id UUID FK NULL`, `title VARCHAR(300)`, `content TEXT`, `version INTEGER`, `author_id UUID FK`, `restriction_enabled BOOLEAN`, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`, `deleted_at TIMESTAMPTZ NULL`.
8. `attachments`: `id UUID PK`, `page_id UUID FK`, `filename VARCHAR(255)`, `object_key TEXT UNIQUE`, `content_type VARCHAR(100)`, `size_bytes BIGINT`, `uploaded_by UUID FK`, `created_at TIMESTAMPTZ`, `deleted_at TIMESTAMPTZ NULL`.
9. `space_permissions`: `space_id UUID FK`, `group_id UUID FK`, composite PK.
10. `page_restrictions`: `page_id UUID FK`, `group_id UUID FK`, composite PK.
11. `change_events`: `sequence BIGINT PK`, `event_type VARCHAR(80)`, `resource_type VARCHAR(30)`, `resource_id UUID`, `payload JSONB`, `created_at TIMESTAMPTZ`.
12. `audit_logs`: `id UUID PK`, `actor_user_id UUID FK NULL`, `actor_service_id UUID FK NULL`, `action VARCHAR(100)`, `resource_type VARCHAR(30)`, `resource_id UUID NULL`, `details JSONB`, `created_at TIMESTAMPTZ`.

Constraints/indexes: composite FK or equivalent enforcement for same-space parent, prevent cycles, version >= 1, attachment size > 0, unique keys, FK integrity, indexes `pages(space_id,parent_id)`, `attachments(page_id)`, `sessions(user_id)`, `audit_logs(created_at)`. `change_events.sequence` is ordered/indexed by PK. UTC `TIMESTAMPTZ`; UUID stable identities; deleted_at instead of separate is_deleted. Distinguish unrestricted from empty restrictive allowlist.

**Important design detail:** PostgreSQL `BIGSERIAL` alone does not guarantee commit order under concurrent transactions. Ensure event sequence assignment is transactionally serialized / safe for checkpoints, so late commits cannot be skipped. Database mutation and change event must commit atomically. MinIO cannot join a PostgreSQL transaction: explicitly handle failed uploads, orphan objects, and metadata/object mismatch.

## 6. API contract

Base `/api/v1`; separate user and integration route groups; direct JSON success; consistent errors `{ "error": { "code": "...", "message": "..." } }`; versioned URL. Offset pagination for UI lists, cursor for integration lists and `after=<sequence>` for changes. FastAPI OpenAPI plus short integration guide.

Human/session APIs:
- `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`
- `GET/POST /users`, `GET/PATCH /users/{id}`, `GET/POST /groups`, `PATCH/DELETE /groups/{id}`, `PUT /users/{id}/groups` (admin-only management)
- `GET/POST /spaces`, `GET/PATCH /spaces/{id}`
- `GET/POST /spaces/{id}/pages`, `GET/PATCH/DELETE /pages/{id}`, `GET /pages/{id}/children`
- `GET/POST /pages/{id}/attachments`, `GET /attachments/{id}`, `GET /attachments/{id}/download`, `DELETE /attachments/{id}`
- `GET/PUT /spaces/{id}/permissions`, `GET/PUT /pages/{id}/restrictions` (PUT admin-only)

Service-token integration APIs:
- `GET /integration/documents` (cursor paginated)
- `GET /integration/documents/{type}/{id}`
- `GET /integration/documents/{type}/{id}/content` (Markdown text or PDF bytes)
- `GET /integration/changes?after=<sequence>&limit=<n>`
- `POST /integration/permissions/check-batch` (trusted user ID, document IDs/types, per-document `allowed`)
- `GET /integration/users/{id}` (current identity status/groups)

All paths above are relative to `/api/v1`. Auth failures 401; forbidden actions 403; hidden restricted documents and missing resources 404 in normal document APIs; version conflict 409; invalid input 422. Read-only service account cannot write. Verify effective authorization before PDF streaming and before RAG content reaches model (latter enforced by future RAG system).

## 7. Synchronization and reliability

- Full initial enumeration of existing pages and PDFs **once**, with a recorded change checkpoint and subsequent replay to cover changes during scan. Persist search index and checkpoint in the future RAG system so container restarts do not force full reindex.
- Mock KB emits durable events for page create/update/delete, attachment create/delete, permission changes, group membership changes, and relevant user status changes. Cascading delete identifies each affected resource. Event payloads contain IDs/metadata, not document bodies.
- RAG worker will poll change feed incrementally (initially configurable 10–30 s), process idempotently, persist successful checkpoints, and track failed events separately for retry without blocking unrelated events.
- **Security independent of polling:** future RAG must enforce authoritative permission/deletion checks before use of retrieved content; fail closed on check failures. No stale permission cache as sole authority.
- Audit logs record login failures and important content, user/group, and permission changes; never log passwords/tokens or full confidential document bodies.

## 8. Security and tests

- All user and integration APIs authenticate and authorize on backend; prevent IDOR, direct PDF exposure, disabled-session reuse, viewer writes, editor permission changes, and cross-group data access.
- PDF uploads validate type by content, size limits, basic PDF integrity; private MinIO; no presigned user downloads. Sanitize Markdown rendering against XSS. Handle CSRF for session-authenticated mutations.
- Automated pytest/FastAPI TestClient backend tests and manual frontend smoke tests. Required scenarios: HR vs Engineering read isolation; editor/viewer write restrictions; inherited page/attachment access; admin full access; immediate user disable and group revocation; soft delete and cascade; optimistic-lock 409; durable/replayable events; service token read-only; PDF proxy authorization; Persian text and RTL rendering; failure recovery.
- Explicit migrations; Docker health checks for DB, MinIO, FastAPI. Synthetic data is disposable; no automated backups.

## 9. Out of scope

Actual RAG implementation, production SSO/OIDC, individual-user ACLs, explicit deny rules, page movement, full revision history, editable/replaced PDF bytes, non-PDF attachments, comments, rich text WYSIWYG, native KB full-text search, collaborative editing, advanced frontend, message broker, Redis, Kubernetes, automated backups, production network deployment.

## 10. Implementation priority and open technical details

Build a tested backend and integration contract before UI polish. The two-day timebox may require a reduced *demonstration fixture* (e.g. 10–12 pages and 3 PDFs) before expanding to the approved 20/5 dataset. Do not silently drop critical authorization, session, or change-feed safeguards. Exact field-level Pydantic schemas, token rotation policy, session TTL, file size limit, audit retention, and reset semantics are implementation details to set explicitly and document; avoid inventing organizational policies. If full scope cannot be completed safely, report deviations clearly.
