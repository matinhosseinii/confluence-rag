# Mock KB — Commit-Based Implementation Plan

**Goal:** Produce a local, functional, Persian RTL documentation source for later secure RAG integration. **No RAG implementation in this phase.** Use `MOCK_KB_SPEC.md` as the authoritative design baseline. AI-generated code must be reviewed and tested, especially for authorization.

## Implementation approach

Implement the Mock Knowledge Base through meaningful, independently testable Git commits. No day-based schedule, time estimate, or fixed development duration is assumed. The project remains a local Persian RTL documentation source for later RAG integration; do not implement RAG in this phase.

**Priority:** Keep authentication, hierarchical authorization, current access checks, private PDF access, durable change tracking, and integration APIs correct. Keep the frontend deliberately minimal. Use seed scripts and OpenAPI documentation where they reduce unnecessary administrative UI work.

**Verification:** Write relevant automated tests as each feature is built, not only in the final test milestone. Keep the repository runnable after each commit, and explicitly document incomplete requirements rather than silently dropping them.

## Meaningful Git commit milestones (target: 9)

Use these as **logical, tested commit boundaries**, not nine giant coding-agent prompts. Keep the repository runnable after each commit. Split a commit if it becomes unwieldy; combine related work if sensible. Do not commit generated secrets or broken intermediate states.

| # | Suggested commit | Scope and verification |
|---|---|---|
| 1 | `chore: initialize project infrastructure` | FastAPI, React/Vite, Compose, PostgreSQL, MinIO, environment example, health checks, explicit Alembic step; services start and restart. |
| 2 | `feat: implement authentication and user management` | Users, groups, roles, service accounts, session login/logout and revocation, CSRF; auth and role tests pass. |
| 3 | `feat: implement knowledge base and access control` | Spaces, nested Markdown pages, inherited group restrictions, CRUD, optimistic locking; access and conflict tests pass. |
| 4 | `feat: add PDF attachment management` | Private MinIO upload, validation, authorized proxy download, immutable PDFs and deletion; access tests pass. |
| 5 | `feat: implement change tracking and RAG integration APIs` | Atomic events, committed-order cursor, document enumeration, service-token endpoints, batch permission checks; replay and security tests pass. |
| 6 | `feat: build minimal Persian RTL interface` | Login, page tree, reading/editing, PDF actions, essential admin forms only; manual smoke test passes. |
| 7 | `feat: add synthetic Persian test dataset` | Idempotent seeds, explicit reset, 8 users, 3 groups, 4 spaces, target 20 pages and 5 PDFs, adversarial evaluation fixtures; repeat seed without duplicates. |
| 8 | `test: validate security and integration workflows` | Cross-role access, inherited restrictions, revocation, deletion, restart recovery, and integration regression tests; fix defects before committing. |
| 9 | `docs: finalize setup and integration documentation` | README, setup, migration/seed commands, service-token usage, API integration, limitations; clean-start instructions verified. |

**Ordering:** The sequence follows dependencies, but it is flexible. A minimal interface may be introduced earlier when needed. Tests belong with each feature; commit 8 is a final regression pass, not the first testing milestone.

## Coding-agent workflow

- Read `MOCK_KB_SPEC.md` first. Implement one meaningful commit milestone at a time, in smaller coding steps where needed.
- Before each commit: review changed files, run relevant tests and migrations, confirm no secrets or unrelated changes, and verify the app remains runnable.
- Commit only after the feature and its critical tests work. Use the suggested Conventional Commit messages, adapting scope if needed.
- Never move access control to React or trust client-supplied roles/user IDs.
- Preserve the agreed 12-table schema and API groups unless a concrete incompatibility is found; flag changes for approval.
- Do not claim security guarantees based only on happy-path UI demos.

## Suggested first prompt for a new implementation chat

> We are implementing the Mock Knowledge Base only, not the RAG system. Read `MOCK_KB_SPEC.md` and `IMPLEMENTATION_PLAN.md` as the source of truth. We will use AI-assisted coding without a day-based schedule. Follow the meaningful Git commit milestones in the plan, but implement and test each in manageable steps. Start with commit 1: scaffold Docker Compose, FastAPI, PostgreSQL, MinIO, React/Vite, health checks, environment template, and a separate Alembic migration step. Keep the frontend minimal and Persian RTL. Before proposing each commit, show changed files, test results, and any deviations from the specification. Do not skip security tests or silently change approved requirements.
