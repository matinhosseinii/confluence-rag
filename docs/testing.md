# Testing and verification

[README](../README.md) · [Security](security.md) · [Demo](demo.md) · [Limitations](limitations.md)

This guide describes existing tests and operator commands, **not test results**.
No tests, linters, formatters, TypeScript checks, builds, migrations, seed/reset,
containers or application servers were run for Commit 9. The prior documentation
also labels Commit 7/8 verification unexecuted. No independent pass report is
provided here; fresh-machine deployment remains unverified.

## Isolation and opt-in requirements

Use a dedicated disposable PostgreSQL database named **mock_kb_test**, never
the development database or persistent mock_kb_demo. The commands below start
an independent ephemeral PostgreSQL server, with no development network/volumes
or published ports. The test DB owner must be able to create/drop schemas and
install the existing migrations/functions. SQLite is not used.

[conftest.py](../backend/tests/conftest.py) creates `auth_test_<random UUID>`
schemas, sets search_path, migrates to head, then uses an outer test transaction
and per-session savepoints so API commits/rollbacks are isolated. It checks
table/index/FK structure and downgrades/drops only its schema during teardown.
The event test instead owns `event_test_<random UUID>` with independent
connections and real commits. Its contention test needs at least three
connections and visibility of its own PostgreSQL backend locks.

`test_webhooks.py` covers atomic outbox rollback/commit, preservation of 0004's
capture function, the independent outbox trigger, signature bytes,
timestamp/rotation checks, IP-pinned delivery under DNS rebinding, hostname TLS
verification, acknowledgments, duplicates, Retry-After boundaries/non-finite
values, slow TLS handshakes, request backpressure, slow response headers,
timeout-before-claim-release cleanup, timeouts/exhaustion, redirects, safe logging, lease/deadline validation,
off-loop database completion, lease recovery, concurrent claims and administrator
recovery controls. HTTP delivery is mocked; database cases use isolated random schemas.

`TEST_DATABASE_URL` is opt-in and used directly; tests do not enforce the database
name. The operator must supply the disposable target. The recipe constructs it
inside the test container with SQLAlchemy URL encoding, without printing a
password-bearing connection string. Do not pass development `.env` to tests.
Run serially; parallel-worker isolation/performance is not established.

| Configuration absent | Expected skips |
| --- | --- |
| TEST_DATABASE_URL | PostgreSQL API, seed and ordering cases skip. Pure tests still run. |
| TEST_DISPOSABLE_MINIO=yes | Real MinIO roundtrip skips; mock-storage tests still run. |
| TEST_SEED_FONT | Real Persian PDF generation and real seeded MinIO roundtrip skip. |
| Any real-seed requirement missing | The real seeded MinIO case needs DB + MinIO opt-in + font together. |

Use `-rs` to show skip reasons. A green run with integration skips is not a full
integration result. A failed setup can leave its random schema/bucket behind;
the ephemeral server cleanup below removes only the owned disposable run.

## Build isolated test images and run pure tests

Prerequisites are the Docker permissions from [Deployment](deployment.md).
Run from the repository root in Bash; retain this shell's run name for cleanup.
These commands install existing dependencies **inside images**, not on the host.

```bash
KB_TEST_RUN="mock-kb-test-$(date +%s)-$$"
KB_TEST_NETWORK="${KB_TEST_RUN}-network"
docker build --build-arg INSTALL_DEV=true -t "${KB_TEST_RUN}-backend" ./backend
docker build -t "${KB_TEST_RUN}-frontend" ./frontend
docker run --rm --network none "${KB_TEST_RUN}-backend" python -m pytest -v -rs
```

The backend build's INSTALL_DEV flag includes
[requirements-dev.txt](../backend/requirements-dev.txt). pytest's working directory
is `/app` (the backend directory copied by the Dockerfile); `pytest.ini` sets
tests/ and pythonpath. Pure coverage includes mocked health, PDF layout logic,
bounded PDF parser tests, and isolated failure/stream tests. Some pure tests
launch the real bounded PDF validation subprocess; none needs a running API server.

## Start disposable PostgreSQL and run database tests

Choose a disposable-only password, at least 12 characters, for this run. It is
not a real account credential and is not written into documentation, `.env` or
a command-line URL. The shell variables below do not override development's
POSTGRES_PASSWORD globally. Docker daemon access can still inspect container
credentials; use this only for disposable testing.

