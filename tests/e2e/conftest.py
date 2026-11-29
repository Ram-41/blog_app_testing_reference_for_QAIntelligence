"""Playwright E2E fixtures: live FastAPI server, W3C traceparent, traces & failure screenshots."""

from __future__ import annotations

import os
import socket
import subprocess  # nosec B404 - managed local uvicorn subprocess for E2E tests
import sys
import time
import urllib.request
import uuid
from collections.abc import Generator
from pathlib import Path

import allure
import httpx
import pytest
from playwright.sync_api import Browser, Page, sync_playwright


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_until_ready(url: str, timeout_seconds: float = 25.0) -> None:
    deadline = time.time() + timeout_seconds
    last_err: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:  # nosec B310
                if resp.status < 500:
                    return
        except Exception as exc:  # noqa: BLE001
            last_err = exc
        time.sleep(0.4)
    raise RuntimeError(f"E2E server at {url} did not become ready in {timeout_seconds}s: {last_err}")


@pytest.fixture(scope="session")
def live_server_url() -> Generator[str, None, None]:
    """Use E2E_BASE_URL (Docker/VPS staging) if set, else launch isolated local uvicorn on test_blog."""
    external_url = os.environ.get("E2E_BASE_URL", "").strip()
    if external_url:
        _wait_until_ready(external_url)
        yield external_url.rstrip("/")
        return

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    project_root = Path(__file__).resolve().parents[2]

    env = os.environ.copy()
    env["DATABASE_URL"] = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+psycopg://bloguser:blogpass@127.0.0.1:5433/test_blog",
    )
    env["S3_BUCKET_NAME"] = env.get("S3_BUCKET_NAME", "test-bucket")
    env["SECRET_KEY"] = env.get("SECRET_KEY", "test-secret-key-for-testing-only")

    # Ensure test_blog tables exist before uvicorn serves requests
    bootstrap_code = (
        "import asyncio, sys\n"
        "if sys.platform == 'win32': "
        "asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())\n"
        "from database import Base, engine\n"
        "import models\n"
        "async def init():\n"
        "    async with engine.begin() as conn:\n"
        "        await conn.run_sync(Base.metadata.create_all)\n"
        "    await engine.dispose()\n"
        "asyncio.run(init())\n"
    )
    subprocess.run(  # nosec B603
        [sys.executable, "-c", bootstrap_code],
        cwd=str(project_root),
        env=env,
        check=True,
    )

    # Start uvicorn explicitly on SelectorEventLoop (Windows psycopg3 async compatibility)
    server_runner = (
        "import asyncio, sys, uvicorn\n"
        "config = uvicorn.Config('main:app', host='127.0.0.1', port="
        f"{port}"
        ", log_level='warning')\n"
        "server = uvicorn.Server(config)\n"
        "if sys.platform == 'win32':\n"
        "    asyncio.run(server.serve(), loop_factory=asyncio.SelectorEventLoop)\n"
        "else:\n"
        "    asyncio.run(server.serve())\n"
    )
    proc = subprocess.Popen(  # nosec B603
        [sys.executable, "-c", server_runner],
        cwd=str(project_root),
        env=env,
    )
    try:
        _wait_until_ready(f"{base_url}/login")
        yield base_url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        # Clean up committed E2E rows from isolated local test_blog so subsequent suites start clean
        cleanup_code = (
            "import asyncio, sys\n"
            "if sys.platform == 'win32': "
            "asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())\n"
            "from database import Base, engine\n"
            "import models\n"
            "async def cleanup():\n"
            "    async with engine.begin() as conn:\n"
            "        await conn.run_sync(Base.metadata.drop_all)\n"
            "    await engine.dispose()\n"
            "asyncio.run(cleanup())\n"
        )
        subprocess.run(  # nosec B603
            [sys.executable, "-c", cleanup_code],
            cwd=str(project_root),
            env=env,
            check=False,
        )


@pytest.fixture(scope="session")
def browser() -> Generator[Browser, None, None]:
    headless = os.environ.get("PW_HEADLESS", "true").lower() != "false"
    with sync_playwright() as p:
        b = p.chromium.launch(headless=headless)
        yield b
        b.close()


@pytest.fixture
def e2e_api(live_server_url: str) -> Generator[httpx.Client, None, None]:
    """Sync HTTP API helper for fast E2E test data seeding and teardown."""
    with httpx.Client(base_url=live_server_url, timeout=15.0) as api_client:
        yield api_client


@pytest.fixture
def e2e_page(
    request: pytest.FixtureRequest,
    browser: Browser,
    live_server_url: str,
) -> Generator[Page, None, None]:
    """Isolated Chromium context with W3C traceparent, Playwright trace & failure screenshot."""
    trace_id = getattr(request.node, "_sentinelqa_trace_id", uuid.uuid4().hex)
    span_id = getattr(request.node, "_sentinelqa_span_id", uuid.uuid4().hex[:16])

    context = browser.new_context(
        base_url=live_server_url,
        viewport={"width": 1280, "height": 800},
    )
    context.tracing.start(screenshots=True, snapshots=True)

    # Inject W3C traceparent strictly on same-origin app requests (never on 3rd-party CDNs)
    def _inject_traceparent(route):
        headers = {
            **route.request.headers,
            "traceparent": f"00-{trace_id}-{span_id}-01",
        }
        route.continue_(headers=headers)

    context.route(f"{live_server_url}/**", _inject_traceparent)
    page = context.new_page()
    page.set_default_timeout(15_000)

    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    page._captured_page_errors = page_errors  # type: ignore[attr-defined]

    yield page

    rep_call = getattr(request.node, "rep_call", None)
    if rep_call is not None and rep_call.failed:
        shots_dir = Path(request.config.rootpath) / "reports" / "screenshots"
        shots_dir.mkdir(parents=True, exist_ok=True)
        shot_path = shots_dir / f"{request.node.name}.png"
        page.screenshot(path=str(shot_path), full_page=True)
        allure.attach.file(
            str(shot_path),
            name=f"failure-{request.node.name}",
            attachment_type=allure.attachment_type.PNG,
        )

        traces_dir = Path(request.config.rootpath) / "reports" / "traces"
        traces_dir.mkdir(parents=True, exist_ok=True)
        trace_path = traces_dir / f"{request.node.name}.zip"
        context.tracing.stop(path=str(trace_path))
        allure.attach.file(
            str(trace_path),
            name=f"trace-{request.node.name}",
            attachment_type="application/zip",
            extension="zip",
        )
    else:
        context.tracing.stop()

    context.close()


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call):
    outcome = yield
    rep = outcome.get_result()
    setattr(item, f"rep_{rep.when}", rep)
