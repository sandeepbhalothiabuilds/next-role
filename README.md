# NextRole Pilot

NextRole Pilot is a local-first, evidence-grounded job application copilot. It stores candidate-approved facts, scans application forms with a Chrome Manifest V3 extension, resolves only supported answers, applies deterministic policy gates, creates typed fill plans, validates browser read-back, and keeps final submission under the candidate's control.

When `MISTRAL_API_KEY` is configured, the Python Candidate Profile Intake agent uses schema-validated extraction, preserves a versioned flexible JSON snapshot, and can OCR scanned PDFs, images, and supported document files through Mistral's OCR endpoint before creating evidence-linked facts. OpenRouter can be configured as an automatic provider fallback for Mistral rate limits or outages; it covers structured extraction, OCR, semantic question matching, and grounded narrative drafts. If both providers fail, the application retains a deterministic evidence-backed fallback. Resume-backed profile data is available for candidate review and editing; sensitive candidate choices and final actions are never inferred from the resume.

Application resolution runs through explicit typed agents: page analysis, evidence-backed answer mapping, fill-plan validation, and execution-result recovery. Every intake and application workflow returns a correlation/trace ID; `/v1/traces/{trace_id}` exposes redacted node timings and outcomes for that user.

This repository implements the SOW's first complete vertical slice (WP-01 through WP-13) and includes practical MVP 3/4 job matching and supervised queue foundations. It never bypasses CAPTCHA, invents candidate facts, executes server-provided JavaScript, stores job-site credentials, or automatically submits an application.

## Quick start

Requirements: Python 3.12+.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env and replace the OpenRouter placeholder with your real key.
python -m uvicorn apps.api.nextrole.main:app --reload --env-file .env --host 127.0.0.1 --port 8010
```

Open http://127.0.0.1:8010. The API documentation is at http://127.0.0.1:8010/docs. In local workspace mode, clients can create an identity with `POST /v1/auth/register`. For a signed session, include a username and 12+ character password; the response token is used as `Authorization: Bearer <access_token>` by the dashboard and extension.

The app creates `nextrole.db` and seeds a fictional demo candidate plus sample jobs. `NEXTROLE_FAKE_AUTH=true` is an explicitly local-only workspace mode that accepts `X-User-ID`; set it to `false` to require a signed bearer session. A real `NEXTROLE_AUTH_SECRET` is mandatory in that mode. Social login is not represented by an unsafe placeholder button: production should put a configured OIDC provider (Google, Apple, Facebook, or an enterprise IdP) in front of the API and validate its issuer, audience, nonce, and PKCE flow.

## Chrome extension

1. Start the API on port 8010.
2. Open `chrome://extensions`, enable **Developer mode**, and choose **Load unpacked**.
3. Select `apps/extension` in this repository.
4. Open `tests/fixtures/application-form.html` in a normal local web server, for example:
   `python -m http.server 8080 --directory tests/fixtures`
5. Open the NextRole Pilot side panel and scan. Select any missing choices, review AI drafts, then click **Save selected answers** once; the panel saves them in the background and updates the fill plan without reloading the application page. Review the updated plan and click **Fill approved fields**. Final submit is never clicked.

## Test

```powershell
python -m pytest -q
python scripts/verify_project.py
node --test tests/extension_panel_batch.test.mjs tests/extension_identity_sync.test.mjs
```

See [docs/TESTING.md](docs/TESTING.md) for API, UI, extension, and safety test scenarios.

### Model providers

`.env` contains the complete provider configuration. Mistral is attempted first when `MISTRAL_API_KEY` is present. If it returns a transient failure such as HTTP 429, NextRole automatically tries OpenRouter using `OPENROUTER_API_KEY` and `OPENROUTER_MODEL`. The current placeholder model is `google/gemini-2.5-flash`; change it to any OpenRouter model that supports structured JSON and the required PDF/image inputs. Restart the API after changing provider variables.

## Layout

- `apps/api/nextrole`: FastAPI service, SQLite local persistence, deterministic resolver and policy engine.
- `apps/web`: dependency-free local dashboard served by FastAPI.
- `apps/extension`: MV3 side panel, service worker, scanner, and constrained executor.
- `packages/domain`: Pydantic domain contracts shared conceptually with extension contracts.
- `packages/agents`: typed profile intake/persistence, page analysis, answer mapping, plan validation, recovery, and trace orchestration.
- `tests`: API/contract/policy tests and synthetic browser fixture.
- `docs`: ADRs, traceability, threat model, test guide, and operations notes.
- `infrastructure/terraform`: safe AWS pilot scaffold (no deployment is performed locally).

## Production note

SQLite and fake auth are local development profiles. The built-in PBKDF2 session path is suitable for a self-hosted pilot, but a public service still needs an external OIDC provider, PostgreSQL migrations, quarantined object storage and malware scanning, secret management, rate limiting, CSRF/session controls, WAF, backups, and site-by-site browser certification before handling real candidate data.
