# ADR-0003: Explicit agent boundaries and redacted workflow traces

- Status: Accepted for the local pilot
- Date: 2026-09-29
- Scope: Candidate intake and application resolution

## Context

The first vertical slice had the right deterministic behavior, but the page
resolution route owned model fallback, page normalization, and persistence
coordination. That made future agents difficult to add and made it harder to
trace why a field was filled or paused. The SOW requires specialized agents,
bounded retries, user-scoped state, and redacted observability.

## Decision

Use small typed Python agents behind one application workflow:

1. `CandidateProfileIntakeAgent` extracts proposed facts.
2. `CandidateProfilePersistenceAgent` writes the versioned JSON snapshot and
   proposed evidence-backed fact projection.
3. `ApplicationPageAnalysisAgent` normalizes the extension manifest and records
   language/control metadata.
4. `AnswerMappingAgent` runs deterministic evidence/policy resolution first and
   uses the configured model only as a bounded, evidence-citing fallback.
5. `FillPlanAgent` validates origin and fingerprint binding.
6. `ValidationRecoveryAgent` classifies execution failures and permits at most
   one bounded retry before requiring a fresh scan or manual completion.

`TraceRecorder` writes redacted node spans under a user-owned trace ID. Raw
resume text, page HTML, screenshots, prompts, and answer values are never
written to general workflow telemetry. The current local runtime is an async
workflow seam with typed contracts; a durable LangGraph/checkpoint runtime can
replace the coordinator without changing agent contracts or browser safety.

## Alternatives considered

- Keep all behavior in FastAPI routes: rejected because it couples HTTP,
  persistence, model calls, and graph state.
- Let a model operate the browser or database directly: rejected because it
  violates the deterministic execution and evidence policies.
- Add LangGraph immediately as a hard dependency: deferred until durable
  checkpoints and the production PostgreSQL profile are introduced; the local
  contract is intentionally runtime-neutral.

## Consequences

- New agents can be registered without giving them ambient database/browser
  access.
- Trace lookup and export/deletion are available per user.
- Local SQLite remains easy to run, while production can migrate the same
  contracts to PostgreSQL/Alembic and a durable graph worker.
- Agent versions and language metadata are now part of the resolution response,
  so future evaluation and adapter certification can compare behavior.
