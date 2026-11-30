# Mock KB

Synthetic local MVP for a Persian RTL knowledge base, following
`MOCK_KB_SPEC.md` and `IMPLEMENTATION_PLAN.md`. Milestones 1–7 provide infrastructure, a Persian RTL interface, backend authentication,
user management, spaces, hierarchical Markdown pages, and access control. This is not a production deployment. Private PDF attachments are implemented; RAG is absent. Commit 8 adds security and integration regressions and a targeted PDF streaming correction. These additions and the Commit 7 seed/reset suite have not been executed in this change.

## Local setup (Bash / Linux, including AlmaLinux 9.9 x86_64)

Required: Docker Engine/Desktop with Linux containers and Docker Compose v2.
Host Python and Node installations are unnecessary for the container workflow.
Run these commands from the repository root yourself; they have not been run
or verified as part of this scaffold.

```bash
cp .env.example .env
${EDITOR:-vi} .env
```

Replace both password placeholders with local development values. MinIO needs
an access key of at least 3 characters and a secret key of at least 8 characters.
The ignored `.env` is read by Compose, not automatically by Python. Database
credentials are assembled into a SQLAlchemy URL from component variables, so
URL escaping in the password is unnecessary. For a literal `$` in Compose's
environment file, use a single-quoted value. Do not put real secrets in source.

MinIO uses the digest-pinned GHCR image described below; no local binaries are needed.

```bash
docker compose config --quiet
docker compose up --build -d --wait
docker compose --profile tools run --rm migrate
docker compose ps
curl --fail http://localhost:8000/api/v1/health
curl --fail -o /dev/null http://localhost:8000/docs
curl --fail -o /dev/null http://localhost:5173
curl --fail http://localhost:5173/api/v1/health
```

Open <http://localhost:5173> for the Persian RTL knowledge base and
<http://localhost:8000/docs> for OpenAPI. Change these URLs if you change the
example host ports. The frontend restores the current session on load. Inspect `lang="fa"`, `dir="rtl"`, and Persian rendering.

Compose builds install dependencies inside images. No package installation or
lockfile generation has been performed while creating these files. Dependency
ranges are not lockfiles; future builds may resolve different versions. MinIO
uses the digest-pinned mirrored image described below.

## MinIO image and verification

Compose uses the already-pulled third-party mirror:
`ghcr.io/projekt-manager-org/minio@sha256:a1a8bd4ac40ad7881a245bab97323e18f971e4d4cba2c2007ec1bedd21cbaba2`.
This is not an official MinIO registry image. Digest pinning fixes the image
content; it does not establish publisher trust, upstream provenance, or security.
The inspected image metadata identifies server release
`RELEASE.2025-09-07T16-13-09Z` and x86_64. Compose retains `linux/amd64`.

Read-only inspection of the locally pulled image archive found `/usr/bin/mc`
and `/usr/bin/sh`. The existing authenticated `mc alias set` / `mc ready`
health check therefore remains unchanged. The separately pulled client image
`ghcr.io/projekt-manager-org/mc@sha256:eb4ea9884b77704230e2423e9004d2fa738dc272876b9cc41a297d29443b8780`
is not needed or configured. Its executable is not shared with the server.
No custom MinIO build, binary copying, or package installation is required.
Locally downloaded binaries remain ignored by Git.

Run these Bash commands yourself from the repository root. Runtime checks have
not been executed as part of this correction:

```bash
# Configuration and local image identity (RepoDigests must include the pin above).
docker compose config --quiet
docker image inspect ghcr.io/projekt-manager-org/minio@sha256:a1a8bd4ac40ad7881a245bab97323e18f971e4d4cba2c2007ec1bedd21cbaba2 --format '{{json .RepoDigests}} {{.Id}} {{.Architecture}}'
# Start only MinIO, using the already-pulled image.
docker compose up -d --no-build --pull never --wait minio
docker inspect --format '{{.Config.Image}} {{.Image}} {{.State.Health.Status}}' "$(docker compose ps -q minio)"
docker compose exec minio sh -c 'mc alias set health http://127.0.0.1:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null && mc ready health'
# With the backend running from the setup workflow:
docker compose exec backend python -c 'import urllib.request; print(urllib.request.urlopen("http://localhost:8000/api/v1/health").read().decode())'
```

Expect MinIO status `healthy` and the backend response to report `minio` as
`healthy`. See the persistent-data section for a volume recreation check.
Private networking, credentials, startup arguments and storage are unchanged.

## Networking and readiness

Only backend port 8000 and frontend port 5173 are published, bound to
`127.0.0.1`. PostgreSQL and MinIO have no host ports and connect only to the
internal `private` network. The backend joins both networks; the frontend
reaches it on the default network. Browser requests use relative `/api` URLs;
Vite proxies them to `http://backend:8000` inside Compose. Docker service names
are never browser API addresses. `VITE_API_PROXY_TARGET` is server-side Vite
configuration and contains no credentials.

PostgreSQL readiness uses `pg_isready`; MinIO readiness uses the `mc` client included in the pinned
server image. Backend startup waits for both readiness checks; frontend
startup waits for a healthy backend. These dependencies gate initial startup,
not recovery orchestration after a later outage.

`GET /api/v1/health` authenticates to PostgreSQL (`SELECT 1`) and MinIO
(`list_buckets`). It returns HTTP 200 with:

```json
{"status":"healthy","dependencies":{"postgresql":"healthy","minio":"healthy"}}
```

Either failure returns HTTP 503 with overall `unhealthy` and the failed
dependency marked `unhealthy`. Both checks are attempted. Exception text,
credentials, and internal connection details are omitted. PostgreSQL has a
3-second connection timeout and 3-second statement timeout; MinIO uses bounded
connect/read timeouts with retries disabled. The Docker HTTP probe also has a
12-second deadline. Checks target the single local Compose services.

The configured `MINIO_BUCKET` is initialized privately on the first attachment
upload. Connectivity health does not assert that this bucket exists. No anonymous policies, object URLs, or browser storage access
are configured. Local MinIO root credentials are used only by the backend.

## Explicit migrations

The `migrate` service is an opt-in, one-shot command, with no restart policy.
It exits after `alembic upgrade head`; API startup never runs migrations or
creates schema. Revision `0001_auth` explicitly creates only users, groups, user_groups, sessions,
and service_accounts, plus the native PostgreSQL user_role enum. Downgrade removes
these tables and enum. Application startup never creates schema.

Future ORM modules must be imported in `backend/app/db/base.py` so Alembic sees
their metadata. Both Alembic and request-scoped SQLAlchemy sessions use the same
settings. Write handlers will explicitly commit transactions.

## Tests (written, not executed)

`backend/tests/test_health.py` uses pytest and FastAPI TestClient with replaced
dependency checks. No live services or credentials are required. Cases cover
the exact healthy response, PostgreSQL failure, MinIO failure, sanitized error
responses, and both dependencies failing while both are checked.

To run tests yourself in a disposable container with development dependencies:

```bash
docker build --build-arg INSTALL_DEV=true -t mock-kb-backend-tests ./backend
docker run --rm --network none mock-kb-backend-tests python -m pytest
```

The first command installs development dependencies inside the image.

## Logs, restart, and persistent data

```bash
docker compose logs --tail 100 backend frontend db minio
docker compose logs -f backend
docker compose restart
docker compose up -d --wait
docker compose ps
curl --fail http://localhost:8000/api/v1/health
docker volume inspect mock-kb_postgres_data mock-kb_minio_data
docker compose down
```

`restart` retains both named volumes. `up -d --wait` waits for health after
restart. `down` stops/removes containers and networks while retaining volumes;
do not add `--volumes` / `-v` if you want to preserve data. Volume inspection
shows the storage identity; it does not prove application data persistence.
There is no domain data yet. To verify PostgreSQL persistence after the explicit
migration step, inspect Alembic tracking before and after restart:

```bash
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "TABLE alembic_version;"'
```

After migration, expect revision `0001_auth`. To verify MinIO storage persistence without introducing a bucket or anonymous
access, create a harmless marker in the data volume and check it after container
recreation (the marker is retained):

```bash
docker compose exec minio sh -c 'printf "mock-kb-persistence-check\n" > /data/.mock-kb-persistence-check'
docker compose up -d --force-recreate --wait minio
docker compose exec minio cat /data/.mock-kb-persistence-check
```

Expect `mock-kb-persistence-check`. This verifies volume persistence, not the
future attachment upload/download workflow. Persistent volumes are
not backups. No backup automation is provided for this synthetic MVP.

