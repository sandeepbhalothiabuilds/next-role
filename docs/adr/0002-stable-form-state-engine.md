# ADR 0002: Stable form-state engine

## Status

Accepted.

## Decision

NextRole treats an application as a stateful form, not as a sequence of blind clicks.

1. Discover the rendered document, including lazy sections and open shadow roots.
2. Normalize controls into stable questions and option identities.
3. Resolve one evidence-backed answer plan from the approved candidate profile.
4. Execute only typed actions. Read the exact selected value back from the live control.
5. Lock every verified field/value for the rest of the user-initiated fill run.
6. Retry only failed actions, using at most four interaction strategies.
7. Run bounded discovery waves for conditional fields without replaying completed fields.
8. Treat repeatable sections as structural state machines: Add one indexed record, fill and verify its controls, select Done, then proceed to the next approved record.
9. Detect existing attachments and repeater records before mutating the page so retries are idempotent.
10. Keep CAPTCHA, signatures, and final submission outside the executor.

The DOM and accessibility semantics are authoritative for interaction. Visual analysis is a fallback for controls with no usable DOM semantics; it must still resolve to a constrained DOM target before execution. A screenshot alone is never proof that an input value was committed.

## Consequences

- A later rescan cannot replace a correct radio answer with the first option.
- Searchable locations cannot oscillate between filled and blank across retries.
- React, Angular, and web-component controls can be handled through native inputs, visible labels, or open shadow roots.
- A post-fill result is successful only when the live page state matches the planned value.
