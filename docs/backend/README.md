# BE-WP01 Backend foundation

Run from the repository root with Python 3.13.

```powershell
python -m pip install -c requirements-dev.lock -c requirements-optimization.lock -r requirements-backend.lock -e '.[ml,optimization,persistence,dev]'
python -m uvicorn taqamind.backend.app:create_app --factory --host 127.0.0.1 --port 8000
```

Install the repository's normal dependencies in the same isolated environment. Use
`GET /api/v1/health/live` to verify the HTTP process. Readiness requires a healthy
deployment-provided probe. The default foundation returns `503 DEPENDENCY_UNAVAILABLE`
for `GET /api/v1/health/ready`.

The default browser configuration uses same-origin requests. An explicit comma-separated
`TAQAMIND_BACKEND_CORS_ORIGINS` value enables credentialed cross-origin requests from
those exact origins. The browser session contract and DB-backed operations are pending
integration decisions. To inspect the current HTTP schema without exposing documentation
endpoints, call `create_app().openapi()` in Python.

## Academic contingency

Enable only in a local shell, then start the isolated read-only server.

```powershell
$env:TAQAMIND_BACKEND_ENVIRONMENT = 'local_academic_demo'
python -m taqamind.backend.demo
```

The server binds to `127.0.0.1:8001`. The worker process builds synthetic
Bakery data, assesses readiness, trains the genuine Shared ML model, scores
four held-out inputs, and uses CEI to run indicative valuation and a verified
hypothetical allocation. The allocation inputs are independently authorized
synthetic assumptions. An approved mapping from predictions to optimization
parameters is unavailable in the baseline.

Start with `GET /api/v1/organizations` and follow the organization and factory
IDs to the datasets, revisions and readiness routes. The console prints the
current prediction, optimization and integrated result identifiers. The API
returns `academic_demo` for the snapshot data, with an explicit synthetic-only
prediction qualification. The demo disables session creation, uploads, durable
job submission and publishing. The solver output retains the requirement for
human approval.
