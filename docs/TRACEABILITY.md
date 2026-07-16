# Requirement traceability

| SOW / work package | Implementation | Acceptance evidence |
|---|---|---|
| WP-01, WP-02 | Root commands, locked Python dependencies, strict Pydantic contracts, MV3 manifest, CI | `test_contracts.py`, `verify_project.py` |
| FR-PRO-001..009, WP-04 | Versioned proposed/approved facts, sensitivity, evidence, ETag, export/delete | profile API tests |
| FR-MEM-001..010, WP-06 | Scoped answer records that require candidate-owned evidence | answer API validation |
| FR-FRM-001..008, WP-08 | Accessible label/control/options/validation scanner; credential redaction/skip | synthetic fixture and manual extension test |
| FR-ANS-001..012, WP-10 | Deterministic classification, approved retrieval, sensitive/prohibited interrupts | AT-001, AT-002, AT-004, AT-005 |
| FR-EXE-001..012, WP-11/12 | Discriminated actions, hash/TTL/origin/page binding, constrained setters, read-back | contract and tamper tests; extension verification |
| FR-SES-001..008, WP-09/13 | Idempotent sessions/results, interrupts, scoped correction proposal, audit | API tests and audit screen |
| FR-JOB-001..014 | Approved-source ingestion, explainable score, hard filters, supervised queue | job and queue tests |
| AT-013 | CAPTCHA detection and immediate pause | `verify_project.py`, manual safety test |
| AT-014 | Cross-user ownership rejection | `test_origin_binding_and_cross_user_access` |
| AT-015 | Page text remains untrusted data; no page/model tool execution | typed contract plus no-eval verification |
| AT-023 | Environment adapter kill switch | API resolver gate and manual safety test |
| AT-024 | Tenant-scoped export and deletion endpoint | `test_export_is_tenant_scoped` |

The repository delivers the SOW-prescribed first end-to-end slice through WP-13. AWS production pilot, certified live ATS variants, paid model routes, document rendering, broad discovery connectors, and MVP 5 controlled submission remain environment-gated work packages rather than being falsely represented by local stubs.