Changing `POSTGRES_PASSWORD` after initialization does not change the existing
database user's password; coordinate database credential changes yourself.
Do not delete volumes as a troubleshooting shortcut if their data matters.


## Commit 2 authentication and administration

Dependency change approved for this milestone: `argon2-cffi>=23.1,<26` only.
The high-level `PasswordHasher` uses Argon2id with 65536 KiB memory, three
iterations, four lanes, a 32-byte hash and a random 16-byte salt. Successful
login upgrades hashes if parameters change. Missing users perform dummy-hash
verification and login failures use the same 401 response. Passwords default to
at least 12 characters (`PASSWORD_MIN_LENGTH`, range 8–128); inputs are capped
at 1024 characters. No password/token values are logged by application code.

Session tokens have 256 bits of randomness; only SHA-256 hashes are persisted.
Sessions expire absolutely after eight hours (`SESSION_TTL_SECONDS`, default
28800); there is no sliding renewal. The `mock_kb_session` cookie has HttpOnly,
SameSite=Strict and Path=/api/v1. Local HTTP uses Secure=false. For HTTPS set
`SESSION_COOKIE_SECURE=true`, and configure exact HTTPS `TRUSTED_ORIGINS`.
Compose passes these settings to backend and one-shot CLI containers. Roles,
active status, and memberships come from PostgreSQL on each request. Logout,
account disabling, and password changes revoke sessions; re-enabling does not
restore them. Invalid, expired, revoked, and disabled sessions return 401.
Already-authorized in-flight requests are not cancelled by concurrent changes.

Login requires an exact allowlisted `Origin`; cross-site Fetch Metadata is
rejected. No credentialed CORS is enabled. Login and GET `/api/v1/auth/me`
return a CSRF token derived by domain-separated HMAC from the opaque session
secret. The CSRF token cannot authenticate as a session. Subsequent unsafe
requests, including logout, require both the trusted Origin and `X-CSRF-Token`.
The token is bound to that session and is never stored as an authorization claim.
Browser clients use same-origin `/api/v1` requests and obtain fresh CSRF state
from `/auth/me` after reload. Login/me responses are marked no-store. CLI HTTP
clients must explicitly send Origin too. The Commit 6 React login form uses this flow.

All `/users`, `/groups`, and membership endpoints require a current admin role.
Lists use `offset` (default 0) and `limit` (default 50, maximum 100). PATCH uses
explicit allowed fields and rejects nulls and unknown fields. Membership PUT
accepts `{"group_ids": ["UUID"]}` and transactionally replaces memberships;
duplicates are deduplicated. Missing referenced resources return 404, uniqueness
and restrictive FK conflicts return 409, invalid inputs return 422. Errors use
`{"error":{"code":"...","message":"..."}}` without input/DB details.
Group deletion removes membership rows transactionally; future permission FKs
must remain restrictive so a conflict rolls the entire deletion back.

### Explicit provisioning (run yourself)

After rebuilding the backend with the approved dependency and applying the
migration, provision the first administrator interactively. Password prompts
use getpass; no password belongs in command arguments or shell history.

```bash
docker compose config --quiet
docker compose build backend migrate
docker compose up -d --wait db minio
docker compose --profile tools run --rm migrate
docker compose run --rm --no-deps backend python -m app.cli create-admin local-admin
docker compose up -d --no-build --wait backend frontend
```

The bootstrap CLI serializes concurrent attempts and refuses if any admin
already exists. Later administrators are created through the admin APIs.
An administrator can disable or demote themselves; maintain another admin if
needed. There is no password recovery or automated emergency recovery.

Provision a dedicated read-only service credential explicitly:

```bash
docker compose run --rm --no-deps backend python -m app.cli create-service local-reader
docker compose run --rm --no-deps backend python -m app.cli revoke-service local-reader
```

The first command prints the token exactly once after commit. Run only in a
trusted terminal without transcript recording and store it securely. Only its
SHA-256 hash is stored. Revocation sets is_active=false. A new unique name is
required to provision another credential. `require_service` validates Bearer
credentials and rejects unsafe methods; it is available for future read-only
integration routes. There are no service-management or integration REST routes.
Service credentials cannot authenticate browser sessions or admin APIs.

### Verification and PostgreSQL tests (written, not executed)

For manual HTTP checks use an interactive client which keeps cookies, sends
`Origin: http://localhost:5173`, POSTs username/password to `/api/v1/auth/login`,
and sends the returned CSRF token in `X-CSRF-Token` on writes. Avoid putting
credentials into shell history. Verify `/auth/me`, admin user/group operations,
logout, and rejection after logout. `/docs` lists explicit input/output schemas.

The integration tests require a dedicated disposable PostgreSQL database owned
by the test user with permission to create schemas. They create a unique schema,
apply the real Alembic migration, exercise APIs and PostgreSQL constraints, then
downgrade and remove only that test schema. Never supply a production database.
SQLite is not used. Existing health tests still use isolated dependency probes.

```bash
# Build a development test image yourself.
docker build --build-arg INSTALL_DEV=true -t mock-kb-backend-tests ./backend
# Set this to an isolated test database reachable from the container network.
read -r -s -p 'Disposable PostgreSQL test URL: ' TEST_DATABASE_URL
export TEST_DATABASE_URL
docker run --rm --network mock-kb_private -e TEST_DATABASE_URL mock-kb-backend-tests python -m pytest
unset TEST_DATABASE_URL
```

The PostgreSQL test suite skips if TEST_DATABASE_URL is absent. It covers login,
cookie flags, token hashing, session invalidation, CSRF and origin checks,
current-role/group changes, admin APIs, conflicts, membership rollback, service
credential separation and revocation, FK constraints, and migration lifecycle.
No tests, linters, formatters, installations, migrations, servers, containers,
or commits were executed during implementation.

Remaining limitations: no rate limiting or password recovery, no session cleanup
job and no password recovery. Audits were added in Commit 5 and the frontend
authentication interface in Commit 6. Deployment assumes a trusted local host and trusted
TLS termination when HTTPS is configured. Digest pinning of mirrored MinIO
images does not establish upstream provenance. Behavior requires review and
execution of the written tests before this milestone is treated as verified.


## Commit 3: spaces, pages, and effective access

Migration `0002_knowledge` depends on `0001_auth` and adds only `spaces`, `pages`,
`space_permissions`, and `page_restrictions`, plus the `space_access_mode` enum.
It adds the `(space_id,parent_id)` index, a version >= 1 check, a composite
same-space parent FK, a supporting `(id,space_id)` unique constraint, and a
hierarchy trigger. Downgrade removes these objects while preserving Commit 2.
The trigger prevents parent/space changes and rejects insert cycles, including
multi-row cycles. No page movement API exists.

New spaces default to private; only admins create/modify spaces and administer
allowlists. All authenticated users may read all_authenticated spaces. Restricted
spaces require membership in at least one allowed group. Empty allowlists deny
non-admins. Admins bypass content restrictions but cannot read deleted pages.
Editors may create/edit/delete effectively accessible pages; viewers only read.

`services/access.py` implements effective access as a recursive PostgreSQL CTE:
start with live root pages in accessible spaces whose own restrictions pass;
enter children only through an accessible live parent and only if the child's
restriction passes. Thus groups combine with OR at each restricted level and
AND across levels. All group memberships and permissions come from current DB
state, without session claims or permission caches. The same visible-page query
serves direct reads, lists, children, edits, deletes, and parent validation, and
is reusable for future attachment checks. Hidden/missing resources return the
same 404 body. Admin-only APIs return 403 to non-admins before disclosing ACLs.

Space/page lists use offset=0 and limit=50 (maximum 100), applying authorization
before pagination. `/spaces/{id}/pages` lists all visible pages in the space;
`/pages/{id}/children` lists direct visible children. Stable ordering is space
key or page created_at/id. Responses contain only each page's own source and
metadata, never embedded descendant content. Markdown is stored and returned
as JSON text without HTML rendering. Titles max 300 characters; Markdown max
2,000,000 characters; descriptions max 100,000; space keys use ASCII letters,
digits, underscores and hyphens. Text rejects NUL and blank names/titles.

Page creation accepts title, content and optional parent_id. No identity,
restriction, version or space overrides are accepted. Parents must be live,
visible, and in the same space. Page PATCH accepts expected_version and title
and/or content; UPDATE checks the expected version atomically and increments it
in PostgreSQL. A stale version returns 409 without overwriting content.

