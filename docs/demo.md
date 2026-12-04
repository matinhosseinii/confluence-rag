# Reproducible synthetic demo

[Deployment](deployment.md) · [Security](security.md) · [Testing](testing.md) · [Evaluation fixtures](../fixtures/README.md)

The demo uses PostgreSQL database **mock_kb_demo**, MinIO bucket **mock-kb-demo**,
backend port **8001**, and frontend port **5174**. It can share the existing `db`
and `minio` servers while keeping data separate from development. This is logical
resource separation with shared server credentials, not a separate security
tenant or disposable-by-default environment. Preserve any existing manual demo
data. No commands in this guide were executed for Commit 9.

## Dataset and personas

The [dataset definition](../backend/app/seed/dataset.py) supplies 8 users, 3 groups,
4 spaces, 20 Persian Markdown pages and 5 Persian PDFs. These are fixture counts,
not total database counts; a separately provisioned admin may also exist.

| Username | Role | Groups |
| --- | --- | --- |
| seed-admin | admin | none |
| hr-editor | editor | HR |
| hr-viewer | viewer | HR |
| eng-editor | editor | Engineering |
| eng-viewer-seed | viewer | Engineering |
| project-editor | editor | Project Alpha |
| project-viewer | viewer | Project Alpha |
| cross-viewer | viewer | HR, Engineering |

| Space | Name | Access | Pages |
| --- | --- | --- | ---: |
| GEN | عمومی | all_authenticated | 4 |
| HR | منابع انسانی | restricted to HR | 5 |
| ENG | مهندسی | restricted to Engineering | 6 |
| PROJ | پروژه‌ها | restricted to Project Alpha | 5 |

All fixture accounts start active and share the development-only SEED_PASSWORD,
with separately salted Argon2id hashes. There is no generated default password.
Existing fixture passwords, including manually changed ones, are never reset by
repeated apply or reactivation. Current configured SEED_PASSWORD must still meet
policy on every apply. Use it only for synthetic local identities.

The HR onboarding parent restricts to HR; benefits inherits it; hr-closed enables
an empty allowlist and is admin-only. Engineering deployment restricts to
Engineering, while its database child additionally requires HR. Only cross-viewer
or an admin can read that joint page/PDF; an Engineering editor alone cannot.
Project Alpha is separate. Operational roles still control edits.

The 18 Persian cases in [evaluation.json](../fixtures/evaluation.json) include
known facts, outdated leave policy (24 vs 20 days), unresolved incident-policy
conflict (15 vs 30 minutes), missing support SLA/Alpha budget/final date, access
isolation, Unicode/ZWNJ and benign prompt-like source text. Expected answers and
abstention behavior are data for a future evaluator, not implemented KB behavior.
There is no evaluation runner or model. Human Persian review is required.

PDF-only facts include سپهر-۷۱, day 12 of each month, آبی-۸۸, همکار-۳۶ and نارنج-۵۵.
PDF definitions map onboarding→welcome, benefits→benefits, runbook→docker,
joint→database and alpha→milestones. Symbolic evaluation references map through
`identity(kind, slug)` using the dataset's fixed UUID5 namespace; names alone
are not an ownership proof.

## 1. Reuse healthy servers without reconfiguring development

First complete the base [deployment](deployment.md) through healthy `db`/`minio`.
From its repository root, with the established `.env` unchanged:

```bash
docker compose ps db minio
docker compose config --quiet
```

If these services do not yet exist, start them using the deployment guide. Do
not change POSTGRES_DB, MINIO_BUCKET, BACKEND_PORT or FRONTEND_PORT globally in
`.env` to make a demo: that could reconfigure development services. All demo
overrides below belong only to newly named `demo-*` services.

## 2. Create or inspect the separate database

This SQL creates only the named database if absent, owned by the established
PostgreSQL login, and prints safe identity information. It does not delete or
reset a database:

```bash
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1' <<'SQL'
SELECT format('CREATE DATABASE %I OWNER %I', 'mock_kb_demo', current_user)
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'mock_kb_demo') \gexec
SELECT datname, pg_get_userbyid(datdba) AS owner
FROM pg_database WHERE datname = 'mock_kb_demo';
SQL
```

