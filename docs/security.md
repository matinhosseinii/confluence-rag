# Security boundaries

[Architecture](architecture.md) · [Integration](integration.md) · [Testing](testing.md) · [Limitations](limitations.md)

This is a local synthetic MVP, not a production security certification.
Mechanisms below are confirmed from source inspection; written regressions
must be executed before claiming verified behavior for a deployment.

## Three separate decisions

| Decision | Human request | Service request |
| --- | --- | --- |
| Authentication: who is calling? | Opaque cookie resolves to an active user and live PostgreSQL session. | Bearer hash resolves to an active service account. |
| Operational authorization: which action? | Admin manages identities/spaces/ACLs; admin/editor mutates accessible content; viewer reads. | Only the defined read-only integration API, including the batch-query POST. |
| Content authorization: which document? | Current space policy AND every restricted ancestor/current page. | Enumeration/content is privileged; batch checks evaluate a specified human's current access. |

Admin role is not a group. Membership in HR or Engineering does not grant an
administrative operation. An editor role does not grant access to every page.

## Passwords and sessions

[security.py](../backend/app/core/security.py) uses Argon2id: 65536 KiB memory,
three iterations, four lanes, 32-byte hash, random 16-byte salt. Successful
login rehashes when parameters need upgrading. Missing users still perform
dummy-hash verification; invalid and disabled accounts receive the same 401.
New/changed passwords default to at least 12 characters; the configured minimum
range is 8–128, and input is capped at 1024 characters.

Session tokens use 32 random bytes encoded URL-safe. Only SHA-256 token hashes
are persisted. The `mock_kb_session` cookie is HttpOnly, SameSite=Strict,
Path=/api/v1 and host-only. Secure defaults false for local HTTP; HTTPS requires
`SESSION_COOKIE_SECURE=true` and exact HTTPS trusted origins. Expiry is absolute,
default 28800 seconds (8 hours), with no sliding renewal or cleanup job.

Every human request rechecks the session, account active status and current
role. Content queries use current memberships, not cookie role/group claims.
Logout revokes its session. Password changes and disabling a user revoke that
user's live sessions. Re-enabling does not restore old sessions. Login rotates
the presented session if it exists. There is no recovery/password-reset flow,
rate limiter, MFA, SSO, or last-admin protection; retain a usable administrator.

Cookies do not distinguish ports. Development and demo on the same hostname
share the cookie name/path; use separate browser profiles or different loopback
hostnames as described in [Demo](demo.md). In-flight requests/streams already
authorized are not cancelled by a later permission change.

## Origin and CSRF

Login requires an exact Origin from `TRUSTED_ORIGINS` and rejects
`Sec-Fetch-Site: cross-site`. Login has no prior CSRF requirement. Login and
`GET /api/v1/auth/me` return `csrf_token`, an HMAC-SHA256 of a domain-separated
constant keyed by the session secret. It cannot authenticate as a session.

Subsequent unsafe human requests require both a trusted Origin and
`X-CSRF-Token`, compared in constant time to the session-derived value. GET,
HEAD and OPTIONS are treated as safe. An HTTP client must explicitly send
Origin too. A token from another session fails. Login/me/logout responses are
no-store. No credentialed cross-origin browser interface is configured.

The frontend keeps CSRF in memory and restores it through `/auth/me`. It uses
relative URLs, same-origin credentials and fetch no-store. It does not read
HttpOnly session tokens, persist service/session tokens, or log credentials.

## AI browser-to-backend boundary

The authenticated chat sidebar can call only three fixed `/api/v1/ai` routes:
create a conversation, submit a turn, and read owner history. Unsafe calls use
the same Origin and session-derived CSRF checks as other browser writes. Strict
input models reject identity, role, model, and destination overrides.

After live session validation, the backend releases its database transaction and
mints a fresh 30-second HS256 assertion containing the user's UUID, configured
issuer/audience, integer times, and a random `jti`. Browser cookies, CSRF values,
and browser bearer headers are never forwarded. The signing secret is dedicated
to RAG identity assertions. The fixed upstream client disables redirects and
environment proxies and applies request, response, and timeout bounds. Turn
submission is never retried automatically.

Upstream bodies and exception details are not returned or logged. An upstream
401/403 becomes a sanitized dependency 503 rather than a browser-facing 401, so
it cannot clear a valid Mock KB session. Successful and error responses are
no-store. Citation actions use only backend-validated document type/UUID fields;
answer text and citation labels are ordinary escaped React text.

## Content authorization

| Space mode | Non-admin read policy |
| --- | --- |
| `private` (new-space default) | Denied. |
| `all_authenticated` | Any active authenticated user may enter. Page restrictions still apply. |
| `restricted` | Must belong to any group in space_permissions; an empty allowlist denies. |

For each enabled page restriction, any group in that level's allowlist suffices.
The space and **all** restricted ancestors and current page must pass. Disabled
restriction means inheritance; enabled restriction with zero groups means
deny-all for non-admins. The [recursive access query](../backend/app/services/access.py)
enters live children only through visible live parents. Admin bypasses space and
page restrictions, but not deletion. Attachment access equals its page access.

