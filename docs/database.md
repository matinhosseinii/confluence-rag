# Database

[Architecture](architecture.md) · [Security](security.md) · [Integration](integration.md)

PostgreSQL stores thirteen application tables, plus Alembic's `alembic_version`
tracking table. The sources are [SQLAlchemy models](../backend/app/db/models.py)
and [explicit migrations](../backend/alembic/versions). UUID defaults and most
timestamps/default values are supplied by the ORM, not database server defaults.
Dates are timezone-aware (`TIMESTAMPTZ`), with application timestamps in UTC.

## Tables

| Table | Columns and keys | Purpose |
| --- | --- | --- |
| `users` | UUID `id` PK; unique `username VARCHAR(100)`; `password_hash TEXT`; `role user_role`; `is_active BOOLEAN`; `created_at` | Human identities. Roles: admin/editor/viewer. |
| `groups` | UUID `id` PK; unique `name VARCHAR(100)` | Content access groups, independent of role. |
| `user_groups` | Composite PK (`user_id`, `group_id`), FKs to users/groups | Current many-to-many memberships. |
| `sessions` | UUID `id` PK; `user_id` FK; unique `token_hash TEXT`; `expires_at`; nullable `revoked_at` | Server-managed human sessions. |
| `service_accounts` | UUID `id` PK; unique `name VARCHAR(100)` and `token_hash TEXT`; `is_active`; `created_at` | Separate privileged service identities. |
| `spaces` | UUID `id` PK; unique `key VARCHAR(50)`; `name VARCHAR(200)`; nullable `description TEXT`; `access_mode space_access_mode`; `created_at` | Content containers; access mode server default is private. |
| `pages` | UUID `id` PK; `space_id` FK; nullable `parent_id`; `title VARCHAR(300)`; `content TEXT`; `version INTEGER`; `author_id` FK; `restriction_enabled`; `created_at`, `updated_at`, nullable `deleted_at` | Latest source and immutable hierarchy. |
| `attachments` | UUID `id` PK; `page_id` FK; `filename VARCHAR(255)`; unique `object_key TEXT`; `content_type VARCHAR(100)`; `size_bytes BIGINT`; `uploaded_by` FK; `created_at`, nullable `deleted_at` | Metadata for immutable private PDFs. |
| `space_permissions` | Composite PK (`space_id`, `group_id`), FKs to spaces/groups | Restricted-space allowlists. |
| `page_restrictions` | Composite PK (`page_id`, `group_id`), FKs to pages/groups | Enabled-page allowlists; the page flag distinguishes inheritance from deny-all. |
| `change_events` | `sequence BIGINT` PK (explicit allocation); `event_type VARCHAR(80)`; `resource_type VARCHAR(30)`; UUID `resource_id`; `payload JSONB`; `created_at` | Durable metadata-only synchronization events. |
| `audit_logs` | UUID `id` PK; nullable `actor_user_id`/`actor_service_id` FKs; `action VARCHAR(100)`; `resource_type VARCHAR(30)`; nullable UUID `resource_id`; `details JSONB`; `created_at` | Mutation/login-failure records and seed ownership history. |
| `webhook_outbox` | UUID `id` PK; unique `change_sequence` FK; state, attempts, next attempt, claim/lease, safe error category and delivery timestamps | Durable notification delivery state. |

All columns are NOT NULL unless identified as nullable. A table PK is unique
and indexed. Unique constraints also create supporting PostgreSQL indexes.
`change_events.resource_id` and `audit_logs.resource_id` are polymorphic UUIDs;
neither has a resource-table FK. This permits retained deletion history. There
is no FK between events and audits, nor a table linking service accounts to groups.

```mermaid
erDiagram
    users ||--o{ sessions : has
    users ||--o{ user_groups : joins
    groups ||--o{ user_groups : contains
    spaces ||--o{ pages : contains
    pages o|--o{ pages : parent_in_same_space
    users ||--o{ pages : authors
    pages ||--o{ attachments : owns
    users ||--o{ attachments : uploads
    spaces ||--o{ space_permissions : allows
    groups ||--o{ space_permissions : grants
    pages ||--o{ page_restrictions : allows
    groups ||--o{ page_restrictions : grants
    users o|--o{ audit_logs : optional_actor
    service_accounts o|--o{ audit_logs : optional_actor
    change_events {
        bigint sequence PK
        string resource_type
        uuid resource_id "polymorphic; no FK"
        jsonb payload
    }
    change_events ||--|| webhook_outbox : notifies
```

## Constraints and indexes

- `pages`: unique (`id`, `space_id`), supporting the composite FK
  (`parent_id`, `space_id`) → `pages(id, space_id)`. Root `parent_id` is NULL.
  Checks require `version >= 1` and disallow self-parenting.
- `page_hierarchy_guard`: an AFTER INSERT / UPDATE OF parent_id, space_id
  trigger calls `enforce_page_hierarchy()`. It forbids movement on updates
  and checks recursive ancestor cycles on inserts, including multi-row inserts.
- `attachments`: `size_bytes > 0`. PDF MIME/content validity and maximum byte
  limits are application checks, not database checks.
- Named indexes: `ix_sessions_user_id`, `ix_pages_space_parent`,
  `ix_attachments_page_id`, `ix_audit_logs_created_at`.
- `user_role` and `space_access_mode` are native PostgreSQL enums. Group/member
  and allowlist composite PKs prevent duplicate pairs.