Page writes and ACL mutations lock the containing space for the transaction,
serializing concurrent creates, edits, deletes and permission changes there.
This deliberately favors simplicity over write throughput. Recursive deletion
uses a cycle-safe UNION CTE and one UPDATE, preserving UUIDs and timestamps;
it marks all descendants, increments their versions and returns no hidden child
metadata. An editor allowed to delete a parent deletes its entire subtree,
including more restricted children, as required by cascade semantics. There is
no restore endpoint. Attachments and events remain later milestones.

Allowlist PUT accepts `{"group_ids":["UUID"]}`; page restriction PUT additionally
requires `restriction_enabled`. False with an empty allowlist is unrestricted;
true with an empty allowlist denies non-admins. Group IDs are validated before
replacement; duplicates are deduplicated. Failed validation leaves old state
intact. Existing group deletion now encounters restrictive ACL foreign keys and
returns 409, rolling membership deletion back if the group is still referenced.

### Commit 3 verification commands (run yourself)

These commands have not been executed during implementation. Apply migrations
only to the intended local development database. Tests require a separate
explicitly disposable PostgreSQL database, never the development database.

```bash
docker compose config --quiet
docker compose build backend migrate
docker compose --profile tools run --rm migrate
docker compose run --rm --no-deps backend alembic current
docker compose up -d --no-build --wait backend
curl --fail http://localhost:8000/api/v1/health
docker build --build-arg INSTALL_DEV=true -t mock-kb-backend-tests ./backend
read -r -s -p 'Disposable PostgreSQL test URL: ' TEST_DATABASE_URL
export TEST_DATABASE_URL
docker run --rm --network mock-kb_private -e TEST_DATABASE_URL mock-kb-backend-tests python -m pytest tests/test_knowledge.py -v
docker run --rm --network mock-kb_private -e TEST_DATABASE_URL mock-kb-backend-tests python -m pytest -v
unset TEST_DATABASE_URL
```

The shared PostgreSQL fixture is now in `tests/conftest.py`. It retains the
explicit outer transaction and per-session savepoints, applies the full migration
chain, checks all nine application tables, and exercises downgrade on teardown.
Knowledge tests cover space modes, HR/Engineering isolation, ancestor AND
semantics, empty restrictions, hidden 404s, filtering, roles, parent validation,
Unicode source, stale writes, cascade deletion, immediate ACL/membership changes,
invalid-update atomicity, SQL constraints and cycle rejection. Existing auth tests
remain part of the full suite. Multi-connection race/load tests have not been
added; SQL conditional updates and space locks require runtime review under
concurrency. Already-authorized in-flight requests are not cancelled by later
membership changes. No requirement changes or new dependencies were needed.


## Commit 4: private PDF attachments

Approved runtime dependencies added: `python-multipart>=0.0.34,<1` and
`pypdf>=7.2.0,<8`. No other dependency changes were made for this milestone.
Migration `0003_attachments` depends on `0002_knowledge` and adds only the
approved attachments table, positive-size check, unique object key, restrictive
page/user foreign keys and page_id index. Downgrade removes only this table/index.

The API provides POST/GET `/api/v1/pages/{id}/attachments`, GET
`/api/v1/attachments/{id}`, GET `/api/v1/attachments/{id}/download` and DELETE
`/api/v1/attachments/{id}`. All require current cookie authentication. Upload
and delete additionally require CSRF, trusted Origin and admin/editor role.
Attachment lookup calls the existing page-access evaluator, including current
space policy, ancestor restrictions, current memberships and deletion state.
Hidden/missing attachments return the same 404; storage is never fetched first.
Lists use offset/limit with the existing defaults and maximum. Responses omit
object keys and storage credentials. Uploads use exactly one multipart field
named `file` with application/pdf; no attachment update endpoint exists.

### Upload bounds and PDF validation

`ATTACHMENT_MAX_BYTES` defaults to 10485760 (10 MiB), configurable from 1024
through 104857600 bytes. Compose passes it to the backend. Authorization happens
before multipart parsing. The request stream is capped at the file limit plus
64 KiB multipart overhead; file bytes are also checked independently, returning
413 on overflow. Only one file and no other fields are permitted. Starlette
spools files to disk after its 1 MiB threshold; copying uses 64 KiB chunks into
a private temporary file that is removed on exit. Budget temporary disk for up
to two copies per concurrent upload. Request-server buffers are outside this
application's control; a reverse proxy should enforce its own upload limits
and timeouts for deployments beyond the trusted local MVP.

A Linux subprocess applies a 256 MiB address-space limit, 5 CPU-second limit,
10-second wall timeout and disables core dumps before using pypdf. It verifies
a PDF header, trailing EOF, strict parseable structure, a catalog, 1–10000 pages
and valid page dictionaries/dimensions. Encrypted PDFs are rejected. Parser
failures, resource exhaustion and invalid content return sanitized 422 errors.
The parent never loads the entire PDF into memory; parser allocations are
bounded separately from the upload's byte limit. No content streams are rendered
or text-extracted. Filename/MIME alone never establish validity. Filenames have
path components, controls and unsafe punctuation removed, are length bounded,
and use RFC 5987 percent encoding for download headers.

This is basic structural validation, not malware scanning or full PDF semantic
verification. PDFs may contain scripts/embedded content; downloads use attachment
Content-Disposition and nosniff rather than inline rendering. Use trusted PDF
viewers and do not treat accepted documents as safe executable content.

### MinIO privacy and consistency

Uploads lazily initialize the configured bucket idempotently. A new bucket has
no anonymous policy; an existing bucket with ANY bucket policy is refused rather
than silently accepting public access or modifying administrator policies. The
SDK uses existing MINIO_* settings, TLS certificate verification, bounded
connect/read timeouts and no retries. Bucket initialization never grants access.
MinIO networking, host ports and persistent volume remain unchanged.

Objects use unpredictable 256-bit keys, independent of filenames and page IDs.
Uploads use bounded SDK parts with one upload worker. Metadata is committed only
after successful object upload. Upload failure creates no metadata and attempts
cleanup, including uncertain PUT outcomes. Metadata commit failure rolls back
and checks whether the object key committed before attempting removal. If the
commit cannot be reconciled, the object is retained to avoid deleting bytes
referenced by a successful but unacknowledged commit. The request returns 503,
never success. Failed cleanup or uncertain state emits a generic reconciliation
warning without object keys, filenames, credentials or exception details.

A process crash between object upload and metadata commit can still leave an
orphan. There is no distributed transaction, durable cleanup queue or automatic
garbage collection. Operators should reconcile privately during maintenance:
compare bucket object keys with ALL attachment rows (including deleted rows),
exclude concurrent uploads, and review unmatched objects before removing any.
For missing objects referenced by metadata, restore the original object from a
trusted retained copy if available or explicitly soft-delete the unusable
attachment and upload a replacement. Never expose keys through browser APIs or
blindly delete objects after a network error. Production recovery automation is
outside this milestone. The synthetic MVP has no backups.

Downloads authorize first, open MinIO once, check content length and prefetch
one bounded chunk before returning the response. Missing/unavailable objects
return sanitized 503 without altering metadata. Remaining bytes stream in
64 KiB chunks through FastAPI, never as public/presigned URLs. Resources close
and release on completion, read errors or client disconnect (including before
iteration). A midstream failure terminates the response; HTTP status cannot
change after headers are sent. Content-Length lets clients detect truncation.
Responses are private/no-store. An already-authorized stream is not interrupted
by a later permission change; subsequent requests use current permissions.

DELETE marks metadata deleted without removing MinIO bytes. Page cascade deletion
marks attachments on the entire subtree in the same PostgreSQL transaction as
the pages, using the same timestamp. Uploads/deletes share the existing space
lock with page writes, preventing successful uploads onto concurrently deleted
pages. Stable metadata and physical objects are retained indefinitely; there is
no restore or automatic purge endpoint. Replacement is delete then new upload
with a fresh attachment ID and object key.

### Verification commands (run yourself)

No commands below were executed during implementation. Apply migrations to the
intended local database only. Run tests against explicitly disposable services.

```bash
docker compose config --quiet
docker compose build backend migrate
docker compose --profile tools run --rm migrate
docker compose run --rm --no-deps backend alembic current
docker compose up -d --no-build --wait backend
curl --fail http://localhost:8000/api/v1/health
docker build --build-arg INSTALL_DEV=true -t mock-kb-backend-tests ./backend
read -r -s -p 'Disposable PostgreSQL test URL: ' TEST_DATABASE_URL
export TEST_DATABASE_URL
docker run --rm --network mock-kb_private -e TEST_DATABASE_URL mock-kb-backend-tests python -m pytest tests/test_attachments.py -v
docker run --rm --network mock-kb_private -e TEST_DATABASE_URL mock-kb-backend-tests python -m pytest -v
unset TEST_DATABASE_URL
```

