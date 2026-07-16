# Local recovery runbook

1. Check `GET /v1/health/live` and `/v1/health/ready`.
2. Stop the Uvicorn process and restart it from the repository root.
3. For demo-only corruption, stop the API, remove `nextrole.db`, and restart to reseed fictional data.
4. If an extension plan is stale, rescan; do not edit a plan or retry a changed target.
5. If an adapter misbehaves, add its name to `NEXTROLE_ADAPTER_KILL_SWITCHES`, restart the API, and use manual completion.
6. If the page presents CAPTCHA, credentials, secure fields, or unexpected submission state, abort assisted execution and hand control to the candidate.
