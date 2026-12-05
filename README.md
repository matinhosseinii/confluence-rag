# Mock Knowledge Base

A local, synthetic Persian knowledge base with authenticated Markdown pages,
hierarchical group permissions and private PDF attachments. It supplies source
content and authoritative access APIs for a future RAG service. **RAG is not
implemented:** there are no embeddings, vector index, retrieval or LLM answers.

The stack is FastAPI/Python, SQLAlchemy/Alembic, PostgreSQL 17, private MinIO,
and React/TypeScript/Vite with a Persian RTL interface, deployed through Docker
Compose. It includes server-managed sessions and CSRF, admin/editor/viewer
roles, current permission checks, optimistic editing, cascade soft deletion,
durable change events/audits, a transactional webhook outbox, service integration APIs, and synthetic fixtures
(8 users, 3 groups, 4 spaces, 20 pages, 5 PDFs, 18 evaluation cases).

## Quick start

Use a trusted local Linux host (primary target: AlmaLinux 9 x86_64), Git,
Docker Engine and the Compose plugin, with Docker permissions and free loopback
ports 8000/5173. Host Python/Node are unnecessary. For host installation,
configuration, existing volumes or troubleshooting, follow the complete
[deployment guide](docs/deployment.md) first.

These commands are for a **fresh** checkout/database. They have been inspected
against source but were not executed for this documentation change:

```bash
git clone https://github.com/matinhosseinii/confluence-rag.git
cd confluence-rag
if [ ! -e .env ]; then cp .env.example .env; fi
chmod 600 .env
${EDITOR:-vi} .env
# Replace example DB/MinIO passwords and confirm trusted browser origins first.
docker compose config --quiet
docker compose --profile tools build backend frontend migrate
docker compose up -d --wait db minio
docker compose --profile tools run --rm --no-deps migrate
docker compose run --rm --no-deps backend alembic current
docker compose run --rm --no-deps backend python -m app.cli create-admin local-admin
docker compose up -d --no-build --wait backend frontend
```

Expected migration head: `0005_webhook_outbox`. Administrator provisioning prompts
for a password and refuses if any admin already exists. Open
<http://localhost:5173> and <http://localhost:8000/docs>. Start with an empty
workspace or follow the [separate seeded demo](docs/demo.md) on ports 8001/5174.
Never delete persistent volumes or reset manual data to make setup/seed pass.
Changing `.env` credentials does not update initialized PostgreSQL roles.

## Basic verification

```bash
docker compose ps
curl --fail --silent --show-error http://localhost:8000/api/v1/health
curl --fail --silent --show-error http://localhost:5173/api/v1/health
docker compose logs --tail 100 backend frontend
```

Health should report PostgreSQL/MinIO healthy; it does not verify migrations,
bucket contents or security. Follow [Testing](docs/testing.md) for pytest,
Vitest, TypeScript/build checks, disposable **mock_kb_test**, real-storage/PDF
opt-ins, skip reasons and manual scenarios. Do not run tests against development
or persistent demo resources.

## Documentation

| Guide | Contents |
| --- | --- |
| [Architecture](docs/architecture.md) | Components, trust/network boundaries, human/service/PDF flow diagrams. |
| [Database](docs/database.md) | Twelve tables, relationships, constraints, migrations and commit-safe event ordering. |
| [Security](docs/security.md) | Authentication, roles, groups, Origin/CSRF, private storage and fail-closed checks. |
| [Integration](docs/integration.md) | Service API schemas/examples, enumeration, replay, checkpoints and future RAG responsibilities. |
| [Deployment](docs/deployment.md) | Sequential AlmaLinux installation/setup, migrations, provisioning, persistence and recovery. |
| [Testing](docs/testing.md) | Isolated test environments, regression coverage, failure injection and verification commands. |
| [Demo](docs/demo.md) | Reproducible local-only override, bundled Persian PDFs, fixtures, idempotency, ownership and logical reset. |
| [Limitations](docs/limitations.md) | Implemented versus verified behavior, reproducibility limits and deferred hardening. |

[MOCK_KB_SPEC.md](MOCK_KB_SPEC.md) and
[IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) remain historical planning
references. Current behavior is documented from implementation; deviations and
verification limits are explicit. Persian evaluation data is in
[fixtures/evaluation.json](fixtures/evaluation.json), with [fixture notes](fixtures/README.md).

Commit 9 changes Markdown documentation only. No installations, tests, builds,
migrations, containers, seed/reset commands or servers were executed, and no
Git commit was created. Fresh-machine deployment and the full runtime verification
remain for review; the project is not claimed production-ready or fully secure.
