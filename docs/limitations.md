# Status, limitations and future work

[README](../README.md) · [Architecture](architecture.md) · [Testing](testing.md)

## Implemented versus verified

The baseline milestones and the webhook producer/outbox implementation are
present in the inspected repository. Source inspection confirms the components/routes/settings
described in these guides. It does not establish that a clean-machine build,
migration, seeded demo or full test run succeeds. No runtime commands or tests
were executed for this documentation milestone. Prior README sections also
label Commit 7/8 tests unexecuted. No independent test/deployment result is
included; do not infer verification from a milestone being implemented.

Implemented features include human sessions/CSRF, operational roles, current
hierarchical group authorization, page editing/conflicts/soft deletion, private
PDF proxy/storage, metadata-only change events/audits, durable webhook notifications, service access checks,
Persian RTL UI, and the 8/3/4/20/5 synthetic fixture with 18 evaluation cases.
The [testing guide](testing.md) distinguishes pure/mocked tests from PostgreSQL,
real-storage, bundled-PDF and manual verification.

## Scope and deliberate simplifications

- There is no RAG pipeline, embedding/vector database, document extraction
  worker, retrieval/reranking, LLM answer generation, hallucination prevention,
  abstention logic, or LLM prompt-injection defense. Evaluation cases and
  instruction-like documents are stored data, not executed policies.
- The UI displays escaped Markdown **source**, not a rendered Markdown viewer.
  It is minimal and uses Vite's development server in the deployed container.
  There is no search, rich editor, revision history, comments, page movement,
  collaboration or general restore endpoint.
- ACL read routes are admin-only in the actual implementation. Admin bypasses
  content restrictions but cannot read deleted pages/PDFs. A permitted parent
  delete cascades even to more restricted descendants; there is no per-child
  confirmation/exception mechanism.
- The browser does not receive push permission updates. A later denied request
  clears relevant content; displayed/downloaded bytes and previously authorized
  streams cannot be recalled. Refresh session for current UI role controls.
- Offset UI lists fetch every batch for small fixtures; navigation is not
  virtualized. There is no large-scale performance claim.

## Reproducibility and deployment limits

Backend requirements use ranges without a resolved lockfile. The frontend has
a package-lock file whose root manifest entries currently match package.json,
but its Dockerfile uses `npm install --package-lock=false` and does not consume
it. Python/Node/PostgreSQL image tags are mutable; MinIO alone is digest-pinned.
Thus rebuilding a source revision does not guarantee identical dependencies,
images or PDF bytes. Record resolved versions/image IDs/font hash after runtime
verification. Changing lockfiles/Dockerfiles is outside Commit 9.

The pinned MinIO image is a third-party mirror, not evidence of official
publisher provenance. linux/amd64 is selected; other architectures are not
verified. Package installation, registry access, Compose merging/health waits,
SELinux mounts and the fresh AlmaLinux 9 workflow need runtime verification.
The documentation's local-only demo override is a recipe, not a shipped/validated
Compose service definition. Base project shutdown also stops servers shared by
the demo. Same-hostname cookies are shared across ports.

Demo resources may be persistent/manual. Sharing DB/MinIO servers and credentials
provides logical separation, not strong tenant isolation. Tests use separate
disposable servers and database mock_kb_test; schema randomization alone is not
permission to run against development/demo data.

## PDF and storage limits

Structural PDF validation does not scan malware, remove embedded JavaScript,
inspect every content stream, or prove all PDF semantics. Browser/OS PDF viewers
remain a separate trust boundary. Parsing uses Linux resource limits rather than
a general sandbox; a production deployment would require additional review.

Seed uses bundled Persian PDFs with embedded Vazirmatn subsets and PDF ActualText
for exact logical Unicode. No font or renderer is required at runtime. All seven
focused PDF tests pass with PyMuPDF 1.28.2, including exact equality with PDFS
(spaces, Persian letters, ZWNJ, diacritics and digits). Readers that ignore
ActualText may still extract incorrect contextual glyph codes. Text-selection
geometry follows paragraph anchors rather than individual visible glyphs.