If it already exists, confirm its ownership and intended use before migration
or seed. Existing data is not permission to overwrite it. Never drop a database
to resolve fixture name conflicts. Shared server storage persists in the base
PostgreSQL volume, independent of whether demo app containers are running.

## 3. Create a local-only additive Compose override

The existing local `compose.demo.yaml` is not tracked and cannot be assumed on
a clean clone. The equivalent recipe below uses **.env.demo.compose.yaml**,
which matches the existing `.env.*` ignore rule. It leaves that local file and
all tracked Compose definitions unchanged. Check for an existing file before
creating this new override; do not overwrite local configuration:

```bash
test ! -e .env.demo.compose.yaml && ${EDITOR:-vi} .env.demo.compose.yaml
# Paste the content below into the new file. If it exists, inspect/reuse it.
```

Create `.env.demo.compose.yaml` with this content (literal `${...}` references
are Compose interpolation, not values to replace with credentials):

```yaml
x-demo-environment: &demo-environment
  POSTGRES_DB: mock_kb_demo
  POSTGRES_USER: ${POSTGRES_USER:?Use established server credentials}
  POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?Use established server credentials}
  POSTGRES_HOST: db
  POSTGRES_PORT: "5432"
  MINIO_ENDPOINT: minio:9000
  MINIO_ACCESS_KEY: ${MINIO_ACCESS_KEY:?Use established server credentials}
  MINIO_SECRET_KEY: ${MINIO_SECRET_KEY:?Use established server credentials}
  MINIO_SECURE: "false"
  MINIO_BUCKET: mock-kb-demo
  PASSWORD_MIN_LENGTH: ${PASSWORD_MIN_LENGTH:-12}
  SESSION_TTL_SECONDS: ${SESSION_TTL_SECONDS:-28800}
  SESSION_COOKIE_SECURE: "false"
  ATTACHMENT_MAX_BYTES: ${ATTACHMENT_MAX_BYTES:-10485760}
  TRUSTED_ORIGINS: '["http://localhost:5174","http://127.0.0.1:5174","http://localhost:8001","http://127.0.0.1:8001"]'

services:
  demo-backend:
    build: ./backend
    environment: *demo-environment
    ports: ["127.0.0.1:8001:8000"]
    networks: [default, private]
    depends_on:
      db:
        condition: service_healthy
      minio:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/v1/health', timeout=12).close()"]
      interval: 15s
      timeout: 13s
      retries: 3
      start_period: 15s

  demo-frontend:
    build: ./frontend
    environment:
      VITE_API_PROXY_TARGET: http://demo-backend:8000
    ports: ["127.0.0.1:5174:5173"]
    networks: [default]
    depends_on:
      demo-backend:
        condition: service_healthy

  demo-migrate:
    build: ./backend
    environment: *demo-environment
    command: ["alembic", "upgrade", "head"]
    restart: "no"
    profiles: [tools]
    networks: [private]
    depends_on:
      db:
        condition: service_healthy

  demo-seed:
    build: ./backend
    environment:
      <<: *demo-environment
      SEED_PASSWORD: ${SEED_PASSWORD:-}
    entrypoint: ["python", "-m", "app.seed"]
    command: ["--help"]
    restart: "no"
    profiles: [tools]
    networks: [private]
    depends_on:
      db:
        condition: service_healthy
      minio:
        condition: service_healthy
```

Use this explicit file pair for **every demo command**. Do not combine this
recipe with another local override defining the same demo services. It keeps
the base Compose project name so `db`/`minio` are shared, but does not redefine
their services or development backend/frontend/migrate/seed. Target demo names
and use `--no-deps` after verifying the existing shared servers are healthy.

```bash
docker compose -f compose.yaml -f .env.demo.compose.yaml config --quiet
docker compose -f compose.yaml -f .env.demo.compose.yaml --profile tools build demo-backend demo-frontend demo-migrate demo-seed
docker compose -f compose.yaml -f .env.demo.compose.yaml --profile tools run --rm --no-deps demo-migrate
docker compose -f compose.yaml -f .env.demo.compose.yaml run --rm --no-deps demo-backend alembic current
```

Expected head is `0005_webhook_outbox`, applied **only to mock_kb_demo** by
demo-migrate. Base `migrate` still points to the development database; do not
use it for this step. Verify selected non-secret settings before seed:

