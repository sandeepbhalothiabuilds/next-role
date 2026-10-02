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
node --test tests/extension_lever_native_choices.test.mjs tests/extension_option_matching.test.cjs tests/extension_workday_combobox.test.mjs tests/extension_panel_batch.test.mjs tests/extension_identity_sync.test.mjs
```

For a local Candidate Truth layout audit with Chrome installed, set `NEXTROLE_AUDIT_USER_ID` to the selected local workspace ID and run `node scripts/audit_profile_layout.mjs`. It checks desktop, tablet, and mobile overflow and record controls. Browser profile and screenshots are deleted after the audit by default; set `NEXTROLE_AUDIT_KEEP_SCREENSHOTS=1` only if you need images for review, then remove those temporary images when finished.

The API suite covers direct evidence-backed answers (AT-001), missing-fact interrupts (AT-002), sensitive work-authorization/EEO gates (AT-004/005), ownership isolation (AT-014), typed-action restrictions, origin binding, idempotency, stale/tampered results (AT-012), explainable matching, and candidate-controlled queue preflight.

## 2. Dashboard test

```powershell
python -m uvicorn apps.api.nextrole.main:app --reload --host 127.0.0.1 --port 8010
```

Open http://127.0.0.1:8010 and verify:

1. Overview shows profile, job matches, and submission-lock status. **Manage workspace** lets you switch between local workspaces or create a new one; the selected workspace is the identity shared with the extension.
2. Open **Candidate truth**, select **Upload resume**, and choose a PDF, DOCX, TXT, Markdown, HTML, JSON, RTF, PNG, JPG, WEBP, or AVIF resume. Extracted contact details, links, skills, summary, experience, education, and additional sections appear as proposed facts. Scanned documents and images use Mistral OCR when `MISTRAL_API_KEY` is configured; without it the API explains that OCR is required.
3. For a structured resume, verify every employment record has its own employer/client, title, location, start date, end date/current flag, and grouped responsibility bullets. Verify education and certification records are separate. Upload activation happens automatically; use **Edit** on any item to correct it before filling. The UI shows only the current value; the History menu can restore an earlier version.
4. Upload the identical file again. The response/UI should report that the resume is unchanged, reuse the same profile version, and avoid creating another stored document or duplicate profile facts.
   The JSON response should also expose `parser.agents`, a `catalog_size` of at least 150, and `profile.attributes`. For each detected experience, inspect `company`, `role`, `start_month`, `start_year`, `end_month`, `end_year`, and `responsibilities`. Missing or candidate-only values must be visibly unresolved rather than guessed.
5. Complete **Application preferences** and save. These explicit choices let AI answer paraphrased sponsorship, relocation, prior-employment, export-control, and optional EEO questions without inferring them from the resume.
   Set **Work history is complete for employer checks** to Yes only when the structured experience list is complete. NextRole can then answer employer-history questions by comparing the named company against every employer instead of storing company-specific switches.
   Set **Middle name** to “No middle name — leave blank” when appropriate, and add Address line 1 plus Postal / ZIP code. Optional Address line 2 may remain empty.
6. Job matches expose component evidence, skill gaps, and fit score.
7. **Authorize & queue** adds one supervised item. Preflight permits open/fill but returns `allowed_to_submit: false`.
8. Activity records structured events. **Export my data** produces tenant-scoped JSON.
9. API docs at http://127.0.0.1:8010/docs allow direct endpoint exploration.

Delete `nextrole.db` to reset the fictional demo environment.

To intentionally remove old profile history while retaining one current fact and
one current extracted snapshot per user, first review the dry run and then
apply it:

```powershell
python scripts/consolidate_profile_versions.py
python scripts/consolidate_profile_versions.py --apply
```

The apply command creates a timestamped `nextrole.db.pre-consolidation-*.bak`,
resets retained profile/snapshot versions to `1`, removes legacy aggregate
resume keys, and does not delete uploaded source documents.

## 3. Chrome extension end-to-end test

1. Keep the API running.
2. Serve the synthetic form: `python -m http.server 8080 --directory tests/fixtures`.
3. In Chrome, open `chrome://extensions`, enable Developer mode, click **Load unpacked**, and choose the absolute `apps/extension` directory.
4. If you previously loaded the extension, click **Reload** after code or manifest changes. Refresh the dashboard tab at `http://127.0.0.1:8010` while the intended local account is selected. The side panel footer must show that account's display name and profile version. If it says **Profile not connected**, keep the dashboard open, return to Candidate truth, and scan again; the extension must not silently use `demo-user` for a newly created account.
5. Open http://127.0.0.1:8080/application-form.html.
6. Click the extension icon to open its side panel and select **Scan application page**.
7. Confirm direct facts are ready. Explicitly saved application preferences may also be ready; unknown answers, legal acknowledgements, narratives, and certifications require you.
8. For `Why are you interested in this role?` or another open-ended text prompt, confirm the side panel shows an editable grounded draft. Review or edit it and check **I reviewed this draft**. For other missing choices, explicitly select an option; dropdowns must begin blank rather than defaulting to the first answer. Click the single **Save selected answers** button once. The panel must stay visible, save in the background, and refresh the fill plan only once. If Mistral is unavailable or rate-limited, a deterministic evidence-backed draft is shown instead and the reason is displayed.
9. Select **Fill approved fields** after the updated plan appears. The approved resume is attached first, then NextRole corrects supported fields and selects native or searchable options. Inspect every value before proceeding.
10. Change the page structure after scanning, wait over two minutes, or navigate. Execution must stop with a stale-plan error and require rescan.

