# Threat model summary

| Threat | Control |
|---|---|
| Malicious page text / prompt injection | Page content is typed untrusted data; no browser/model tools or executable response channel. |
| Stale or replaced DOM target | Origin, page fingerprint, accessible name, TTL, immediate re-query, and read-back checks. |
| Fabricated answer | Approved structured fact/evidence required; otherwise interrupt. |
| Sensitive/legal inference | Deterministic pattern policy always interrupts; confidence cannot override it. |
| Unauthorized submission | No local submit action; queue preflight always reports submit false. |
| Cross-user data access | Ownership predicate on every user resource; same 404 for absent and foreign records. |
| Replay/duplicate write | User-scoped idempotency records for sessions, resolutions, and execution results. |
| CAPTCHA or site restriction | Immediate manual handoff; adapter kill switch. |
| Excessive extension privilege | `activeTab`, explicit local API hosts, optional HTTPS permission; no cookies/debugger/history/clipboard. |
| PII leakage through logs | Audit stores event metadata, counts, versions, and resource IDs—not page HTML or raw document content. |