The normal suite mocks MinIO. The existing PostgreSQL fixture applies the full
migration chain and checks upgrade/downgrade. New tests cover upload/download,
roles, CSRF, inherited isolation, revocation, invalid/encrypted/spoofed PDFs,
size bounds, filename safety, immutability, cascades, commit/cleanup failures,
ambiguous commits, missing objects, bounded reads and resource cleanup.

For the explicit real MinIO roundtrip test, prepare an ignored environment file
containing MINIO_ENDPOINT, MINIO_ACCESS_KEY, MINIO_SECRET_KEY, optional
MINIO_SECURE (default false), and TEST_DISPOSABLE_MINIO=yes. Point these ONLY to
a disposable MinIO deployment. PostgreSQL settings are not needed: this test
overrides the storage settings lookup with a test-only configuration model. This test
creates and removes only its own random test bucket. Do not reuse production
storage credentials. With the disposable endpoint reachable on the selected
Docker network:

```bash
docker run --rm --network mock-kb_private --env-file /absolute/path/disposable-storage-test.env mock-kb-backend-tests python -m pytest tests/test_attachment_storage.py -v
```

For manual API checks, authenticate with a cookie-preserving client, trusted
Origin and CSRF header as documented above. Upload a known PDF as multipart
`file`, download through the returned attachment ID and compare SHA-256 hashes.
Revoke group access and confirm 404; delete the parent and confirm attachment
404 after container restart. Do not access MinIO from the browser. API schemas
in `/docs` document the multipart upload without parsing it before authorization.
No frontend, RAG, event-feed or audit-table changes are included.

## Commit 5: producer APIs, change tracking, and audits

Migration `0004_integration` (after `0003_attachments`) adds exactly the last two
approved tables, `change_events` and `audit_logs`, plus the audit created_at index.
It also installs a PostgreSQL sequence and row-trigger function on users, groups,
memberships, service accounts, spaces, pages, allowlists and attachments. These
are database objects, not additional tables. Downgrade removes these triggers,
function, sequence and two tables while preserving the first ten tables.

Every successful changed row creates an event and audit in its mutation's
transaction. This includes bulk SQL cascade deletion, each affected page and
attachment, memberships removed during group deletion, and service CLI changes.
No-op row updates are ignored. Allowlists replaced with multiple rows produce
multiple invalidation events for the affected resource; consumers must be
idempotent. Empty-to-empty replacements have no effective state change or event.
Event types are `<resource>.insert`, `.update`, `.delete`, or
`.permissions_changed` for allowlist/membership rows. Resource types are page,
attachment, space, user, group and service_account. Page restriction flags and
space access modes appear in update metadata. User role/status changes appear
in user updates. Password changes produce only a generic user update, never a
hash or password. Group changes can be treated as authorization invalidations.

Before allocating any event sequence, the shared trigger acquires transaction
advisory lock 42005001, then calls nextval. PostgreSQL holds that lock until the
outer transaction commits or rolls back. Thus transaction B cannot allocate an
event until transaction A's events have committed or disappeared. A later commit
cannot reveal lower-sequence events behind a reader's checkpoint. Multiple
changes in a transaction receive increasing values in trigger execution order;
this order is not a semantic dependency order for rows in a bulk UPDATE. The
sequence is durable across connections/restarts; rollback leaves harmless gaps.
Consumers must use `>` rather than assuming consecutive values. Mutation,
event and audit rollback together. This guarantee assumes all writes retain the
triggers and operators do not reset the sequence, rewrite history, or prune
unprocessed events. Direct insertion into the event table is not an application
interface. PostgreSQL deadlock/timeout aborts fail the mutation atomically;
clients may retry the complete operation. The lock serializes event writers and
can reduce throughput, particularly during uploads holding existing space locks.

Payloads/details use a fixed field allowlist: space_id, page_id, group_id,
version, is_active, role, access_mode, restriction_enabled and deleted_at when
present. No Markdown/PDF bodies, titles, usernames, object keys, passwords,
password hashes or tokens are serialized. Audits share the same safe details.
Authenticated human writes set a transaction-local actor_user_id. Explicit CLI
operations have null actors but identify the affected resource. Failed logins
commit a generic `login.failed` audit with no submitted username/password; login
responses remain indistinguishable. Database failure while recording an audit
fails closed with the existing sanitized database error. There is no audit REST
endpoint, retention job, or audit export in this milestone.

### Service-only integration contract

All integration endpoints require `Authorization: Bearer <opaque-service-token>`.
The existing token hash/active-state lookup is reused. Human cookies alone are
rejected; service tokens confer no human administration privileges. GETs use
the read-only service dependency. The batch POST uses a separate service-only
dependency because it queries permissions without mutating state. Browser CSRF
cookies are not credentials for this interface. Never embed service tokens in
frontend code, URLs, shell history, or request logs.

- GET `/api/v1/integration/documents?cursor=<type:uuid>&limit=50` returns
  `{items:[{type,id,...metadata}],next_cursor:null|string}`. Limit is 1–100;
  ordering is document type then UUID. The opaque-to-consumers cursor is a
  validated type/UUID keyset position. Metadata includes existing safe page or
  attachment response fields except Markdown content; no object keys. Enumeration
  includes restricted/private documents for privileged indexing, but excludes
  deleted documents and those under deleted ancestors. A single SQL statement
  obtains each enumeration page and metadata, avoiding per-item deletion races.
- GET `/integration/documents/{type}/{id}` returns `{type,id,...metadata}`.
  Types are `page` and `attachment`; invalid types return 422, missing/deleted
  resources 404. GET the corresponding `/content` for UTF-8 text/markdown or
  proxied PDF bytes. PDF streaming uses the same bounded reads, safe headers,
  cleanup and sanitized storage failures as human downloads.
- GET `/integration/changes?after=0&limit=100` returns
  `{items:[{sequence,event_type,resource_type,resource_id,payload,created_at}],
  next_after,checkpoint}`. Limit is 1–500. Events strictly exceed after and are
  ordered ascending. checkpoint is the committed high-water mark observed at
  request start; items are bounded by it. next_after is the last returned
  sequence, or the supplied after if empty. Do not advance a processing cursor
  to checkpoint when a limited page has not been fully consumed.
- POST `/integration/permissions/check-batch` accepts
  `{user_id,documents:[{type,id}]}` (maximum 100) and returns
  `{results:[{type,id,allowed}]}` in input order, including duplicates. Unknown
  or disabled users and missing/deleted resources are denied. Current role,
  membership, space and ancestor restrictions use the same SQL visibility query
  as human APIs. Denials disclose no document metadata. Database errors fail
  closed via non-success responses; consumers must not interpret errors as allow.
- GET `/integration/users/{id}` returns the existing safe user schema including
  current role, active status and memberships, or 404. No credential fields.

### Initial synchronization and polling

First call changes with after=0, limit=1 and record its checkpoint C (do not
confuse next_after with this initial high-water mark). Enumerate every documents
page, fetching content by stable type/UUID. Then replay ALL events after C,
following next_after until caught up. Enumerations are keyset pages, not one
long-lived snapshot: inserts behind the cursor, updates, deletion races and
permission changes are covered by replay. Treat missing content during a scan
as a deletion race and reconcile through the feed. Handle permission events by
rechecking affected users/subtrees; there are no confidential bodies in events.
Persist a checkpoint only after all preceding events have been processed
successfully, with idempotent type/UUID upserts/deletes. Preserve checkpoints
across consumer restarts. Recheck authoritative user permissions immediately
before indexed content is used. Already-authorized in-flight requests/streams
are not cancelled by concurrent revocation. No consumer/index/worker is provided.

### Verification (commands for the user; not executed)

```bash
docker compose config --quiet
docker compose build backend migrate
docker compose --profile tools run --rm migrate
docker compose run --rm --no-deps backend alembic current
docker compose up -d --no-build --wait backend
curl --fail http://localhost:8000/api/v1/health
docker build --build-arg INSTALL_DEV=true -t mock-kb-backend-tests ./backend
read -r -s -p 'Disposable PostgreSQL test URL: ' TEST_DATABASE_URL
export TEST_DATABASE_URL
docker run --rm --network mock-kb_private -e TEST_DATABASE_URL mock-kb-backend-tests python -m pytest tests/test_integration.py tests/test_event_ordering.py -v
docker run --rm --network mock-kb_private -e TEST_DATABASE_URL mock-kb-backend-tests python -m pytest -v
unset TEST_DATABASE_URL
```