```bash
docker compose -f compose.yaml -f .env.demo.compose.yaml run --rm --no-deps demo-backend python -c 'from app.core.config import get_settings; s=get_settings(); assert s.postgres_db=="mock_kb_demo" and s.minio_bucket=="mock-kb-demo"; print(s.postgres_db, s.minio_bucket, s.trusted_origins)'
```

Do not print full Compose configuration, Docker environment, or Settings objects;
they contain credentials. MINIO_ACCESS_KEY/MINIO_SECRET_KEY are the host-side
variables. MINIO_ROOT_USER/MINIO_ROOT_PASSWORD are MinIO server container settings,
not replacement names for application configuration.

## 4. Obtain a licensed font and apply the fixture

Obtain a Persian-capable TrueType **TTF** from an openly licensed source, for
example a Noto Naskh Arabic release from the [Noto Arabic project](https://github.com/notofonts/arabic).
Review the included OFL license and PDF embedding/redistribution permissions.
Choose a static TTF supported by the generator; do not rename OTF/WOFF to TTF.
The repository includes no font, automatic font download, or generated PDFs.
Record the release, font SHA-256 and dependency/image versions for reproducibility.

Use a dedicated local font copy, not a system font or file shared by running
services: `:Z` relabels that copy for SELinux container access on AlmaLinux.

```bash
read -r -p 'Absolute path to the licensed test-copy TTF: ' KB_DEMO_FONT
test -f "$KB_DEMO_FONT"
sha256sum "$KB_DEMO_FONT"
read -r -s -p 'Shared synthetic account password (policy minimum, default 12): ' SEED_PASSWORD
printf '\n'
export SEED_PASSWORD
docker compose -f compose.yaml -f .env.demo.compose.yaml --profile tools run --rm --no-deps \
  --volume "$KB_DEMO_FONT:/seed-font/Persian.ttf:ro,Z" demo-seed apply --font-license-confirmed
# Idempotency: only the first creation needs a font mount.
docker compose -f compose.yaml -f .env.demo.compose.yaml --profile tools run --rm --no-deps demo-seed apply --font-license-confirmed
unset SEED_PASSWORD
```

Stop if the file check or first apply fails; do not continue blindly. The CLI
defaults to `/seed-font/Persian.ttf` and accepts `--font` for another container
path. License confirmation is operator attestation, not automated legal review.
The first success reports 8/3/4/20/5 creation; the repeat reports already present.
The password must be nonempty, satisfy PASSWORD_MIN_LENGTH and be at most 1024
characters. The host shell export applies to demo-seed without changing `.env`.
Do not run base seed/reset commands while carrying this temporary export.

Seed ensures the **demo** bucket exists privately, uploads random-key PDF objects,
and commits metadata/events/audits/ownership together. It refuses any existing
bucket policy; do not relax policies to make it pass. A repeated apply verifies
stored PDF length/SHA-256 and does not regenerate or replace objects/passwords.
Run seed in a quiet period: ownership checks use advisory/table write locks.

For a read-only bucket existence check without printing credentials:

```bash
docker compose -f compose.yaml -f .env.demo.compose.yaml run --rm -T --no-deps demo-backend python - <<'PY'
from app.core.config import get_settings
from app.services.attachments import storage
try:
    settings = get_settings()
    assert settings.minio_bucket == 'mock-kb-demo'
    with storage() as client:
        assert client.bucket_exists(settings.minio_bucket)
        print('Demo bucket exists')
except Exception:
    raise SystemExit('Demo bucket verification failed; inspect privately') from None
PY
```

Successful seed already checks absence of a bucket policy. Storage connectivity
health alone does not establish privacy or object consistency.

## 5. Start and demonstrate

```bash
docker compose -f compose.yaml -f .env.demo.compose.yaml up -d --no-deps --no-build --wait demo-backend
docker compose -f compose.yaml -f .env.demo.compose.yaml up -d --no-deps --no-build demo-frontend
docker compose -f compose.yaml -f .env.demo.compose.yaml ps demo-backend demo-frontend
curl --fail --silent --show-error http://127.0.0.1:8001/api/v1/health
curl --fail --silent --show-error http://127.0.0.1:5174/api/v1/health
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d mock_kb_demo -c "SELECT current_database(); TABLE alembic_version;"'
```

Open <http://127.0.0.1:5174>, while using localhost for development, or use
separate browser profiles. A cookie on one hostname is shared across ports;
logging into both on localhost can overwrite the other session cookie.
Demo OpenAPI is <http://127.0.0.1:8001/docs>. Both hostname variants are explicitly
trusted by this override, without widening development's trusted origins.

1. Log in as hr-viewer: read leave/benefits and its PDF; Engineering/Alpha and
   hr-closed remain hidden. Log out and use eng-viewer-seed for Engineering-only access.
2. Use project-viewer to read Alpha and its schedule PDF. cross-viewer has HR
   and Engineering, including the joint-review page/PDF, but cannot read Alpha.
3. Use eng-editor: editing accessible Engineering pages works, but the joint
   child remains hidden. Viewer write controls are absent. seed-admin can read
   every live page/PDF and administer permissions, including hr-closed.
4. Read awareness HTML/prompt-like text as inert source data. Download all five
   PDFs through FastAPI, inspect Persian joining/RTL/ZWNJ/mixed English, and
   compare extracted logical Unicode separately against PDFS definitions.
5. On a disposable copy, test revocation, disable, stale-write 409, invalid PDF,
   cascade deletion and replay using the [testing checklist](testing.md#manual-browser-and-recovery-checks).

Content/role/ACL edits during demonstrations intentionally make seed ownership
validation refuse later reset/repetition. Do not assume reset undoes demos.

## Ownership, idempotency and reset

The [runner](../backend/app/seed/runner.py) uses stable UUID5 resources and an
`audit_logs` manifest action `seed.fixture.manifest.v1`, linked state records
`seed.fixture.state.v1`, version/inventory/definition digests, relationship/content
fingerprints and PDF hashes. It does not add a table or modify existing manual
accounts. Snapshot digests exclude password hashes; manifests contain no bodies,
passwords or raw storage keys. They rely on trusted DB administration, not
tamper-proof enforcement against a superuser.

Occupied usernames/group names/space keys or deterministic IDs without trusted
ownership cause refusal. There is no force, merge, adoption or automatic repair.
Edited content/role/ACLs, missing rows, changed PDF bytes, unexpected memberships,
external dependents or ambiguous/branched history also cause refusal. Preserve
manual data; use a different disposable deployment when names conflict.

Only after confirming this is an intact owned fixture that may be retired:

```bash
docker compose -f compose.yaml -f .env.demo.compose.yaml --profile tools run --rm --no-deps \
  demo-seed reset --confirm 'RESET mock-kb-persian-v1'
```

Reset is logical retirement, not a wipe: it disables the eight owned users,
revokes their sessions, soft-deletes twenty pages/five PDFs, makes four spaces
private, increments page versions and appends a state record. It retains all
rows, passwords, groups/memberships, stored PDF objects, audit history and
events/tombstones. A repeated reset is a no-op. A later apply (with a valid
SEED_PASSWORD and license confirmation) verifies and reactivates the exact
retired fixture, preserving IDs/passwords/objects and incrementing page versions;
it does not restore old sessions or repair edited fixture data.

To reactivate an intact retired fixture, no font mount is needed:

```bash
read -r -s -p 'Valid synthetic fixture password setting: ' SEED_PASSWORD
printf '\n'
export SEED_PASSWORD
docker compose -f compose.yaml -f .env.demo.compose.yaml --profile tools run --rm --no-deps \
  demo-seed apply --font-license-confirmed
unset SEED_PASSWORD
```

This validates the configured password policy but preserves the users' existing
password hashes; it is not a password reset.

Partial seed failures roll back database changes and attempt private cleanup
only for objects attempted by that invocation and proven unreferenced. Ambiguous
commits or cleanup failures retain uncertain bytes for [private reconciliation](deployment.md#private-storage-reconciliation).
Never run reset against manually populated resources as a cleanup shortcut.

## Stop only the demo

```bash
docker compose -f compose.yaml -f .env.demo.compose.yaml stop demo-frontend demo-backend
```

Do not use `down`, `down -v`, database drops, bucket purges or broad container
cleanup to stop the demo. Shared development servers/volumes and persistent demo
data remain. This override is a source-reviewed recipe that requires runtime
verification of Compose merging, image builds, migrations, seed, font and browser
behavior; no clean-machine or coexistence runtime result is claimed.
