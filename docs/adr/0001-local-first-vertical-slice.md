# ADR 0001: Local-first evidence and browser vertical slice

- Status: Accepted
- Date: 2026-07-14
- Owner: NextRole Pilot engineering

## Context

The SOW requires candidate truth, typed contracts, deterministic policy, browser read-back, and evaluation before later autonomy. A developer must run the entire onboarding-to-review flow without AWS credentials or paid models.

## Decision

Use FastAPI and SQLAlchemy with SQLite as the local profile, strict Pydantic contracts, deterministic evidence retrieval/policy, a dependency-free dashboard, and a bundled Manifest V3 extension. Preserve interfaces that can move to PostgreSQL, Cognito, S3/SQS, and an approved model gateway. Exclude final-submit actions from the local executor.

## Alternatives

- Start with remote headless automation: rejected because it violates the visible in-browser trust boundary.
- Use an LLM to generate DOM code: rejected because arbitrary execution is unsafe and untestable.
- Require AWS for development: rejected because it prevents the local acceptance path.

## Consequences

The local slice is fast, inspectable, and free of paid dependencies. SQLite/fake auth are not production profiles; AWS integrations and live adapter certification remain separate release gates.