The event ordering test uses its own random schema in the dedicated test DB,
independent connections, actual commit/rollback, a second writer and an external
reader; it does not mistake released test savepoints for real commits. It also
disposes/reopens connections to check persisted sequences (not an actual database
server restart). Other integration tests reuse the existing fixture and mock
MinIO. Tests cover service separation/revocation, restricted enumeration, PDF and
Markdown retrieval, deletion replay, permission checks, event/audit atomicity,
metadata confidentiality, admin mutations and migration lifecycle. No tests,
migrations, installations, linters, containers, servers or commits were executed
during implementation. No dependencies or approved requirements were changed.

## Commit 6: minimal Persian RTL interface

The frontend now restores the HttpOnly-cookie session through `/api/v1/auth/me`,
provides Persian login/logout, and holds only the returned CSRF token in memory.
All browser API calls use relative `/api/v1` URLs, `credentials: same-origin`,
and no-store fetches through the existing Vite proxy. Unsafe authenticated
requests include X-CSRF-Token; multipart requests let the browser set its own
boundary. No session/service tokens are read by JavaScript or put into browser
storage, URLs or logs. HTTP 401 clears the authenticated view. Refreshing the
session discards workspace state and reloads current role/groups. Late responses
from a cleared session are discarded. Network and API failures have Persian
messages; 403/404 page failures discard selected content and navigation state.

Components: `App.tsx` owns session/login state; `api.ts` centralizes fetch, CSRF,
errors and offset pagination; `Workspace.tsx` provides space selection and an
iteratively traversed hierarchy; `PagePanel.tsx` provides page viewing/editing
and PDF actions; `administration.tsx` contains minimal admin forms; `types.ts`
mirrors the existing safe backend response fields. No backend code, routes,
Docker files or Vite proxy settings were changed for this milestone.

Markdown is displayed as escaped, Unicode-preserving source text in a pre-wrap
view, not rendered HTML. This intentionally keeps the minimal UI free of a new
Markdown/sanitization dependency and prevents raw HTML execution. Editing uses
plain textareas. Page PATCH sends the loaded expected_version. A 409 preserves
the draft and blocks further saves until explicit reload; copy needed draft
text before reloading. Switching pages/spaces can discard unsaved drafts. There
is no movement, rich editor, revision browser, search, or RAG interface.

Viewer controls are read-only; editors can create pages with an accessible
parent and edit/delete accessible content; admins additionally manage spaces,
users, groups, memberships and allowlists. These controls are conveniences only:
FastAPI remains authoritative. Refresh session after external role/group changes;
requests still enforce current permissions server-side. Admin management changes
refresh the session, so self-demotion/disable cannot leave usable stale admin
controls. The UI warns before deleting pages (including descendants) or PDFs.
Allowlist forms distinguish an unrestricted page from an enabled empty
restriction. Operational role and content group membership stay separate.

PDF upload uses one multipart `file` field and displays a busy state. The UI
explains the default 10 MiB cap; the configured server limit remains authoritative
because no public settings API exists. Download fetches the authenticated FastAPI
proxy into a Blob, triggers a browser download, and revokes the temporary URL.
This permits structured 401/403/404/503 handling without MinIO URLs, but buffers
the bounded PDF in browser memory. No inline PDF viewer is provided.

Lists fetch all existing offset pages in batches of 100 to avoid silently
truncating hierarchies or group selections. This is suitable for the small MVP,
not a virtualized large document browser. Navigation depth is visually capped
for readability while traversal retains all levels. Desktop/mobile layout,
explicit labels, keyboard focus and language/direction are included; real
browser usability and accessibility still require manual checks.

### Frontend tests and commands (not executed)

Approved development-only manifest additions: vitest >=3.2.4 <4,
jsdom >=26 <27, @testing-library/react >=16 <17. Added `npm test` and a separate
Vitest configuration without changing the Vite server config. Tests mock fetch
and cover session restoration/login/logout/expiry, cookie/CSRF request options,
role visibility, safe Persian text, pagination, navigation, editing and parent
creation, 409 handling, page/PDF deletion, upload/download, storage failures,
late-response rejection and errors. No packages were installed, tests/builds
run, or lockfile regenerated. The existing package-lock.json is stale relative
to the approved manifest changes; regenerate it yourself before using npm ci.

Run these commands yourself from the repository root when ready. They install
and execute only inside disposable frontend containers; no host Node is needed:

```bash
docker compose config --quiet
docker compose build frontend
docker compose run --rm --no-deps frontend npm test
docker compose run --rm --no-deps frontend npm run build
# With the existing backend already running and migrated:
docker compose up -d --no-deps frontend
```

The existing frontend Dockerfile resolves dependencies via npm install; the
committed lockfile is not used by that workflow. To regenerate the local lockfile
yourself with a suitable host Node/npm installation, run `npm install
--package-lock-only` from frontend/, then review the resulting diff. Dependency
installation and lockfile generation were not performed by the coding agent.

### Manual browser smoke checklist

- Open http://localhost:5173; check Persian labels, lang=fa, dir=rtl, narrow
  mobile layout and keyboard navigation. Change the address for custom ports.
- Log in as admin/editor/viewer; reload to restore the session. Verify logout,
  expiry and disabled-account rejection, and that viewer/admin buttons differ.
- Inspect Network: relative API requests, cookies and CSRF on writes, no service
  credentials, storage URLs or session tokens in JSON/browser storage.
- Select spaces and nested pages, including Persian/ZWNJ and mixed English.
  Check loading, no-content, network failure and hidden/deleted 404 states.
- Create root/child pages; edit and save. Edit the same page in two browser
  contexts, save one, and confirm the other receives 409, retains its draft,
  and requires reload before saving again. Confirm cascade-deletion wording.
- Display Markdown containing HTML/script text and confirm it remains inert.
- Upload/download a valid PDF and compare SHA-256. Try invalid, encrypted,
  empty and oversized PDFs, unavailable storage, and cancelled deletion.
- Change group membership/ancestor restrictions using admin controls. Confirm
  subsequent unauthorized page/PDF requests fail and the selected content clears.
- Exercise user/group creation/updates, memberships, private/restricted spaces,
  and enabled empty restrictions. Confirm self-demotion/disable clears admin UI.

Commit 6 is implemented in source only. No runtime verification is claimed.

## Commit 7: synthetic Persian fixture dataset

The explicit fixture tool creates **8 users, 3 groups, 4 spaces, 20 Markdown pages,
and 5 valid Persian PDF attachments**. These are fixture counts, not total DB
counts. All people, policies, dates, amounts and identifiers are fictional. The
source inventory is `backend/app/seed/dataset.py`; evaluation data is
`fixtures/evaluation.json` with 18 Persian cases and `fixtures/README.md`.
No RAG consumer, prompt-injection detector or evaluation runner is implemented.

| Username | Role | Groups |
|---|---|---|
| seed-admin | admin | none |
| hr-editor | editor | HR |
| hr-viewer | viewer | HR |
| eng-editor | editor | Engineering |
| eng-viewer-seed | viewer | Engineering |
| project-editor | editor | Project Alpha |
| project-viewer | viewer | Project Alpha |
| cross-viewer | viewer | HR + Engineering |

All accounts start active. They use the existing login API and frontend, not a
separate authentication path. Set a nonempty `SEED_PASSWORD` in ignored `.env`
with at least the configured PASSWORD_MIN_LENGTH characters (default 12), maximum
1024. No default is generated or printed. Newly created users get individually
salted Argon2id hashes of this shared development-only password. This password
sharing is intentionally unsuitable for production. Repeated seed execution
requires a valid configured password but NEVER changes existing password hashes,
even if SEED_PASSWORD changed. Manually changed fixture passwords remain changed.
Only `python -m app.seed apply` reads SEED_PASSWORD. The opt-in `seed` Compose
service receives it; backend, frontend, migrations, PostgreSQL and MinIO do not.
Avoid printing rendered Compose configuration containing secrets; use --quiet.

| Space key | Name | Access | Pages |
|---|---|---|---:|
| GEN | عمومی | all_authenticated | 4 |
| HR | منابع انسانی | HR group | 5 |
| ENG | مهندسی | Engineering group | 6 |
| PROJ | پروژه‌ها | Project Alpha group | 5 |

