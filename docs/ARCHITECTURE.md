# NextRole Target Architecture

## Product boundary

NextRole is a candidate-controlled application copilot. It may parse candidate-provided documents, analyze a user-selected application page, propose evidence-backed field mappings, execute a typed fill plan, and verify the result. It must stop for missing or conflicting facts, sensitive decisions, unsupported controls, CAPTCHA, site restrictions, and final submission. No model receives arbitrary browser, database, shell, or network access.

A universal 100% fill guarantee is not technically supportable across changing employer sites. The product instead reports its tested support matrix and safely routes unsupported fields to the candidate.

## Runtime boundaries

- **Web/API:** Python 3.12+, FastAPI, Pydantic contracts, SQLAlchemy repositories, migrations, and user-scoped authorization.
- **Agent workflows:** Python modules coordinated by a durable graph runtime. Nodes use narrow, typed tools; they do not have ambient database or browser access.
- **Browser extension:** Manifest V3 JavaScript/TypeScript is required by Chrome. Its scanner and executor are deterministic, packaged code; no Python or remote executable code runs in the page.
- **Persistence:** PostgreSQL is the production baseline. SQLite remains a local-development profile. Store source documents separately from versioned candidate profile data, evidence, approvals, and audit events.
- **Models:** Provider-neutral gateway for schema-constrained extraction/classification/drafting. Provider calls are optional and never replace deterministic policy.

## Candidate profile and intake

The candidate profile is a versioned JSON document with a stable schema version, locale, language, and extensible sections for identity, contact, work history, education, projects, skills, preferences, eligibility, and user-defined attributes. Each extracted value retains source document/version, original text or date precision, evidence span, confidence, sensitivity, approval state, scope, and freshness.

For efficient authorization, search, conflict detection, and evidence retrieval, approved/proposed facts are also stored as normalized records. The JSON aggregate is the flexible profile representation; normalized records are indexed projections, not a second source of truth. PostgreSQL JSONB is the first implementation. DynamoDB is deferred until measured access patterns justify the migration and transaction/versioning design is documented.

The intake flow is: upload and validate -> isolate/scan -> extract text or OCR -> detect source language -> schema-constrained profile extraction -> validate facts and evidence -> persist original artifact and proposed profile/facts -> show the candidate a review/edit/approve screen. No parse result becomes approved automatically. Supported formats and OCR/language capabilities are explicit and versioned; unknown or unreadable formats fail with a useful manual path.

## Specialized workflow agents

All agents are typed graph nodes, not autonomous chatbots. The coordinator owns state transitions, retries, checkpoints, and user interrupts.

| Agent | Responsibility | Narrow tools | Output |
|---|---|---|---|
| Candidate Profile Intake | Extract candidate-owned information from uploaded documents and propose profile updates. | Read isolated artifact, invoke model gateway, validate schema, create proposed profile/facts, fetch candidate-owned profile. | Versioned proposed profile, evidence references, parse warnings, questions. |
| Application Page Analysis | Interpret the user-selected page and normalize visible fields, options, requirements, locale, and control types. | Receive normalized DOM manifest; optional consent-gated screenshot analysis for visual ambiguity. | Typed page/field manifest with confidence and unsupported boundaries. |
| Answer Mapping | Match normalized fields to approved candidate facts/answers; draft evidence-bound narrative answers only when requested. | Tenant-scoped evidence retrieval, deterministic calculators, option/alias normalization. | Typed answer decisions with evidence, confidence, reason, and review requirement. |
| Fill Planning and Execution | Convert approved decisions into typed actions and execute them in the extension. | Deterministic policy, action schema, browser target resolver, packaged control adapters. | Expiring plan, action outcomes, read-back; never arbitrary code. |
| Validation and Recovery | Verify required fields, postconditions, page validation, and changes after a fill attempt. | Read-back results, rescan request, bounded retry policy, interrupt creation. | Validated/needs-rescan/manual status and concrete missing-field reasons. |

The first two graph flows are candidate intake and application-page resolution. A single workflow state carries user/session IDs, profile and policy versions, page fingerprint, agent/model/prompt versions, evidence IDs, decisions, actions, results, interrupts, and a redacted trace ID. Writes are idempotent and scoped to the authenticated user. Retries are bounded; after a failed validation/rescan cycle, control returns to the candidate.

## Page analysis and multilingual behavior

Accessible DOM labels and control semantics are the primary source for executable targets. A screenshot may be analyzed only after a user-initiated scan, only when it resolves a specific visual ambiguity, and only through an approved provider/data policy. Screenshots are not retained by default; visual analysis cannot invent a locator or authorize an action without a matching DOM target and deterministic validation.

Question and option text retain original language alongside normalized intent and detected language. The resolver may use multilingual semantic matching, but must preserve negation, jurisdiction, date precision, option orientation, and ambiguity. Low-confidence translation/mapping is surfaced for review. Initial certified support remains limited to declared languages and tested fixtures; language support is expanded by evaluation, not by a blanket claim.

## Observability and learning

Every request and application attempt receives a correlation/trace ID. Redacted spans record workflow/node name, versions, timings, retry/fallback outcome, tool name, policy result, evidence IDs, action/result codes, and cost/latency metadata. Raw resume text, screenshots, page HTML, secrets, and sensitive answers are excluded from general traces. Candidate corrections become versioned, scoped proposals and affect future behavior only after explicit approval. Cross-user training or answer sharing is not enabled.

## Delivery sequence

1. Replace demo identity with an approved authentication integration and tenant-scoped repository boundary; keep a clearly isolated local profile for development.
2. Extract the candidate-intake workflow from API routes; add flexible profile JSON, source/evidence lineage, asynchronous parse status, and candidate review.
3. Extract page analysis and answer mapping into typed, independently tested workflow nodes; add multilingual evaluation data.
4. Preserve the extension as a deterministic execution boundary; expand generic controls and certify site adapters with fixtures.
5. Add validation/recovery loop, trace propagation, redaction tests, dashboards, and failure runbooks.
6. Promote to AWS only after migrations, identity, artifact quarantine/scanning, encryption, observability, and release gates are operational.

The current repository is a local-first pilot: it has synchronous PDF/DOCX/TXT/Markdown/HTML/JSON/RTF upload, optional Mistral extraction, provider-backed OCR for scanned PDFs when configured, proposed facts and versioned JSON snapshots, a SQLite-backed dashboard, explicit typed resolution agents, redacted workflow traces, deterministic form resolution, and a bundled MV3 extension. Fake header authentication, local artifact storage, absent durable graph checkpoints, limited deterministic language detection, and uncertified generic site coverage are not production capabilities.