PostgreSQL and MinIO have no distributed transaction. A successful remote PUT
or DB commit can lose its acknowledgement; the application conservatively
retains uncertain bytes and returns an error. Crashes/failed cleanup can leave
orphan objects. There is no durable cleanup queue, automatic reconciliation,
garbage collector, physical-delete/purge command or built-in object restore.
Soft-deleted metadata/bytes persist; [private reconciliation](deployment.md#private-storage-reconciliation)
must include deleted rows and exclude concurrent uploads.

## Concurrency and operational maintenance

The event advisory lock serializes event-producing transactions until commit.
Space locks serialize writes within a space; seed uses table write locks.
Deadlocks/statement timeouts may abort an operation atomically. There is no
stress-test or throughput guarantee. Event safety assumes intact triggers,
sequence/history and no pruning before consumers have processed events.

Sessions expire/revoke but are not automatically purged. Audit/event/object and
successful webhook-delivery retention, cleanup, backups and emergency account recovery require trusted
operator procedures. There is no backup automation; persistent volumes are not
backups. Audit history/seed manifests are not tamper-proof against a DB superuser,
and integration reads do not create per-document audit records.

## Deferred production hardening

Local passwords, shared development-only seed passwords, privileged service
read tokens and local MinIO server credentials are appropriate only to this
synthetic scope. There is no SSO/MFA, login rate limiter, password recovery,
automatic token expiry/rotation, last-admin protection, certificate/TLS proxy
deployment, secret-management system, or monitoring/reconciliation service.
Bootstrap refuses any existing admin, even disabled; preserve working access.
OpenAPI and health endpoints are accessible without login.

Webhook HMAC authenticates notifications but does not encrypt them; TLS remains
mandatory outside explicit local development. There is no mTLS, certificate
pinning, dedicated egress proxy or automatic signing-secret rotation. DNS and
the configured receiver remain deployment trust inputs. The worker validates
all answers, pins each attempt to a validated literal address, preserves hostname
certificate verification, and disables redirects/environment proxies, but this
local MVP is not a general hardened outbound-fetch service.
Timed-out DNS work may finish in a daemon resolver thread after the delivery has
already failed; its result is discarded and it cannot initiate a connection.
These resolver threads are capped; if every slot is stuck, later attempts fail
retryably instead of creating unbounded threads.
Only the first validated address is attempted per delivery attempt. There is no
connection reuse, HTTP/2, mTLS or certificate pinning.

Automated tests cover chosen examples and injected faults; mocked UI tests do
not establish real browser/network behavior. Independent-process event replay
does not prove database/MinIO crash durability, restart orchestration or disaster
recovery. No external penetration test, comprehensive security certification,
exhaustive parser validation or production-readiness claim is made.

## Future RAG responsibilities

The future consumer must authenticate only as a trusted service, enumerate and
replay safely, persist its index/checkpoints/retries, handle idempotent changes
and tombstones, verify extraction quality, and batch-check current human access
before source content reaches a model or user. Failed or incomplete permission
checks must deny disclosure. Index freshness is not a security authority.
Hallucination/abstention handling, citations, conflicts/outdated facts, model
prompt-injection defenses and answer evaluation remain future work. See the
[integration contract](integration.md).

## Documentation inspection findings

The earlier README mixed historical milestones with current behavior (for
example revision 0001_auth as head, absent integration routes, and a stale-lockfile
warning). These statements were replaced using current source. The current
Dockerfile's disregard of the existing frontend lockfile is a confirmed
reproducibility limitation, documented without changing implementation. The
weak example PostgreSQL password must be replaced during setup; `.env.example`
is unchanged. No additional application defect is asserted from unexecuted tests.