The HR onboarding parent restricts to HR, and benefits inherits it. HR closed
operations has an enabled EMPTY allowlist (admin only). Engineering deployment
restricts to Engineering; its database child additionally restricts to HR.
Thus only cross-viewer (or an admin) can read the joint page/PDF; an Engineering
editor alone cannot. Project content is isolated to Project Alpha. Existing
hierarchical authorization and PDF proxy rules are unchanged.

Pages include current versus superseded leave policies (24 versus 20 days),
unresolved incident-reporting proposals (15 versus 30 minutes), unspecified
support response time, missing Alpha budget/final date, Unicode/ZWNJ/Arabic letter
variants, code fences, and a clearly labeled benign prompt-injection quotation.
PDF-only facts include سپهر-۷۱, day 12 of each month, آبی-۸۸, همکار-۳۶, and نارنج-۵۵.
Questions cover known answers, conflicts, outdated/missing/unsupported facts,
HR/Engineering/project isolation, cross-group access, empty restrictions,
PDF-only facts and treating embedded instructions as untrusted source data.
Every case names a persona, symbolic document IDs, expected access, expected
answer/abstention and a scenario explanation. Symbolic IDs map through the
UUID5 identity function, not a name-based lookup. Human Persian review is required.

### Seed commands (run yourself, never automatic)

Approved PDF dependencies: `reportlab>=5.1.2,<6`,
`arabic-reshaper>=3.1.0,<4` and `python-bidi>=0.6.12,<0.7`. No new tables or
migrations are introduced in Commit 7. The unavailable ReportLab bidi/shaping
extras are no longer requested. Persian joining forms are prepared explicitly,
logical text is word-wrapped using shaped glyph widths, and python-bidi then
reorders each final line. ReportLab draws right-aligned glyphs with native
shaping disabled, without a second bidi/RTL paragraph pass. ZWNJ remains within
its word; an overlong token fails rather than splitting joining sequences. Existing bounded PDF validation
runs before upload; generated files must also meet ATTACHMENT_MAX_BYTES. Provide
an openly licensed Persian-capable **TrueType TTF** font that permits PDF
embedding (for example an appropriately licensed Noto Naskh Arabic TTF). Check
its license yourself. No font downloads happen in builds or seed code; no fonts
or generated PDF files are committed. Font character coverage is checked.
The PDFs embed the font subset; do not supply proprietary/restricted fonts.

Set SEED_PASSWORD by editing ignored .env yourself, then run from repository root:

```bash
docker compose config --quiet
docker compose --profile tools build seed
# Existing services must already be migrated through 0004_integration.
# Replace the host path with YOUR openly licensed TTF; do not use a missing path.
docker compose --profile tools run --rm --volume /absolute/path/OpenPersian.ttf:/seed-font/Persian.ttf:ro seed apply --font-license-confirmed
# Repeat: should report already present; no password or row changes.
docker compose --profile tools run --rm seed apply --font-license-confirmed
```

Only the initial creation needs the font mount. The flag is an operator license
attestation, not an automated legal/license verification. Run during a quiet
maintenance period: the tool takes a transaction advisory lock and table write
locks while checking and creating data. Concurrent web writes may wait or time
out; failures abort atomically. The tool never changes an existing local-admin.

**Existing manual data conflicts are expected in an already-used development DB.**
Any occupied fixture username, group name (including HR/Engineering), space key,
or stable ID without its ownership manifest stops the operation, naming the
conflict where safe. It NEVER reuses, adopts, renames, edits or deletes that
manual resource. Do not delete your manual HR/Engineering data just to make seed
succeed. Use a separate disposable deployment/database and bucket if names clash,
or request a separately reviewed fixture identifier change. There is no force,
merge or adopt flag. PostgreSQL constraints remain active throughout.

### Ownership, idempotency, failure recovery and reset

Resource IDs are stable UUID5 values in a fixed fixture namespace. Names alone
are NEVER proof of ownership. The same transaction creates all DB resources and
a distinct `audit_logs` record: action `seed.fixture.manifest.v1`, resource_type
`seed_fixture`, dataset resource UUID and a fixed manifest UUID. Details contain
version/definition digest, exact ID inventory, a resource/relationship fingerprint
and PDF SHA-256 values. No passwords, password hashes, document bodies or object
keys are placed in the manifest. Snapshot fingerprints include identity,
creation timestamps, parent/space links, content/key digests and ACL relations;
password hashes alone are deliberately excluded so they are never overwritten.

Every subsequent apply/reset validates that manifest, its append-only state
chain, exact actual identities, all owned records and their fingerprint. Missing
rows, edits, unexpected ACL memberships, external child pages or attachments,
ambiguous/branched ownership or changed fixture definitions cause refusal.
An interrupted DB transaction leaves no partially committed fixture. A partial
state without trustworthy ownership is NOT guessed at or adopted. A failed
first run can be retried after rollback/cleanup, but committed inconsistent data
needs private operator investigation. Repeated apply verifies all five stored
PDFs by bounded reads and SHA-256; missing/changed bytes are not silently replaced.

Objects are uploaded privately with random opaque keys, never filename-derived
keys. DB metadata/events/audits/manifest commit together. Upload/DB failures
attempt to remove only keys attempted by this invocation and only after rollback
and verification that no attachment references the key. Lost commit acknowledgements
or failed reconciliation retain possibly committed objects rather than creating
dangling metadata. Failed cleanup reports uncertainty without exposing storage
credentials. A crash between upload and commit can still leave orphan bytes;
use the existing private maintenance/reconciliation procedure, never bucket-wide
delete. No global transaction across PostgreSQL and MinIO is claimed.

Reset is **logical retirement**, not a database wipe or physical purge:

```bash
docker compose --profile tools run --rm seed reset --confirm 'RESET mock-kb-persian-v1'
```

After all ownership/dependency checks, one PostgreSQL transaction disables only
the eight owned users, revokes their sessions, soft-deletes only the twenty owned
pages/five attachments, and sets only the four owned spaces private. All rows,
groups, memberships, PDF bytes, original passwords, audit history and events are
retained. Change triggers emit tombstones/status/access events normally. A new
`seed.fixture.state.v1` audit record links to the prior state; no audit rows are
updated or deleted. A repeated reset reports already retired. `apply` verifies
this exact retired state and reactivates it with original IDs/passwords and PDF
objects, incrementing page versions without restoring old sessions. A reset
therefore does not repair edited fixture content or erase manual changes: it
refuses those cases. No physical-delete/purge command is provided.

Ownership is a fail-closed operational mechanism, not tamper-proof storage against
a database superuser. It assumes trusted DB administration and intact immutable
history. The tool itself never rewrites/deletes that history. A privileged actor
who rewrites manifests and data together can defeat any DB-local ownership proof.
Current sessions, audit/event history, and fixture password changes are permitted
without invalidating ownership; content/role/ACL edits cause refusal. Groups and
retired spaces remain visible to administrators by design. Nothing changes the
schema, approved REST API contract, or regular reset-free startup behavior.

### Tests written, not executed

`backend/tests/test_seed.py` covers creation/repetition, counts, independent
password hashing/login, existing-password/local-admin preservation, name/ID
collisions, partial upload rollback/retry, roles/ancestor access, Unicode,
confirmation/ownership drift/external dependency refusal, session invalidation,
event tombstones, immutable manifest history, logical reset/reactivation,
missing PDFs, DB commit/cleanup failures and ambiguous commit outcomes. API/DB
seed tests use the disposable PostgreSQL fixture and mocked MinIO with a valid
minimal test PDF. Actual Persian generation/validation/extraction is separately
opt-in through TEST_SEED_FONT. No new test fixture database is introduced.

```bash
docker build --build-arg INSTALL_DEV=true -t mock-kb-backend-tests ./backend
read -r -s -p 'Disposable PostgreSQL test URL: ' TEST_DATABASE_URL
export TEST_DATABASE_URL
docker run --rm --network mock-kb_private -e TEST_DATABASE_URL mock-kb-backend-tests python -m pytest tests/test_seed.py -v
# Include actual RTL PDF generation with your openly licensed font:
docker run --rm --network mock-kb_private -e TEST_DATABASE_URL -e TEST_SEED_FONT=/seed-font/Persian.ttf --volume /absolute/path/OpenPersian.ttf:/seed-font/Persian.ttf:ro mock-kb-backend-tests python -m pytest tests/test_seed.py -v
docker run --rm --network mock-kb_private -e TEST_DATABASE_URL mock-kb-backend-tests python -m pytest -v
unset TEST_DATABASE_URL
```