```bash
read -r -s -p 'Disposable test-only password (at least 12 characters): ' KB_TEST_PASSWORD
printf '\n'
test "${#KB_TEST_PASSWORD}" -ge 12
docker network create --internal --label "mock-kb.security-test=$KB_TEST_RUN" "$KB_TEST_NETWORK"
docker run -d --name "${KB_TEST_RUN}-db" --label "mock-kb.security-test=$KB_TEST_RUN" \
  --network "$KB_TEST_NETWORK" --network-alias test-db \
  --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_DB=mock_kb_test -e POSTGRES_USER=mock_kb_test \
  -e POSTGRES_PASSWORD="$KB_TEST_PASSWORD" \
  --health-cmd 'pg_isready -U mock_kb_test -d mock_kb_test' \
  --health-interval 1s --health-timeout 3s --health-retries 30 postgres:17-alpine

for KB_TEST_ATTEMPT in {1..60}; do
  KB_TEST_HEALTH=$(docker inspect --format '{{.State.Health.Status}}' "${KB_TEST_RUN}-db")
  if [ "$KB_TEST_HEALTH" = healthy ]; then break; fi
  sleep 1
done
test "$KB_TEST_HEALTH" = healthy
```

Stop if password validation or readiness fails. The function below always targets
test-db/mock_kb_test. It constructs TEST_DATABASE_URL only inside the container,
and leaves normal PostgreSQL/MinIO environment variables scoped to the Docker
invocation. Empty optional flags mean real storage/font cases skip initially.

```bash
KB_TEST_MINIO_OPT_IN=
KB_TEST_FONT_PATH=
KB_TEST_MOUNTS=()
kb_pytest() {
  docker run --rm --network "$KB_TEST_NETWORK" \
    -e POSTGRES_PASSWORD="$KB_TEST_PASSWORD" \
    -e TEST_DISPOSABLE_MINIO="$KB_TEST_MINIO_OPT_IN" \
    -e MINIO_ENDPOINT=test-minio:9000 -e MINIO_ACCESS_KEY=mock-kb-test \
    -e MINIO_SECRET_KEY="$KB_TEST_PASSWORD" -e MINIO_SECURE=false \
    -e TEST_SEED_FONT="$KB_TEST_FONT_PATH" "${KB_TEST_MOUNTS[@]}" \
    "${KB_TEST_RUN}-backend" python -c '
import os, sys, pytest
from sqlalchemy import URL
os.environ["TEST_DATABASE_URL"] = URL.create(
    "postgresql+psycopg", username="mock_kb_test",
    password=os.environ["POSTGRES_PASSWORD"], host="test-db",
    database="mock_kb_test").render_as_string(hide_password=False)
raise SystemExit(pytest.main(sys.argv[1:]))
' "$@"
}
kb_pytest -v -rs
# Focused security and ordering regression run:
kb_pytest tests/test_security_auth.py tests/test_security_workflows.py \
  tests/test_security_integration.py tests/test_security_failures.py \
  tests/test_security_seed.py tests/test_event_ordering.py -v -rs
```

For a separately provisioned disposable test environment, set TEST_DATABASE_URL
securely in its container/process environment with database mock_kb_test and
PostgreSQL driver postgresql+psycopg. URL-encode credentials using URL.create as
above rather than hand-concatenating. Never print the complete URL or reuse a
development/demo connection string. No CLI seed/reset preparation is required;
tests create their own fixture resources in their isolated schemas.

## Opt in to real disposable MinIO and Persian PDFs

The default API tests use an in-memory object-store substitute. Real MinIO
tests create random owned buckets and remove only those buckets/objects. They
must still use an entirely disposable MinIO server, not persistent demo storage.
Container environment names ROOT_USER/ROOT_PASSWORD below are for the MinIO
server image; application/test settings remain MINIO_ACCESS_KEY/MINIO_SECRET_KEY.

