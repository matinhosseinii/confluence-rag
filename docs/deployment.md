# Deployment on a clean Linux machine

[README](../README.md) · [Demo](demo.md) · [Testing](testing.md) · [Limitations](limitations.md)

The primary target is AlmaLinux 9 x86_64, Bash, Docker Engine and the Docker
Compose plugin. This is a local synthetic deployment with loopback-only app
ports, not a production Internet deployment. All commands below are instructions
for the operator; **none was executed for Commit 9**. Fresh-machine installation,
image availability/builds and application behavior still need runtime verification.

## 1. Install or verify host prerequisites

If Git, Docker Engine and Compose already work, use the verification block
below and skip installation. On a fresh AlmaLinux host without conflicting
container packages, the following follows the current [Docker AlmaLinux
installation guide](https://docs.docker.com/engine/install/almalinux/).
If Docker/Podman/runc packages are already installed or a package conflict is
reported, resolve that host-specific situation using the official guide;
do not automatically remove an existing runtime or its data.

```bash
sudo dnf install -y git curl dnf-plugins-core
sudo dnf config-manager --add-repo https://download.docker.com/linux/alma/docker-ce.repo
sudo dnf install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo systemctl is-active docker
sudo docker version
sudo docker compose version
```

Check the repository signing-key fingerprint against the official guide before
accepting an unfamiliar key. Registry/package access requires outbound Internet
connectivity. The repository uses the Compose v2-style `docker compose` command,
with `up --wait`, profiles and build support; legacy `docker-compose` is not assumed.

Either prefix subsequent Docker commands with `sudo`, or explicitly grant your
trusted local login Docker access, then log out and back in:

```bash
sudo usermod -aG docker "$USER"
# Log out and back in before continuing as this user.
git --version
docker version
docker compose version
docker info --format '{{.ServerVersion}}'
```

Docker group access grants root-level host capabilities; see Docker's
[post-installation documentation](https://docs.docker.com/engine/install/linux-postinstall/).
The examples below assume Docker works without sudo. Host Python/Node are not
required. Keep SELinux enabled. [Demo](demo.md) seeding uses bundled PDFs and needs no font mounts.
If using a remote host, loopback ports are on that host; use a reviewed SSH
tunnel rather than changing bindings to public interfaces.

## 2. Clone and configure

```bash
git clone https://github.com/matinhosseinii/confluence-rag.git
cd confluence-rag
git rev-parse HEAD
cp .env.example .env
chmod 600 .env
${EDITOR:-vi} .env
```

Cloning may require repository access. Record the revision when reproducing a
demo. Copy `.env.example` only on a **new checkout**; do not overwrite an
existing `.env`. Replace its password values, including `POSTGRES_PASSWORD=admin`
and the MinIO secret placeholder, before starting anything. Do not commit `.env`.

| Variable | Configure for this deployment |
| --- | --- |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Dedicated local DB/name/password. Defaults in the example are mock_kb/mock_kb; choose a strong local-only password. |
| `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` | Server/app credentials; access key at least 3 characters, secret at least 8. These are the **host-side** names. Compose maps them to MinIO's container-only ROOT variables. |
| `MINIO_ENDPOINT`, `MINIO_SECURE` | Normally `minio:9000`, false on the private Compose network. Endpoint has no URL scheme. True enables HTTPS and certificate verification. |
| `MINIO_BUCKET` | Normally mock-kb-private; created lazily by upload or seed, with no bucket policy. |
| `BACKEND_PORT`, `FRONTEND_PORT` | Host ports, normally 8000 and 5173, bound to 127.0.0.1. Container ports remain 8000/5173. |
| `VITE_API_PROXY_TARGET` | Normally http://backend:8000. Keep the internal container address when host ports change. No credentials belong here. |
| `TRUSTED_ORIGINS` | JSON array of exact browser origins, without paths or trailing slashes. Include each intended hostname/port. |
| `SESSION_COOKIE_SECURE` | false for local HTTP; true only with an appropriate HTTPS setup and matching trusted HTTPS origins. |
| `PASSWORD_MIN_LENGTH` | Default 12, configurable 8–128. |
| `SESSION_TTL_SECONDS` | Default 28800, configurable 60–604800; absolute session expiry. |
| `ATTACHMENT_MAX_BYTES` | Default 10485760 (10 MiB), configurable 1024–104857600. |
| `SEED_PASSWORD` | Leave empty for unseeded development; only explicit seed apply uses it. See Demo. |
| `WEBHOOK_URL`, `WEBHOOK_ALLOWED_HOSTS` | Optional backend-controlled receiver URL and JSON exact-host allowlist. Production requires HTTPS/public resolution. |
| `WEBHOOK_SIGNING_SECRETS` | JSON array of dedicated secrets; first signs, later values support receiver-side rotation verification. Never reuse a service token. |
| `WEBHOOK_ALLOW_PRIVATE_DEV` | Default false. Only true permits HTTP/private addresses for an explicitly trusted local Compose receiver. |
| `WEBHOOK_CONCURRENCY`, `WEBHOOK_MAX_ATTEMPTS` | Bounded parallel delivery and total attempts per delivery. |
| `WEBHOOK_BACKOFF_BASE_SECONDS`, `WEBHOOK_BACKOFF_MAX_SECONDS` | Full-jitter exponential retry bounds; a longer valid Retry-After becomes terminal rather than being shortened. |
| `WEBHOOK_POLL_SECONDS`, `WEBHOOK_LEASE_SECONDS`, `WEBHOOK_LEASE_CLEANUP_MARGIN_SECONDS` | Due-work polling and abandoned-claim recovery; lease must cover the overall timeout plus cleanup margin. |
| `WEBHOOK_*_TIMEOUT_SECONDS` | Separate connect/read/write and overall delivery deadlines. |
| `RAG_API_ORIGIN` | Fixed backend-only RAG origin. The local shared network uses `http://api:8000`; use HTTPS with normal certificate verification across an untrusted network. |
| `RAG_IDENTITY_JWT_SECRET` | Dedicated 32+ character secret shared only with RAG. Empty disables chat safely. Do not reuse session, webhook, or integration credentials. |
| `RAG_IDENTITY_JWT_ISSUER`, `RAG_IDENTITY_JWT_AUDIENCE` | Must exactly match RAG identity-verifier settings. Defaults are `mock-kb` and `rag-api`. |

Default Origin configuration:

```dotenv
TRUSTED_ORIGINS='["http://localhost:5173","http://127.0.0.1:5173","http://localhost:8000","http://127.0.0.1:8000"]'
```

Use literal single quotes around `.env` values containing `$` when needed for
Compose interpolation. The backend constructs its PostgreSQL URL from separate
fields, so do not URL-encode passwords in `.env`. It does not automatically load
this root `.env` when run outside Compose. Exported shell variables can override
`.env`; avoid carrying temporary/demo/test credential overrides into a development
Compose invocation. `POSTGRES_HOST=db` and port 5432 are set by Compose.

Webhook delivery is disabled while `WEBHOOK_URL` is empty. After configuring a
receiver and applying migration `0005_webhook_outbox`, start the optional worker
with `docker compose --profile webhook up -d --no-build webhook-worker`. Stop it
gracefully with the corresponding Compose stop command; pending rows remain in
PostgreSQL and expired in-progress leases recover on restart. The frontend is not
a dependency. See [Integration](integration.md#webhook-notification-contract-version-10)
for the wire/signature contract and terminal retry procedure.

AI chat requires the external `mock-kb-network` and a running RAG Compose stack.
The normal backend joins that network; the frontend does not. RAG's current
Compose service name on the shared network is `api`, while Mock KB is reachable
to RAG as `backend`. Keep both host ports loopback-bound. Configure the same
identity JWT secret/issuer/audience in both stacks before enabling chat.

## 3. Build, start dependencies, and migrate

Run from the repository root, in order:

```bash
docker compose config --quiet
docker compose config --services
docker compose --profile tools build backend frontend migrate
docker compose up -d --wait db minio
docker compose --profile tools run --rm --no-deps migrate
docker compose run --rm --no-deps backend alembic current
```

Expected migration head: `0005_webhook_outbox`. Migration is a one-shot explicit
operation; API startup never creates tables or applies migrations. Stop if it
fails. `--no-deps` on tools avoids unrelated service startup after dependencies
are already healthy. Builds install dependencies inside images. PostgreSQL is
`postgres:17-alpine`; backend is Python 3.12 slim; frontend is Node 22 Alpine.

MinIO is the third-party mirror pinned in [compose.yaml](../compose.yaml):
`ghcr.io/projekt-manager-org/minio@sha256:a1a8bd4ac40ad7881a245bab97323e18f971e4d4cba2c2007ec1bedd21cbaba2`,
with platform linux/amd64. Pinning fixes content, not publisher trust or provenance.
The configured health check assumes `mc` and `sh` inside that image; no separate
client image/local binaries are used. Availability and health require runtime checks.

## 4. Provision the first administrator, then start the app

```bash
docker compose run --rm --no-deps backend python -m app.cli create-admin local-admin
docker compose up -d --no-build --wait backend frontend
docker compose ps
```

Enter and confirm a password at the hidden prompts; do not pass it in argv or
shell history. The CLI refuses if any admin already exists (including a disabled
one). For an existing installation, use the established admin instead of
bootstrapping again. Later admins/users/groups are managed through admin APIs/UI.
There is no password recovery command or last-admin safeguard.

## 5. Check health and use the browser

```bash
curl --fail --silent --show-error http://localhost:8000/api/v1/health
curl --fail --silent --show-error --output /dev/null http://localhost:8000/docs
curl --fail --silent --show-error --output /dev/null http://localhost:5173/
curl --fail --silent --show-error http://localhost:5173/api/v1/health
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "TABLE alembic_version;"'
```

Adjust URLs for custom host ports. Health should return:

```json
{"status":"healthy","dependencies":{"postgresql":"healthy","minio":"healthy"}}
```

Health checks use authenticated PostgreSQL SELECT 1 and MinIO list_buckets.
They do not assert migrations, application data, bucket existence or PDF layout.
Both dependencies are checked on failure, with sanitized HTTP 503 output.
PostgreSQL connection/statement timeouts are bounded; storage retries are disabled.

Open <http://localhost:5173>, sign in as local-admin, and verify Persian labels,
lang=fa/dir=rtl and session restoration after reload. Create a space (private by
default), a root/child page, edit it, upload a valid PDF, then download it through
the app. Set up viewer/editor test accounts and confirm differing actions and
group restrictions. Empty development data is normal; use [Demo](demo.md) for
the complete fixture set. API docs are at <http://localhost:8000/docs>.

The frontend displays escaped Markdown source rather than rendered HTML. A stale
edit returns 409 and retains its draft until explicit reload. Switching pages
can discard drafts. Its loaded role may lag external changes; refresh session
for current controls, while subsequent server requests enforce current state.

## Existing installation, persistence and troubleshooting

PostgreSQL and MinIO use named volumes `mock-kb_postgres_data` and
`mock-kb_minio_data` under the default project name. A custom project name changes
that prefix and selects different resources. Identify the intended deployment
before running migration or provisioning commands. Preserve important data and
use your own reviewed backup procedure; no backup automation is provided.

Changing PostgreSQL DB/user/password environment variables **does not** change
roles/passwords or create a different database inside an initialized PostgreSQL
volume. Keep the established credentials or coordinate explicit database-side
changes. Do not delete volumes to fix an authentication failure. Likewise, take
care before changing MinIO credentials/bucket names on an existing installation.

```bash
docker compose logs --tail 100 backend frontend db minio
docker compose logs -f backend
docker compose restart backend frontend
docker compose up -d --no-build --wait backend frontend
docker volume inspect mock-kb_postgres_data mock-kb_minio_data
```

Inspect logs privately; dependencies may log details outside application error
sanitization. Use `config --quiet`, not a full rendered configuration containing
secrets. For image identity without environment output:

```bash
docker image inspect ghcr.io/projekt-manager-org/minio@sha256:a1a8bd4ac40ad7881a245bab97323e18f971e4d4cba2c2007ec1bedd21cbaba2 --format '{{json .RepoDigests}} {{.Id}} {{.Architecture}}'
```

For persistence verification, record an actual page/PDF ID, version and PDF
SHA-256, restart only the intended application containers, then re-read/download
and compare. Container/volume identity alone does not prove data correctness.
Do not write arbitrary marker files into object-store data directories.

`docker compose down` removes this project's containers/networks but retains
named volumes unless `-v`/`--volumes` is added. It stops development dependencies
shared by the demo; do not use it to stop only the demo. Never use volume deletion
as a routine troubleshooting step. See [demo-only stop commands](demo.md#stop-only-the-demo).

If login writes return 403, check the actual browser Origin and CSRF rather than
disabling the checks. On HTTP, Secure=true prevents normal cookie reuse. If a PDF
fails, distinguish 422 validation, 413 size, 404 authorization/deletion and 503
storage/commit uncertainty. Health is connectivity, not bucket/metadata consistency.

## Private storage reconciliation

PostgreSQL–MinIO has no distributed transaction. A crash or failed cleanup can
leave orphan bytes. During a quiet maintenance period, trusted operators can
compare object keys against **all** attachment rows, including soft-deleted rows,
and review unmatched objects. Exclude in-flight uploads before considering any
removal. Do not publish keys or bucket inventories in browser APIs/reports.

Never delete an object solely because a PUT/commit request returned an error:
the remote operation may have succeeded. If metadata references missing bytes,
privately verify the state and restore the original bytes from a trusted retained
copy if available, or explicitly soft-delete the broken attachment and upload a
replacement. There is no automatic reconciliation, physical purge or restore
command. Do not run bucket-wide cleanup against development or persistent demo data.

All install/build/start/migrate/provision/seed/browser/restart/storage examples
require operator runtime verification. Package repositories, images and dependency
resolution are external inputs; current build reproducibility limits are in
[Limitations](limitations.md).
