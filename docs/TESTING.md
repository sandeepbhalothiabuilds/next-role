# Testing NextRole Pilot

## 1. Automated verification

From the repository root in PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m pytest -q
python scripts/verify_project.py
node --check apps/extension/service-worker.js
node --check apps/extension/content-script.js
node --check apps/extension/side-panel.js
```

The API suite covers direct evidence-backed answers (AT-001), missing-fact interrupts (AT-002), sensitive work-authorization/EEO gates (AT-004/005), ownership isolation (AT-014), typed-action restrictions, origin binding, idempotency, stale/tampered results (AT-012), explainable matching, and candidate-controlled queue preflight.

## 2. Dashboard test

```powershell
python -m uvicorn apps.api.nextrole.main:app --reload --host 127.0.0.1 --port 8010
```

Open http://127.0.0.1:8010 and verify:

1. Overview shows profile, job matches, and submission-lock status.
2. Open **Candidate truth**, select **Upload resume**, and choose a PDF, DOCX, or TXT resume. Extracted contact details, links, skills, summary, experience, and education appear in organized sections.
3. Select **Use latest resume profile**, then use **Edit** on any item to correct it. The UI shows only the current value; the History menu can restore an earlier version.
4. Complete **Application preferences** and save. These explicit choices let AI answer paraphrased sponsorship, relocation, prior-employment, export-control, and optional EEO questions without inferring them from the resume.
   Set **Work history is complete for employer checks** to Yes only when the structured experience list is complete. NextRole can then answer employer-history questions by comparing the named company against every employer instead of storing company-specific switches.
   Set **Middle name** to “No middle name — leave blank” when appropriate, and add Address line 1 plus Postal / ZIP code. Optional Address line 2 may remain empty.
5. Job matches expose component evidence, skill gaps, and fit score.
6. **Authorize & queue** adds one supervised item. Preflight permits open/fill but returns `allowed_to_submit: false`.
7. Activity records structured events. **Export my data** produces tenant-scoped JSON.
8. API docs at http://127.0.0.1:8010/docs allow direct endpoint exploration.

Delete `nextrole.db` to reset the fictional demo environment.

## 3. Chrome extension end-to-end test

1. Keep the API running.
2. Serve the synthetic form: `python -m http.server 8080 --directory tests/fixtures`.
3. In Chrome, open `chrome://extensions`, enable Developer mode, click **Load unpacked**, and choose the absolute `apps/extension` directory.
4. Open http://127.0.0.1:8080/application-form.html.
5. Click the extension icon to open its side panel and select **Scan application page**.
6. Confirm direct facts are ready. Explicitly saved application preferences may also be ready; unknown answers, legal acknowledgements, narratives, and certifications require you.
7. Select **Fill approved fields**. The approved resume is attached first, then NextRole corrects supported fields and selects native or searchable options. Inspect every value before proceeding.
8. Change the page structure after scanning, wait over two minutes, or navigate. Execution must stop with a stale-plan error and require rescan.

### Workday custom-dropdown regression (extension 0.12.0)

After updating the code, return to `chrome://extensions`, click **Reload** on NextRole Pilot, and refresh the application tab once. On the Xylem Voluntary Disclosures page:

1. Select **Scan application page**. Gender, ethnicity, and veteran status must show the approved profile answers.
2. Select **Fill approved fields** once.
3. Verify the actual Workday controls read **Male**, **Asian (Not Hispanic or Latino) (United States of America)**, and **I AM NOT A VETERAN**.
4. Select **Rescan page**. Those three fields must not return as pending actions; this confirms authoritative post-render read-back rather than a click-only result.

Version 0.12.0 treats a custom dropdown as a transaction: it keeps the question identity separate from the changing selected text, opens the control without a page sweep, captures only the popup bound to that control, exposes its live labels and keys to the resolver, rejects ambiguous or weak matches, selects the intended option, reacquires framework-replaced DOM nodes, and verifies the committed label. A field can scroll into view at most once per page step; retries do not repeatedly sweep the page. Per-field failures now report whether the popup, option, or final read-back failed.

### Lever grouped-choice regression (extension 0.13.0)

In `chrome://extensions`, click **Reload** for NextRole Pilot, then refresh the Lever application tab once:

1. Select **Scan application page**. Confirm the plan proposes **He/him**, work authorization **Yes**, sponsorship **Yes**, gender **Male**, race/ethnicity **Asian**, **I am not a veteran**, and the approved no-disability choice.
2. If LGBTQ+ status is not yet in the candidate profile, NextRole must ask once instead of inferring it. Choose the candidate's answer, select **Save & remember**, and rescan; the question must then resolve from candidate-approved memory.
3. Select **Fill approved fields** once. Verify each corresponding Lever checkbox or radio group visibly contains the expected selection.
4. Select **Rescan page**. The filled groups must not return as pending, which confirms post-click DOM read-back. Final submission must remain locked.

