# NextRole Pilot

NextRole Pilot is a local-first, evidence-grounded job application copilot. It stores candidate-approved facts, scans application forms with a Chrome Manifest V3 extension, resolves only supported answers, applies deterministic policy gates, creates typed fill plans, validates browser read-back, and keeps final submission under the candidate's control.

When `MISTRAL_API_KEY` is configured, Mistral provides schema-validated resume extraction and semantic question matching over candidate-approved evidence. Deterministic policy remains authoritative for sensitive and final actions.

This repository implements the SOW's first complete vertical slice (WP-01 through WP-13) and includes practical MVP 3/4 job matching and supervised queue foundations. It never bypasses CAPTCHA, invents candidate facts, executes server-provided JavaScript, stores job-site credentials, or automatically submits an application.

## Quick start

Requirements: Python 3.12+.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m uvicorn apps.api.nextrole.main:app --reload --host 127.0.0.1 --port 8010
```

Open http://127.0.0.1:8010. The API documentation is at http://127.0.0.1:8010/docs.

The app creates `nextrole.db` and seeds a fictional demo candidate plus sample jobs. Local fake authentication uses the `X-User-ID` header and defaults to `demo-user` in development.

## Chrome extension

1. Start the API on port 8010.
2. Open `chrome://extensions`, enable **Developer mode**, and choose **Load unpacked**.
3. Select `apps/extension` in this repository.
4. Open `tests/fixtures/application-form.html` in a normal local web server, for example:
   `python -m http.server 8080 --directory tests/fixtures`
5. Open the NextRole Pilot side panel, scan, review, then fill. Final submit is never clicked.

## Test

```powershell
python -m pytest -q
python scripts/verify_project.py
```

See [docs/TESTING.md](docs/TESTING.md) for API, UI, extension, and safety test scenarios.

## Layout

- `apps/api/nextrole`: FastAPI service, SQLite local persistence, deterministic resolver and policy engine.
- `apps/web`: dependency-free local dashboard served by FastAPI.
- `apps/extension`: MV3 side panel, service worker, scanner, and constrained executor.
- `packages/domain`: Pydantic domain contracts shared conceptually with extension contracts.
- `tests`: API/contract/policy tests and synthetic browser fixture.
- `docs`: ADRs, traceability, threat model, test guide, and operations notes.
- `infrastructure/terraform`: safe AWS pilot scaffold (no deployment is performed locally).

## Production note

SQLite and fake auth are local development profiles. Production deployment must select PostgreSQL, Cognito JWT validation, S3/SQS, KMS, WAF, private networking, managed secrets, and the release gates described in the SOW before handling real candidate data.