```bash
docker run -d --name "${KB_TEST_RUN}-minio" --label "mock-kb.security-test=$KB_TEST_RUN" \
  --platform linux/amd64 --network "$KB_TEST_NETWORK" --network-alias test-minio \
  --tmpfs /data:rw,mode=1777 -e MINIO_ROOT_USER=mock-kb-test \
  -e MINIO_ROOT_PASSWORD="$KB_TEST_PASSWORD" \
  --health-cmd 'mc alias set health http://127.0.0.1:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null 2>&1 && mc ready health' \
  --health-interval 1s --health-timeout 3s --health-retries 30 \
  ghcr.io/projekt-manager-org/minio@sha256:a1a8bd4ac40ad7881a245bab97323e18f971e4d4cba2c2007ec1bedd21cbaba2 \
  server /data
for KB_TEST_ATTEMPT in {1..60}; do
  KB_TEST_HEALTH=$(docker inspect --format '{{.State.Health.Status}}' "${KB_TEST_RUN}-minio")
  if [ "$KB_TEST_HEALTH" = healthy ]; then break; fi
  sleep 1
done
test "$KB_TEST_HEALTH" = healthy
KB_TEST_MINIO_OPT_IN=yes
kb_pytest tests/test_attachment_storage.py -v -rs
```