Example: an Engineering space and its deployment page allow Engineering. The
database child additionally allows HR. An Engineering editor can edit deployment
but cannot read the database child/PDF. `cross-viewer`, in HR and Engineering,
can read that child but cannot edit it because the role is viewer. HR membership
alone cannot enter the Engineering space. An empty restriction on `hr-closed`
denies even HR editors; only admin passes. Project Alpha remains separate.

Direct human space/page/attachment lookups hide inaccessible and missing
resources behind the same 404 error body. Lists filter before pagination.
Admin-only actions return 403 for non-admins; viewer writes to visible content
return 403. Authentication errors are 401; malformed input is generally 422;
stale versions/uniqueness conflicts are 409. There is no guarantee of identical
timing or resource-existence hiding on privileged administration endpoints.

## PDF storage boundary

Authorization and writer-role checks happen before parsing an upload; page
access is rechecked after validation. The containing space is locked during
the write. Exactly one multipart `file` of type `application/pdf` is accepted,
with no additional form fields. Default cap is 10 MiB; configurable range is
1024–104857600 bytes. Request bytes are also bounded by the cap plus 64 KiB
multipart overhead. Temporary upload copies use disk; budget up to two copies
per concurrent upload in addition to server buffering.

A Linux-only subprocess applies 256 MiB address-space, 5 CPU-second and
10 wall-second limits, disables core dumps, and uses strict pypdf parsing.
Checks include header/EOF, catalog, 1–10000 pages and positive page dimensions.
Empty, malformed or encrypted PDFs are rejected. Filename/MIME alone is not
validation. Path segments/control characters are removed, filenames are bounded,
and download names use percent encoding to prevent header injection.

These are structural checks, not malware scanning or complete PDF semantics.
Embedded scripts/content can remain. Downloads use `attachment`,
`X-Content-Type-Options: nosniff`, `application/pdf` and `private, no-store`.
Use a trusted PDF viewer; accepting a file does not certify its safety.

MinIO is on the private network. Uploads lazily create the configured bucket
without an anonymous policy and refuse an existing bucket with **any** policy.
No public/presigned download URLs are returned. Object keys are random 256-bit
values, independent of names/IDs, and omitted from API metadata and events.
The local deployment uses shared MinIO server credentials; it is not per-user
object-store authorization. TLS verification applies when MINIO_SECURE is true.

Downloads check current PostgreSQL access before opening MinIO, validate object
length and the initial chunk, then stream bounded chunks through FastAPI.
Response/connection/pool cleanup covers normal completion and failure paths.
Setup errors return sanitized 503. After headers, stream failures terminate
the response rather than append error JSON. Later revocation affects subsequent
requests; it does not recall already downloaded or displayed bytes.

Uploads commit metadata only after PUT. Failure cleanup reconciles database
references before deleting an uncertain upload. An unknown commit outcome or
failed cleanup returns an error and may retain bytes for operator review.
Soft deletion retains objects indefinitely. See [reconciliation](deployment.md#private-storage-reconciliation).

## Service credentials and fail-closed checks

Service secrets are generated explicitly by the CLI, printed once after commit,
and stored only as SHA-256 hashes. Revocation sets `is_active=false`. They have
no expiry/automatic rotation policy; provision a new unique account and revoke
the old one. Do not put them in browser storage, URLs, screenshots or logs.
Human cookies alone cannot authenticate integration calls, and service tokens
cannot replace a human session on administration/content mutation routes.

Integration enumeration/content intentionally reads private and restricted live
documents for ingestion. It does not prove a particular human may see them.
`POST /integration/permissions/check-batch` accepts the trusted backend's user ID
and evaluates current PostgreSQL role, active status, membership and ancestry.
Disabled/nonexistent users and missing/deleted/inaccessible documents are denied.
A database failure returns a non-success response; future consumers must treat
timeouts, errors, missing decisions and invalid responses as denial, never allow.
No stale index permission cache may be the sole disclosure authority.

## Webhook boundary

Webhook destinations and secrets exist only in backend/worker environment
configuration. There is no browser configuration API. Production destinations
require HTTPS, an exact allowed hostname, no URL credentials/fragments, public
DNS answers checked before every attempt, a socket pinned to the validated IP,
hostname-preserving TLS verification, and no redirects or environment proxies. Private/HTTP targets
require the explicit local-development flag for Compose compatibility. Treat DNS,
the receiver and its network path as deployment trust inputs; the worker does not
provide general-purpose URL fetching.

The overall deadline spans resolution through response headers. Network phases
use cancellable nonblocking I/O, and deadline cleanup aborts the transport before
delivery state changes. Payload and response-header limits bound memory; response
bodies are neither buffered nor logged.

HMAC-SHA256 authenticates the exact bytes plus a Unix timestamp under a separate
rotatable secret. It does not encrypt the transport or replace TLS. Notifications
contain no content or access details. Receivers must enforce a freshness window,
constant-time comparison, duplicate suppression and authoritative feed replay.
Worker persistence/logging uses only safe error categories, never HTTP response
bodies, signing keys, service tokens or event content.

Validation errors omit submitted inputs. Database errors return sanitized 503s;
storage paths avoid exception details and keys in responses/warnings. Mutation
events/audits allowlist metadata fields. There is no per-read audit trail,
tamper-proof audit storage, rate limiting or comprehensive operational monitoring.
The Commit 8 [test matrix](testing.md#coverage-map) describes regressions, not a
claim of complete security. [Limitations](limitations.md) records deferred hardening.
