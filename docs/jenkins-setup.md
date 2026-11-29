# FastAPI Blog — Test Architecture & Jenkins CI/CD Runbook

## Test Pyramid Overview

| Layer | Pytest Marker | Files | Scope |
| --- | --- | --- | --- |
| **Unit** | `-m unit` | `tests/test_unit_core.py`, `tests/test_unit_ci_scripts.py` | Pure isolated tests (zero DB/network): Argon2/JWT crypto, Pillow EXIF/RGBA/P/GIF/WebP processing, SMTP email rendering, Pydantic boundaries, ORM properties, CI redaction/HMAC/DB-guard |
| **Smoke** | `-m smoke` | `tests/test_smoke.py` | Fast critical-path sanity checks for web routes, static assets, OpenAPI, and API golden path |
| **Integration** | `-m integration` | `tests/test_integration_api.py`, `tests/test_users.py`, `tests/test_posts.py`, `tests/test_auth_and_security.py`, `tests/test_posts_and_web_ui.py`, `tests/test_s3_and_media.py` | PostgreSQL persistence, transactional rollback isolation, cascade deletes, mocked S3 (`moto`) atomicity & error handling, password reset expiration/revocation, SSR HTML templates |
| **Contract** | `-m contract` | `tests/test_contract_openapi.py` | OpenAPI 3.x route exposure, HTML exclusion, strict Pydantic response schemas, `WWW-Authenticate` & `Referrer-Policy` header invariants, HTTP 405/404/422 contracts |
| **Security** | `-m security` | `tests/test_security_owasp.py` | OWASP Top 10: JWT attack vectors (`alg=none`, expired, forged secret, deleted user), full BOLA/IDOR matrix, SQLi resistance, stored XSS escaping, mass-assignment, anti-enumeration, spoofed upload rejection |
| **Performance** | `-m performance` | `tests/test_performance_and_concurrency.py` | SQLAlchemy `before_cursor_execute` N+1 SQL query regression guard, API/SSR p95 latency budgets, concurrent multi-session paginated read safety |
| **UI Automation (E2E)** | `-m e2e` | `tests/e2e/` + Page Object Model (`tests/e2e/pages/`) | Real Chromium Playwright browser journeys: auth modals, theme persistence, post CRUD, account updates, password change, profile picture preview/errors, account deletion, forgot/reset password, multi-user RBAC, Load More pagination, XSS execution guard, failure screenshots & Playwright trace `.zip`s |
| **Accessibility & Mobile** | `-m accessibility` | `tests/e2e/test_e2e_accessibility_and_responsive.py` | WCAG semantic landmarks, `<label for=...>`, image `alt` text, zero uncaught JS `pageerror`s, mobile (`375x812`) navbar collapse & overflow check |

## Local Commands

```powershell
# Fast isolated unit tests (zero database needed)
uv run pytest -m unit -v

# Smoke gate
uv run pytest -m smoke -v

# Full non-E2E suite with coverage enforcement
uv run pytest -m "not e2e" -v --cov=. --cov-fail-under=85 --cov-report=term-missing

# Security-only gate
uv run pytest -m security -v

# Playwright Chromium E2E & Accessibility suite
uv run pytest -m e2e -v

# Headed browser debugging
$env:PW_HEADLESS="false"; uv run pytest -m e2e -v
```

## Jenkins Pipeline Setup (`Jenkinsfile`)

1. **Create Pipeline Job**:
   - In Jenkins (`http://127.0.0.1:8080`), create a **Pipeline** job (e.g., `fastapi-blog-ci`).
   - Under **Pipeline -> Definition**, choose **Pipeline script from SCM** -> **Git** -> point to your repository and branch `*/main` with Script Path `Jenkinsfile`.
   - Run **Build Now** once manually after creating/updating the job so Jenkins registers the `triggers` (`pollSCM('H/2 * * * *')`, `githubPush()`, and nightly `cron('H 2 * * *')`) and parameters from `Jenkinsfile`.
   - From then on, Jenkins will automatically trigger in both scenarios:
     - **Every GitHub Push**: detected automatically via `Poll SCM` every ~2 minutes (works locally on `127.0.0.1` without a tunnel) or instantly via `githubPush()` webhook.
     - **Overnight Full Regression**: runs automatically every night at ~2:00 AM (`cron('H 2 * * *')`) and tags runs as `nightly-regression`.
2. **Recommended Jenkins Plugins**:
   - `junit` (JUnit test trend charts)
   - `allure-jenkins-plugin` (interactive Allure reports)
   - `htmlpublisher` (embedded Pytest Coverage HTML report)
   - `email-ext` (nightly & failure HTML build digest)
   - `timestamper` & `pipeline-stage-view`
3. **Optional SentinelQA Credentials** (*Manage Jenkins -> Credentials -> System -> Global credentials* as **Secret text**):
   - `SENTINELQA_ORG_ID`
   - `SENTINELQA_PROJECT_ID`
   - `SENTINELQA_INTEGRATION_ID`
   - `SENTINELQA_HMAC_SECRET`
4. **Build Parameters (`RUN_MODE`)**:
   - `ci_full`: Static analysis (Ruff + Bandit) -> Fast Unit Gate -> Alembic Migration Reversibility -> Full API/Integration/Contract/Security/Performance Suite (>=85% coverage) -> Playwright Chromium E2E & Accessibility Suite
   - `nightly_regression`: Same as `ci_full` + sends HTML email digest and tags run as `nightly-regression`
   - `smoke_only`: Fast critical-path sanity verification
   - `unit_and_api`: Backend + coverage gates without launching Chromium
   - `security_only`: Static Bandit SAST + OWASP runtime security suite
   - `e2e_only`: Playwright Chromium UI automation & accessibility suite