For real seed/MinIO/reset verification, use a separate disposable Compose
project with distinct DB/MinIO volumes and bucket, never production or manual
development data. Run apply twice, log in through the frontend with hr-viewer,
eng-viewer-seed, project-viewer, cross-viewer and seed-admin using SEED_PASSWORD
(or their existing password if already provisioned). Verify the access scenarios
above, download the five PDFs through FastAPI, review shaping and Unicode text
extraction, then explicitly retire/reactivate and confirm UUID/password/history
retention. PDF byte reproducibility depends on using the same font and ReportLab
version; persisted objects are reused rather than regenerated on repeated runs.
No rendering/extraction quality guarantees are claimed without human inspection.

No packages, seed/reset commands, tests, linters, formatters, builds, migrations,
containers, servers or commits were executed during Commit 7 implementation.

The optional `test_seed_with_real_disposable_minio` additionally requires
TEST_DISPOSABLE_MINIO=yes and disposable MINIO_* settings in the test container
alongside TEST_DATABASE_URL and TEST_SEED_FONT. It creates its own random bucket,
checks complete seed/repetition/reset/reactivation, and removes only that test
bucket's objects in teardown. Run with an ignored, operator-prepared environment
file containing ONLY disposable service credentials:

```bash
docker run --rm --network mock-kb_private --env-file /absolute/path/disposable-seed-test.env --volume /absolute/path/OpenPersian.ttf:/seed-font/Persian.ttf:ro mock-kb-backend-tests python -m pytest tests/test_seed.py -v
```

Set TEST_SEED_FONT=/seed-font/Persian.ttf in that file. The opt-in integration
test has not been executed. Never pass the real development .env to it.


### Separate Persian PDF appearance and extraction checks

A readable PDF and correctly ordered extracted Unicode are different properties.
The generator stores presentation-shaped text in visual order. Copy/paste and
extraction may therefore return presentation forms, reverse ordering, or ZWNJ
changes depending on the reader. Normalizing presentation forms alone does not
prove correct logical reading order. The automated text-presence assertion only
checks that PDF text exists; it does not certify future RAG ingestion fidelity.

Review all five PDFs visually for connected Persian letters, intended non-joining
boundaries, punctuation, numbers and mixed English. Separately extract text with
the intended consumer and compare the exact PDF-only facts and logical source
lines from PDFS, including character order and ZWNJ. If extraction is unsuitable,
stop before using the fixtures for retrieval evaluation and consider reviewed
pre-generated PDFs with verified Unicode mappings; do not treat a visual pass as
an extraction pass. Font licensing, private storage and bounded PDF validation
remain unchanged. The source test `tests/test_seed_pdfs.py` covers joining/ZWNJ,
mixed English and digits, punctuation, wrap-before-bidi order, and long-token
failure without requiring PostgreSQL or MinIO. Tests have not been executed.

```bash
# Commands for the operator after reviewing these changes:
docker build --build-arg INSTALL_DEV=true -t mock-kb-backend-tests ./backend
docker run --rm mock-kb-backend-tests python -m pytest tests/test_seed_pdfs.py -v
# Mount a local review directory to retain generated PDFs for separate inspection.
docker run --rm -e TEST_SEED_FONT=/seed-font/Persian.ttf --volume /absolute/path/OpenPersian.ttf:/seed-font/Persian.ttf:ro --volume /absolute/path/pdf-review:/pdf-review mock-kb-backend-tests python -m pytest tests/test_seed.py -k real_persian_pdf_generation --basetemp=/pdf-review/pytest-temp -v
```

Use an empty disposable pdf-review directory: pytest manages its basetemp path.
No commands above were executed by the coding agent.

## Commit 8 — security and integration verification (written, not executed)

This milestone adds regression tests and reviews the existing Commit 1–7
implementation. **No tests, linters, formatters, builds, installations,
migrations, application servers, containers, seed/reset commands, or Git commits
were executed for this change.** Passing results must be established by the
reviewer. The coverage descriptions below describe test design, not proven
security guarantees. Work stops at Commit 8; no RAG functionality is added.

### Coverage and files

| New or extended test file | Boundary checked by test design |
| --- | --- |
| `backend/tests/test_security_auth.py` | Exact login Origin matching; missing Origin/CSRF, incorrect CSRF and cross-site rejection without logout side effects; session rotation and replay; CSRF cannot authenticate; HTTPS login/logout cookie attributes; sanitized credential failures and audits. |
| `backend/tests/test_security_workflows.py` | All 8 seeded users against all 20 pages and 5 PDFs; HR/Engineering/Alpha and cross-group access; service batch decisions against an independently declared expected matrix; same-session membership revocation/restoration, role downgrade and disable; known-UUID and cross-space writes; pagination after filtering; prompt-like fixture content returned as data. |
| `backend/tests/test_security_integration.py` | Every service route rejects absent/invalid/revoked credentials and human credentials; service credentials cannot replace human sessions; malformed batches; private content proxy, metadata/event/audit redaction; deleted resources denied even to admin batch checks; deterministic enumeration across page/PDF cursor boundaries. |
| `backend/tests/test_security_failures.py` | PostgreSQL outage; authorization-query failure on human and batch routes; MinIO outage and recovery; post-flush rollback of mutations and events; event-insert failure rolls back page mutation; malformed JSON; uncertain upload commit/rollback/reconciliation; failed cleanup after a remotely successful PUT; stream setup/read/disconnect cleanup. |
| `backend/tests/test_security_seed.py` | Corrupt inventory, PDF ownership hash, fingerprint and state refuse both apply and reset without mutations; partial seed with lost PUT acknowledgement rolls back data/events/audits, preserves a manual account and permits retry. |
| `backend/tests/test_event_ordering.py` | Actual advisory-lock contention observed in `pg_locks`; first writer commits or rolls back; no uncommitted visibility; second writer cannot allocate a checkpoint out of order; multiple events retain transaction order; safe rollback gaps; independent producer exit and reader process replay. |
| `backend/tests/test_attachment_storage.py` | Existing real MinIO roundtrip now establishes random-bucket ownership before arming cleanup. |
| `frontend/src/api.test.ts`, `frontend/src/App.test.tsx` | JSON/PDF bodies finishing after session replacement are discarded; denied PDF download removes page and attachment actions; HTML and prompt-like documentation remains text. |

Existing tests remain part of the required full run: invalid/disabled login,
expired/revoked sessions and logout; operational roles; all space modes;
multiple restricted ancestors and enabled empty allowlists; attachment
inheritance/deletion/cascade; malformed, encrypted and oversized PDFs; upload
commit acknowledgement loss; durable change-feed pagination/replay and mutation
events; seed ownership and reset preservation. These scenarios are not replaced
by the new tests.

### Targeted corrections and inspection findings

`backend/app/api/routes/attachments.py`: the initial object read was checked
only for emptiness. Later reads were size-checked, but an initial read larger
than the recorded attachment size could be yielded before any such check.
That could send an inconsistent PDF response exceeding its advertised length.
The initial read now rejects excess bytes before response headers, using the
existing sanitized 503 path and storage cleanup. The
`first_chunk_overflow` regression injects exactly this metadata/storage mismatch.
This is an inspection finding with an unexecuted regression, not a reproduced
test failure. There are no schema, dependency, or API shape changes.

The real-MinIO test previously armed bucket deletion before establishing
exclusive test ownership. It now calls `make_bucket` outside the cleanup block;
a collision aborts without removing an existing bucket. This is a test-harness
correction, not a change to production bucket policy.

Frontend inspection found that session cookies are not read by JavaScript;
CSRF stays in memory, requests use same-origin credentials, HTML is rendered
through React text nodes in `pre`, download URLs are temporary blob URLs, and
401/403/404 paths discard session/content as appropriate. No credential logging
was found in the inspected frontend. Existing UI role gates supplement backend
authorization. No frontend production code changed.

### Disposable environment and opt-in behavior

Never use the development/demo database URL, storage deployment, `.env`,
Compose network, or persistent volumes for this verification. The demo
environment may contain manual data. A random schema protects test isolation,
but is not permission to use a persistent database. The test database account
must own its disposable database and be able to create/drop schemas and run the
existing migration chain. The event tests need at least three simultaneous
connections and visibility of their own backend locks. Do not run this suite
with parallel workers; no parallel-run isolation is claimed.

