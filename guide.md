# FastAPI Blog — Quick Guide

A quick reference for running, testing, and verifying the FastAPI Blog application locally and in Jenkins CI.

## Local Development

1. Sync dependencies:
   ```bash
   uv sync
   ```
2. Run database migrations:
   ```bash
   uv run alembic upgrade head
   ```
3. Start the server:
   ```bash
   uv run uvicorn main:app --reload
   ```

## Running Tests

```bash
uv run pytest
```

## CI / Jenkins Pipeline

Pushing to `main` triggers the Jenkins pipeline defined in `Jenkinsfile` (via `pollSCM` every ~2 minutes or GitHub webhook), which executes:

- Static analysis (`ruff`) and SAST (`bandit`)
- Isolated unit tests
- Reversible Alembic PostgreSQL migration checks
- Integration, API, contract, security, and coverage gates
- Playwright E2E and accessibility tests
