# Mock KB

Synthetic local MVP for a Persian RTL knowledge base, following
`MOCK_KB_SPEC.md` and `IMPLEMENTATION_PLAN.md`. Only milestone 1 is implemented:
infrastructure and a status screen. This is not a production deployment.
Authentication, domain tables, content APIs, attachments, and RAG are absent.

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
creates schema. The versions directory is intentionally empty at this milestone;
no domain tables or artificial baseline revision are defined. Alembic may
initialize its own version tracking table when invoked.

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

With no revisions, the table may be empty. To verify MinIO storage persistence without introducing a bucket or anonymous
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
