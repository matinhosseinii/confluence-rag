# Mock KB

Synthetic local MVP for a Persian RTL knowledge base, following
`MOCK_KB_SPEC.md` and `IMPLEMENTATION_PLAN.md`. Milestones 1–3 provide infrastructure, a status screen, backend authentication,
user management, spaces, hierarchical Markdown pages, and access control. This is not a production deployment. Attachments and RAG are absent. Commit 3 code and tests have not been executed.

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

Open <http://localhost:5173> for the Persian RTL status screen and
<http://localhost:8000/docs> for OpenAPI. Change these URLs if you change the
example host ports. The frontend displays a single health snapshot on load;
reload to check again. Inspect `lang="fa"`, `dir="rtl"`, and Persian rendering.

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

No bucket is needed or created yet; the configured `MINIO_BUCKET` is reserved
for the attachment milestone. Connectivity health does not assert that this
bucket exists. No anonymous policies, object URLs, or browser storage access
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
clients must explicitly send Origin too. No React login UI is implemented.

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
job, no audit table until the later approved schema milestone, and no frontend
authentication interface. Deployment assumes a trusted local host and trusted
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