Stop if readiness fails. For actual Persian generation and seeded roundtrip,
obtain a licensed dedicated TTF copy as described in [Demo](demo.md#4-obtain-a-licensed-font-and-apply-the-fixture):

```bash
read -r -p 'Absolute path to the licensed test-copy TTF: ' KB_TEST_FONT
test -f "$KB_TEST_FONT"
KB_TEST_FONT_PATH=/seed-font/Persian.ttf
KB_TEST_MOUNTS=(--volume "$KB_TEST_FONT:/seed-font/Persian.ttf:ro,Z")
kb_pytest tests/test_seed.py tests/test_seed_pdfs.py -v -rs
kb_pytest -v -rs
```

`test_real_persian_pdf_generation` checks structural validity and presence of
Persian text, not correct logical extraction order. `test_seed_with_real_disposable_minio`
checks real creation, idempotency, object hashes, logical retirement/reactivation
and owned-bucket cleanup. It still requires separate visual/extraction review.
For retained PDF artifacts, use a dedicated empty review directory as
`--basetemp` in a reviewed mounted path; pytest manages/removes that path's
contents. Never point basetemp at data you need to preserve.

## Frontend tests, type checking and build

```bash
docker run --rm --network none "${KB_TEST_RUN}-frontend" npm test
docker run --rm --network none "${KB_TEST_RUN}-frontend" ./node_modules/.bin/tsc --noEmit
docker run --rm --network none "${KB_TEST_RUN}-frontend" npm run build
```

Vitest uses [vitest.config.ts](../frontend/vitest.config.ts), jsdom and mocked
fetch. The build script runs `tsc --noEmit && vite build`; the explicit tsc
command isolates type failures. It produces a Vite dist artifact inside the
disposable container; the app's normal Dockerfile still starts the dev server.
No browser/server is launched by these commands. Builds currently resolve
dependencies using npm install without consuming the lockfile; see reproducibility
limits before treating two builds as identical.

## Coverage map

| Files under backend/tests | What the tests are designed to establish |
| --- | --- |
| [test_health.py](../backend/tests/test_health.py) | Healthy/degraded dependency status and sanitized failures using probes. |
| [test_auth.py](../backend/tests/test_auth.py), [test_security_auth.py](../backend/tests/test_security_auth.py) | Credential/session lifecycle, role changes, cookie flags, Origin/CSRF/session separation, audits without credentials. |
| [test_knowledge.py](../backend/tests/test_knowledge.py), [test_security_workflows.py](../backend/tests/test_security_workflows.py) | Space modes, all seeded personas, restricted ancestors/empty allowlists, immediate revocation, IDOR/cross-space writes, pagination, version conflicts, hierarchy/cascade. |
| [test_attachments.py](../backend/tests/test_attachments.py), [test_attachment_storage.py](../backend/tests/test_attachment_storage.py) | PDF structure/limits/headers, inherited access, deletion, private storage, commit uncertainty, cleanup; optional real bucket roundtrip. |
| [test_integration.py](../backend/tests/test_integration.py), [test_security_integration.py](../backend/tests/test_security_integration.py) | Service-only reads, current batch decisions, deleted-resource denial, malformed batches, metadata/body/key boundaries and deterministic replay/enumeration. |
| [test_event_ordering.py](../backend/tests/test_event_ordering.py) | Actual PostgreSQL advisory-lock wait, first writer commit/rollback, safe gaps, multi-event order, independent producer exit/reader replay. |
| [test_security_failures.py](../backend/tests/test_security_failures.py) | DB/auth/permission-query/MinIO failures, recovery, post-flush rollback, failed event insertion, malformed input, lost PUT acknowledgement, failed cleanup and interrupted stream resource release. |
| [test_seed.py](../backend/tests/test_seed.py), [test_security_seed.py](../backend/tests/test_security_seed.py) | Fixture ownership/conflicts, preservation of manual data/passwords/history, partial failure/retry, missing/corrupt ownership and logical reset/reactivation; optional real storage/font. |
| [test_seed_pdfs.py](../backend/tests/test_seed_pdfs.py) | Joining, ZWNJ, mixed numbers/English, logical wrapping before bidi and renderer calls without actual PDF appearance guarantees. |

[App.test.tsx](../frontend/src/App.test.tsx) and [api.test.ts](../frontend/src/api.test.ts)
cover UI role controls, inert HTML/source data, CSRF transport, session expiry,
late responses including decoded JSON/PDF bodies, denied downloads, drafts/409,
PDF actions and deep navigation. They do not establish real cookie enforcement,
native file-picker behavior, browser layout or network security.

Commit 8's targeted streaming regression checks oversized initial chunks are
rejected before headers, using existing sanitized 503/cleanup behavior. Its
MinIO test also establishes random-bucket ownership before arming cleanup.
These are implemented corrections with unexecuted regression evidence here.

## Manual browser and recovery checks

Use a separately provisioned disposable app copy; do not mutate a persistent
demo as an automated-test substitute.

1. Check Persian RTL, narrow layouts, keyboard labels/focus, ZWNJ and mixed
   English. Verify reload/session restoration and logout/replay denial.
2. Compare HR/Engineering/Alpha/cross-viewer access, direct known UUIDs, identical
   hidden/missing 404 bodies, viewer/editor/admin controls and backend denials.
3. Keep an editor session open while another admin revokes membership, downgrades
   role and disables the account; perform a fresh read/edit/PDF request after
   each change. Confirm denied content clears. Already received bytes cannot be recalled.
4. Check Secure over HTTPS, HttpOnly/SameSite/Path, missing/invalid Origin and
   CSRF, and absence of browser service credentials. HTTPS termination is not
   supplied by this repository.
5. Edit one page in two contexts: the stale save must return 409, retain the
   draft and require explicit reload. Confirm cascade-delete wording and
   tombstones for every descendant/PDF through the service feed.
6. Compare PDF SHA-256 before/after proxy download; try empty/invalid/encrypted/
   oversized uploads and cancelled deletion. Interrupt downloads and simulate
   temporary dependency outages only on disposable services; verify sanitized
   errors and recovery. Inspect uncertain commits/orphans privately.
7. Save a consumer checkpoint, restart only disposable app containers, and
   replay. The automated separate-process test does not restart database or
   MinIO containers, simulate crashes, or prove backup recovery.
8. Inspect HTML/prompt-like text remains ordinary documentation. Separately
   review all five PDF appearances and exact logical extraction against PDFS;
   a visible Persian text-presence assertion is insufficient for future ingestion.

## Cleanup only the owned ephemeral run

These commands destroy the temporary containers' tmpfs state after checking
ownership labels. They do not touch Compose services, demo resources or named
development volumes. Do not replace them with broad prune/down commands.

```bash
test -n "${KB_TEST_RUN:?Use the run name from this setup shell}"
for KB_TEST_SERVICE in "${KB_TEST_RUN}-db" "${KB_TEST_RUN}-minio"; do
  if [ "$(docker inspect --format '{{index .Config.Labels "mock-kb.security-test"}}' "$KB_TEST_SERVICE" 2>/dev/null)" = "$KB_TEST_RUN" ]; then
    docker rm -f "$KB_TEST_SERVICE"
  fi
done
if [ "$(docker network inspect --format '{{index .Labels "mock-kb.security-test"}}' "$KB_TEST_NETWORK")" = "$KB_TEST_RUN" ]; then
  docker network rm "$KB_TEST_NETWORK"
fi
unset KB_TEST_PASSWORD
unset -f kb_pytest
```

All Docker/build/test/font/browser examples above require runtime verification.
Failure injections exercise selected exception boundaries; they are not exhaustive
network partition, crash, load, penetration, malware or production-security tests.