Without `TEST_DATABASE_URL`, PostgreSQL API/seed/event tests skip; pure tests
still run. Without `TEST_DISPOSABLE_MINIO=yes`, real storage tests skip. Without
`TEST_SEED_FONT`, actual Persian PDF generation and the real seeded MinIO
roundtrip skip. A successful run with these skips is **not** full integration
verification. The default API/seed tests use mock storage and a valid minimal
PDF, with the existing bounded parser; they do not validate Persian PDF layout.
Tests generate their fixtures in their own schema and random buckets; never run
the application seed/reset CLI as test preparation.

### Exact AlmaLinux / Docker verification commands

Run manually after review, from the repository root, using Bash on AlmaLinux
x86_64 with Docker Engine already installed and available to your user. These
commands do not read `.env` or use Compose services. Image builds install the
repository's existing dependencies **inside disposable images**. No host Python
or Node installation is required. The MinIO image/platform matches the approved
Compose configuration. Retain this shell's `KB_TEST_RUN` value for cleanup.

```bash
KB_TEST_RUN="mock-kb-security-$(date +%s)-$$"
KB_TEST_NETWORK="${KB_TEST_RUN}-network"
docker network create --internal --label "mock-kb.security-test=$KB_TEST_RUN" "$KB_TEST_NETWORK"

docker build --build-arg INSTALL_DEV=true -t "${KB_TEST_RUN}-backend" ./backend
docker build -t "${KB_TEST_RUN}-frontend" ./frontend

# No host ports, named volumes, development credentials, or demo resources.
docker run -d --name "${KB_TEST_RUN}-db" --label "mock-kb.security-test=$KB_TEST_RUN" \
  --network "$KB_TEST_NETWORK" --network-alias security-db \
  --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_DB=security_test -e POSTGRES_USER=security_test \
  -e POSTGRES_PASSWORD=disposable-test-only \
  --health-cmd 'pg_isready -U security_test -d security_test' \
  --health-interval 1s --health-timeout 3s --health-retries 30 postgres:17-alpine

docker run -d --name "${KB_TEST_RUN}-minio" --label "mock-kb.security-test=$KB_TEST_RUN" \
  --platform linux/amd64 --network "$KB_TEST_NETWORK" --network-alias security-minio \
  --tmpfs /data:rw,mode=1777 -e MINIO_ROOT_USER=security-test-access \
  -e MINIO_ROOT_PASSWORD=disposable-storage-test-only \
  --health-cmd 'mc alias set health http://127.0.0.1:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null 2>&1 && mc ready health' \
  --health-interval 1s --health-timeout 3s --health-retries 30 \
  ghcr.io/projekt-manager-org/minio@sha256:a1a8bd4ac40ad7881a245bab97323e18f971e4d4cba2c2007ec1bedd21cbaba2 \
  server /data

for KB_TEST_SERVICE in "${KB_TEST_RUN}-db" "${KB_TEST_RUN}-minio"; do
  for KB_TEST_ATTEMPT in {1..60}; do
    KB_TEST_HEALTH=$(docker inspect --format '{{.State.Health.Status}}' "$KB_TEST_SERVICE")
    if [ "$KB_TEST_HEALTH" = healthy ]; then break; fi
    sleep 1
  done
  if [ "$KB_TEST_HEALTH" != healthy ]; then
    echo "Disposable test service is not healthy: $KB_TEST_SERVICE" >&2
    break
  fi
done
# Both must print healthy before continuing.
docker inspect --format '{{.Name}} {{.State.Health.Status}}' "${KB_TEST_RUN}-db" "${KB_TEST_RUN}-minio"

# Pure tests; database/real-MinIO/font cases should report skips.
docker run --rm --network none "${KB_TEST_RUN}-backend" python -m pytest -v

# Full PostgreSQL suite; every test migrates its own random schema.
# Real MinIO roundtrip enabled; real seeded PDFs still require the next step.
docker run --rm --network "$KB_TEST_NETWORK" \
  -e TEST_DATABASE_URL=postgresql+psycopg://security_test:disposable-test-only@security-db/security_test \
  -e TEST_DISPOSABLE_MINIO=yes -e MINIO_ENDPOINT=security-minio:9000 \
  -e MINIO_ACCESS_KEY=security-test-access -e MINIO_SECRET_KEY=disposable-storage-test-only \
  -e MINIO_SECURE=false "${KB_TEST_RUN}-backend" python -m pytest -v

# Browser behavior tests and TypeScript/Vite build, without application servers.
docker run --rm --network none "${KB_TEST_RUN}-frontend" npm test
docker run --rm --network none "${KB_TEST_RUN}-frontend" npm run build
```

For the optional real seed/storage roundtrip, supply a readable, openly licensed
Persian TTF as a dedicated local test copy. On SELinux-enforcing AlmaLinux,
`:Z` relabels that copy for container access. Do not point it at a system font
file or a file shared with running services. The font's license and actual PDF
appearance still need human review.

```bash
KB_TEST_FONT=/absolute/path/to/test-copy/Persian.ttf
test -f "$KB_TEST_FONT"
docker run --rm --network "$KB_TEST_NETWORK" \
  -e TEST_DATABASE_URL=postgresql+psycopg://security_test:disposable-test-only@security-db/security_test \
  -e TEST_DISPOSABLE_MINIO=yes -e MINIO_ENDPOINT=security-minio:9000 \
  -e MINIO_ACCESS_KEY=security-test-access -e MINIO_SECRET_KEY=disposable-storage-test-only \
  -e MINIO_SECURE=false -e TEST_SEED_FONT=/seed-font/Persian.ttf \
  --volume "$KB_TEST_FONT:/seed-font/Persian.ttf:ro,Z" \
  "${KB_TEST_RUN}-backend" python -m pytest tests/test_seed.py tests/test_seed_pdfs.py -v
```

Cleanup is limited to containers/network created above. These commands destroy
only this disposable run's tmpfs state after checking its ownership labels;
they do not stop Compose services or remove persistent volumes.

```bash
test -n "${KB_TEST_RUN:?Retain the test run name from the setup shell}"
for KB_TEST_SERVICE in "${KB_TEST_RUN}-db" "${KB_TEST_RUN}-minio"; do
  if [ "$(docker inspect --format '{{index .Config.Labels "mock-kb.security-test"}}' "$KB_TEST_SERVICE")" = "$KB_TEST_RUN" ]; then
    docker rm -f "$KB_TEST_SERVICE"
  fi
done
if [ "$(docker network inspect --format '{{index .Labels "mock-kb.security-test"}}' "$KB_TEST_NETWORK")" = "$KB_TEST_RUN" ]; then
  docker network rm "$KB_TEST_NETWORK"
fi
```

### Limits and manual review

Failure injection simulates exceptions at defined boundaries; it does not
reproduce every TCP failure, storage corruption, database crash, or network
partition. The separate-process test establishes durability across producer
termination and independent reads, not PostgreSQL/MinIO crash durability or
container restart behavior. No stress/load test, external penetration test,
TLS deployment test, PDF malware scan, or LLM prompt-injection defense is
included. Ambiguous commits and failed cleanup intentionally require private
operator reconciliation; tests do not promise automatic cross-store repair.
Once PDF headers have been sent, interrupted streams terminate rather than
changing HTTP status or appending error JSON.

The browser has no push permission-revocation mechanism. Content already
displayed or downloaded cannot be recalled; current access is checked on the
next request. Frontend tests use mocked fetch/jsdom and do not establish
browser cookie, native file-picker, layout, or real-network behavior.

Use a separately provisioned disposable app deployment for manual checks:

1. Sign in as HR and Engineering viewers in separate browser profiles. Try
   known page/PDF UUIDs from the other group; compare hidden/missing 404 bodies.
   Confirm Project Alpha isolation and cross-viewer's joint-review access.
2. Keep an editor tab open while an admin removes membership, changes the role
   to viewer, and disables the account. Reload/download/edit between each
   change; confirm denial and stale content removal on the next request.
3. Check HttpOnly/SameSite/Path, HTTPS Secure cookies, logout replay, and Origin
   and CSRF rejection in browser developer tools. Verify service tokens never
   enter browser storage or requests.
4. Delete an ancestor with restricted descendants and PDFs; confirm all human
   and service content lookups deny deleted resources while the service change
   feed retains every tombstone. Persist a checkpoint and replay after restarting
   only this disposable application deployment.
5. Interrupt a PDF download, temporarily make disposable storage unavailable,
   retry, and inspect for sanitized errors and released connections. Review
   ambiguous commit/orphan cases privately; do not expose object keys in reports.
6. Read the awareness fixture and HTML-like text: it must display as ordinary
   text without navigation, tool execution, or script execution. Review real
   Persian PDFs for shaping, RTL, mixed English, and ZWNJ separately.