### Background answer saving (extension 0.15.0)

Scan a form with at least two unresolved questions. Choose both answers before clicking **Save selected answers**. The application tab and the side-panel results view must stay in place; one background save batch is followed by one plan refresh. A blank dropdown must not be saved, and an AI draft must require **I reviewed this draft**. If one save fails, the successful choice is marked saved, the other stays editable, and the plan is refreshed only after the remaining choice is saved or the user explicitly rescans. Legal acknowledgements and unsupported controls never appear as reusable answer inputs.

### Workday custom-dropdown regression (extension 0.12.0)

After updating the code, return to `chrome://extensions`, click **Reload** on NextRole Pilot, and refresh the application tab once. On the Xylem Voluntary Disclosures page:

1. Select **Scan application page**. Gender, ethnicity, and veteran status must show the approved profile answers.
2. Select **Fill approved fields** once.
3. Verify the actual Workday controls read **Male**, **Asian (Not Hispanic or Latino) (United States of America)**, and **I AM NOT A VETERAN**.
4. Select **Rescan page**. Those three fields must not return as pending actions; this confirms authoritative post-render read-back rather than a click-only result.

Version 0.12.0 treats a custom dropdown as a transaction: it keeps the question identity separate from the changing selected text, opens the control without a page sweep, captures only the popup bound to that control, exposes its live labels and keys to the resolver, rejects ambiguous or weak matches, selects the intended option, reacquires framework-replaced DOM nodes, and verifies the committed label. A field can scroll into view at most once per page step; retries do not repeatedly sweep the page. Per-field failures now report whether the popup, option, or final read-back failed.

### Lever grouped-choice regression (extension 0.14.0)

In `chrome://extensions`, click **Reload** for NextRole Pilot, then refresh the Lever application tab once:

1. Select **Scan application page**. Confirm the plan proposes **He/him**, work authorization **Yes**, sponsorship **Yes**, gender **Male**, race/ethnicity **Asian**, **I am not a veteran**, and the approved no-disability choice.
2. If LGBTQ+ status is not yet in the candidate profile, NextRole must ask once instead of inferring it. Choose the candidate's answer and select **Save selected answers**. The panel updates its plan once without a manual rescan; the question must then resolve from candidate-approved memory.
3. Select **Fill approved fields** once. Verify each corresponding Lever checkbox or radio group visibly contains the expected selection.
4. Select **Rescan page**. The filled groups must not return as pending, which confirms post-click DOM read-back. Final submission must remain locked.

Version 0.14.0 resolves grouped choices by their visible question and visible option labels. Opaque framework identifiers such as `cards[...][field0]` and `surveysResponses[...][field2]` are rejected as question identities: NextRole must recover the surrounding visible label or leave the field unresolved, never ask the model to guess what an opaque ID means. It also requires a verified local dashboard identity before a scan, so a newly created workspace cannot accidentally fill from the demo profile.

When switching between application tabs, use extension version 0.10.8 or later. It reads the active tab automatically. Version 0.10.8 promotes a Workday field’s visible section question when the control itself is generically labeled `Select One Required`, and inherits required status from that label or the question asterisk. It recognizes eligible-to-work, visa-support, over-18, and relocation wording. It removes visible full-page scan sweeps and uses non-scrolling focus for the initial fill; a control scrolls into view only during a bounded retry. Password fields are reported as manual credential fields without reading or transmitting their contents. It recognizes numbered Workday edit cards and always-expanded Phenom Education and Work Experience blocks, reconciles them against the approved profile count, and safely removes only blank trailing duplicates. Long ATS consent labels are bounded to the API contract, and API validation errors identify the rejected field instead of showing only `API 422`. Resume and Cover Letter upload controls are distinguished, so an approved resume is never attached as an optional cover letter. It handles trigger-based custom dropdowns, idempotent resume detection, phone country codes, Country, State, source, Website, structured dates, and contextual checkbox groups. Workday race checkbox lists are resolved as one approved demographic choice, while gender, Hispanic/Latino, and veteran selects reuse approved profile facts. Greenhouse affirmation selects are filled during the user-initiated Fill action, and an anti-bot challenge is isolated as manual without blocking other safe fields. Chrome shows one site-access disclosure when the unpacked extension is installed or its permissions change; it does not prompt again for every application scan.