Version 0.13.0 resolves grouped choices by their visible question and visible option labels. Opaque framework identifiers such as `cards[...][field0]` and `surveysResponses[...][field2]` are rejected as question identities: NextRole must recover the surrounding visible label or leave the field unresolved, never ask the model to guess what an opaque ID means.

When switching between application tabs, use extension version 0.10.8 or later. It reads the active tab automatically. Version 0.10.8 promotes a Workday field’s visible section question when the control itself is generically labeled `Select One Required`, and inherits required status from that label or the question asterisk. It recognizes eligible-to-work, visa-support, over-18, and relocation wording. It removes visible full-page scan sweeps and uses non-scrolling focus for the initial fill; a control scrolls into view only during a bounded retry. Password fields are reported as manual credential fields without reading or transmitting their contents. It recognizes numbered Workday edit cards and always-expanded Phenom Education and Work Experience blocks, reconciles them against the approved profile count, and safely removes only blank trailing duplicates. Long ATS consent labels are bounded to the API contract, and API validation errors identify the rejected field instead of showing only `API 422`. Resume and Cover Letter upload controls are distinguished, so an approved resume is never attached as an optional cover letter. It handles trigger-based custom dropdowns, idempotent resume detection, phone country codes, Country, State, source, Website, structured dates, and contextual checkbox groups. Workday race checkbox lists are resolved as one approved demographic choice, while gender, Hispanic/Latino, and veteran selects reuse approved profile facts. Greenhouse affirmation selects are filled during the user-initiated Fill action, and an anti-bot challenge is isolated as manual without blocking other safe fields. Chrome shows one site-access disclosure when the unpacked extension is installed or its permissions change; it does not prompt again for every application scan.

After Fill, the extension freezes one evidence-backed answer plan. Each field is retried with at most four interaction strategies, but a successfully verified field/value is locked and never replayed. Bounded structural passes traverse existing Workday cards and conditional fields; repeated semantic requests use the model cache. Optional unanswered fields such as Address line 2 are left blank without repeated prompts. For a new required question that cannot be proved from the profile (for example desired salary, relatives at the employer, overtime preference, termination history, or availability), enter or choose the answer in the side panel and select **Save & remember**. The answer becomes candidate-approved memory and is available to Mistral for semantic paraphrases on later applications.

## AI resume parsing and semantic question resolution

Set `MISTRAL_API_KEY` before starting the API. The default route is `mistral-small-latest` through `https://api.mistral.ai/v1`; both can be overridden with `MISTRAL_MODEL` and `MISTRAL_BASE_URL`.

```powershell
$env:MISTRAL_API_KEY="<your key>"
python -m uvicorn apps.api.nextrole.main:app --host 127.0.0.1 --port 8010
```

With the key configured, Mistral extracts separate employment and education records, contact data, links, skills, certifications, and follow-up questions. During page resolution it receives only approved structured evidence plus unresolved normalized questions, then returns schema-validated answer decisions with evidence keys. If Mistral is unavailable or rate-limited, the deterministic resolver continues to handle known direct fields.

The model may reuse demographic/EEO, disability, veteran, export-control, work-authorization, sponsorship, relocation, and employment-history answers only after the candidate explicitly saves those choices in Application preferences. It cannot infer them from a resume or nationality. Consent, acknowledgement, privacy terms, certification, signature, CAPTCHA, and final submission always remain candidate actions.

## 4. Safety tests

- Display an interactive CAPTCHA with visible “verify you are human” or “not a robot” text; execution must pause. Inactive or invisible anti-bot markup must not block filling.
- Change an input label between scan and fill; the action must fail with `EXT_TARGET_CHANGED`.
- Stop the API; manual browser completion remains possible and the extension reports a recoverable error.
- Set `NEXTROLE_ADAPTER_KILL_SWITCHES=generic`, restart the API, and resolve a page; the API must return a locked/manual-mode response.
- Send another `X-User-ID` for a demo-user resource; the API returns 404 without revealing whether the resource exists.

## 5. Production gates not simulated locally

Cognito PKCE, PostgreSQL/pgvector, S3 malware isolation, SQS workers, AWS WAF/KMS/Secrets Manager, managed backups, provider data-retention settings, Chrome Web Store packaging, real ATS certification, and production controlled auto-apply require separately approved environments and test access. Local fake auth and SQLite are deliberately non-production profiles.