Foreign keys have no `ON DELETE CASCADE` declarations. Application soft deletion
is distinct from physical FK behavior. Deleting an ACL-referenced group can
fail with a restrictive FK conflict; membership removal rolls back with it.
There is no database RLS configuration. Backend query predicates enforce
content visibility; trusted database administrators can bypass application rules.

## Migration ordering

| Revision | Parent | Objects introduced |
| --- | --- | --- |
| `0001_auth` | none | users, groups, user_groups, sessions, service_accounts; user_role enum; session index |
| `0002_knowledge` | `0001_auth` | spaces, pages, space_permissions, page_restrictions; space_access_mode enum; hierarchy guard and page constraints/index |
| `0003_attachments` | `0002_knowledge` | attachments and its constraints/index |
| `0004_integration` | `0003_attachments` | change_events, audit_logs, audit index, integration_event_sequence, capture function/triggers |
| `0005_webhook_outbox` | `0004_integration` | webhook_outbox, delivery-state enum/indexes, independent change-event outbox trigger |

`0005_webhook_outbox` is the inspected head. `Base` imports models in
[base.py](../backend/app/db/base.py). [env.py](../backend/alembic/env.py) uses
application settings or an explicitly supplied connection for tests. Neither
FastAPI startup nor the seed tool migrates schema. Run migrations explicitly
using [Deployment](deployment.md). Downgrades remove data/schema objects;
they are test-fixture operations, not routine production recovery instructions.

## Permissions, metadata and deletion

Membership and allowlist queries read current PostgreSQL rows. A page with
`restriction_enabled=false` inherits; true requires at least one matching
`page_restrictions` group. True with zero rows denies every non-admin.
Space and each restricted ancestor/current level are combined with AND;
groups within each allowlist combine with OR. See the HR/Engineering example
in [Security](security.md#content-authorization).

Page DELETE performs a recursive traversal, soft-deletes live descendants,
increments their versions and updates their timestamps. It marks live
attachments on that subtree deleted in the same transaction. UUIDs, metadata
and PDF bytes remain. An admin bypass does not make deleted ancestors visible.
Attachment DELETE changes only `deleted_at`; replacement uses a new UUID/key.
No general restore/purge API or historical page revision table exists.

## Transactions and synchronization ordering

Request-scoped sessions close after use; successful write handlers commit
explicitly. Page writes, attachment changes and space/page permission writes
lock the containing space to serialize conflicting operations there. Membership
replacement locks the user and referenced groups. Optimistic version comparison
is part of the page UPDATE predicate. See [knowledge routes](../backend/app/api/routes/knowledge.py).

The `capture_change` row trigger from 0004 runs unchanged on users, groups, user_groups,
service_accounts, spaces, pages, space_permissions, page_restrictions and
attachments. A changed row emits one event and one audit in its own transaction;
identical UPDATE rows are ignored. Session rows are not change-captured.
Membership/allowlist replacements can produce multiple events for one resource.
Bulk cascade operations emit an event for each changed resource. Bulk row order
is not promised to encode parent/child dependencies.

An ordinary sequence is insufficient for synchronization: transaction A could
allocate 10, B allocate and commit 11, and A commit 10 after a reader checkpoints
11. This implementation takes `pg_advisory_xact_lock(42005001)` **before** calling
`nextval('integration_event_sequence')`, and holds it through the transaction.
Another writer cannot allocate until the earlier writer commits or rolls back.
Multiple allocations within a transaction increase in trigger execution order.
The independent 0005 `enqueue_webhook_delivery` trigger runs after each insert
into `change_events`. Mutation, event, webhook outbox row and audit therefore
commit or roll back together without changing 0004's event classification,
sequencing, or audit behavior. Sequence allocations
themselves do not roll back, so gaps are expected. Consumers use `sequence > cursor`.

Webhook workers claim due rows in sequence order using `FOR UPDATE SKIP LOCKED`.
Claims carry random tokens and expiring leases; only the token owner may finish a
claim. An expired in-progress lease is eligible for recovery after a crash. A
successful mutation never waits for HTTP delivery, and terminal delivery failure
does not alter change history.

This property depends on keeping triggers active and not resetting sequences,
rewriting history or pruning unprocessed events. It serializes event-producing
transactions, can encounter deadlock/statement-timeout aborts, and has no
high-throughput claim. Application queries use a 3-second statement timeout.
The [independent-connection tests](../backend/tests/test_event_ordering.py)
exercise contention, rollback and independent-process replay by design.

## Audits and ownership manifests

Mutation details use a fixed allowlist: space_id, page_id, group_id, version,
is_active, role, access_mode, restriction_enabled and deleted_at when present.
They exclude bodies, titles, usernames, credentials and object keys. Human
requests set a transaction-local `mock_kb.actor_user`; the trigger reads actor
settings. CLI/seed operations normally have NULL actors. Integration reads do
not create per-read audit records. Login failures add generic `login.failed`
audits without submitted credentials. There is no audit API or retention job.

The seed tool stores its ownership manifest and state chain in `audit_logs`
without adding tables. It retains immutable historical records by convention;
the database does not enforce append-only audit immutability. A DB superuser
can alter them. [Demo](demo.md#ownership-idempotency-and-reset) covers fingerprints,
conflict refusal, logical retirement and reactivation.

MinIO upload is outside the PostgreSQL transaction. Metadata/events can be
atomic with each other while object bytes are not. Unknown commits and cleanup
failures require private reconciliation; there is no cross-store transaction
coordinator or garbage collector.