After Fill, the extension freezes one evidence-backed answer plan. Each field is retried with at most four interaction strategies, but a successfully verified field/value is locked and never replayed. Bounded structural passes traverse existing Workday cards and conditional fields; repeated semantic requests use the model cache. Optional unanswered fields such as Address line 2 are left blank without repeated prompts. For new required questions that cannot be proved from the profile (for example desired salary, relatives at the employer, overtime preference, termination history, or availability), enter or choose the answers in the side panel and select **Save selected answers** once. Successful answers become candidate-approved memory; failures remain visible for retry. The extension performs one background plan update after all selected saves succeed, without navigating the application tab.

## AI resume parsing and semantic question resolution

Copy `.env.example` to `.env` and replace `OPENROUTER_API_KEY` with the real key. Mistral is attempted first when configured; OpenRouter is automatically tried after a Mistral error such as HTTP 429. The default OpenRouter route is `google/gemini-2.5-flash` through `https://openrouter.ai/api/v1`; override it with `OPENROUTER_MODEL` and `OPENROUTER_BASE_URL` if needed.

```powershell
Copy-Item .env.example .env
# Edit .env: set OPENROUTER_API_KEY and optionally MISTRAL_API_KEY.
python -m uvicorn apps.api.nextrole.main:app --env-file .env --host 127.0.0.1 --port 8010
```

With either provider configured, the AI path extracts separate employment and education records, contact data, links, skills, certifications, additional resume sections, detected source language, and follow-up questions. For scanned PDFs, Mistral uses its OCR endpoint; OpenRouter uses its chat-completions PDF/file input path and the configured `OPENROUTER_PDF_ENGINE` (default `cloudflare-ai`). During page resolution the active provider receives only approved structured evidence plus unresolved normalized questions, then returns schema-validated answer decisions with evidence keys. Open-ended narrative prompts use a separate grounded drafting path with the application question, session job context, and approved profile evidence. If both providers fail, the application retains the deterministic evidence-backed fallback; it does not silently invent facts.

To verify fallback behavior without a second key, the model-gateway tests simulate a Mistral HTTP 429 and assert that OpenRouter is attempted next. With a real OpenRouter key, restart the API, confirm `/v1/health/ready` reports `openrouter:<model>` after fallback, then upload the sample resume and inspect `parser.mode`, `parser.llm_used`, `model_warning`, and `ocr_used`.

The model may reuse demographic/EEO, disability, veteran, export-control, work-authorization, sponsorship, relocation, and employment-history answers only after the candidate explicitly saves those choices in Application preferences. It cannot infer them from a resume or nationality. Consent, acknowledgement, privacy terms, certification, signature, CAPTCHA, and final submission always remain candidate actions.

## 4. Safety tests

- Display an interactive CAPTCHA with visible “verify you are human” or “not a robot” text; execution must pause. Inactive or invisible anti-bot markup must not block filling.
- Change an input label between scan and fill; the action must fail with `EXT_TARGET_CHANGED`.
- Stop the API; manual browser completion remains possible and the extension reports a recoverable error.
- Set `NEXTROLE_ADAPTER_KILL_SWITCHES=generic`, restart the API, and resolve a page; the API must return a locked/manual-mode response.
- Send another `X-User-ID` for a demo-user resource; the API returns 404 without revealing whether the resource exists.

## 5. Production gates not simulated locally

The local account dialog also supports a username plus 12-character password. In that mode the API returns a signed bearer session; confirm `/v1/me` works with `Authorization: Bearer <access_token>`, confirm a conflicting `X-User-ID` cannot change the returned identity, then use **Sign out** and verify the extension loses the signed session. `NEXTROLE_FAKE_AUTH=true` intentionally retains the development-only workspace switcher; it is not tenant authentication.

Cognito/OIDC authorization-code + PKCE, provider-specific Google/Apple/Facebook setup, PostgreSQL/pgvector, S3 malware isolation, SQS workers, AWS WAF/KMS/Secrets Manager, managed backups, provider data-retention settings, Chrome Web Store packaging, real ATS certification, and production controlled auto-apply require separately approved environments and test access. Local fake auth, the self-hosted password path, and SQLite are not by themselves a public production profile.
