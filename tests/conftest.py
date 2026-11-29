import asyncio
import json
import os
import sys
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://bloguser:blogpass@127.0.0.1:5433/test_blog",
)
os.environ["S3_BUCKET_NAME"] = "test-bucket"
os.environ["SECRET_KEY"] = "test-secret-key-for-testing-only"

os.environ["S3_ACCESS_KEY_ID"] = "testing"
os.environ["S3_SECRET_ACCESS_KEY"] = "testing"
os.environ["S3_REGION"] = "us-east-1"

os.environ["AWS_ACCESS_KEY_ID"] = "testing"
os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
os.environ["AWS_DEFAULT_REGION"] = "us-east-1"

import boto3
import pytest
from httpx import ASGITransport, AsyncClient
from moto import mock_aws
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from database import Base, get_db
from main import app

pytest_plugins = ["anyio"]

_COLLECTED_SPANS: list[dict[str, Any]] = []
_COLLECTED_LOGS: list[dict[str, Any]] = []


@pytest.fixture(scope="session")
def anyio_backend():
    """Use SelectorEventLoop for anyio async DB tests on Windows without affecting Playwright."""
    if sys.platform == "win32":
        return ("asyncio", {"loop_factory": asyncio.SelectorEventLoop})
    return "asyncio"


@pytest.fixture(autouse=True)
def sentinelqa_trace_context(request: pytest.FixtureRequest, record_property):
    """Attach a deterministic W3C trace_id & service_name to every test for SentinelQA correlation."""
    trace_id = uuid.uuid4().hex
    span_id = uuid.uuid4().hex[:16]
    record_property("trace_id", trace_id)
    record_property("span_id", span_id)
    record_property("service_name", "fastapi-blog")
    request.node._sentinelqa_trace_id = trace_id
    request.node._sentinelqa_span_id = span_id
    yield


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[Any]):
    """Capture structured OTel-compatible span & log entries per test execution."""
    outcome = yield
    rep = outcome.get_result()
    if rep.when != "call":
        return

    trace_id = getattr(item, "_sentinelqa_trace_id", uuid.uuid4().hex)
    span_id = getattr(item, "_sentinelqa_span_id", uuid.uuid4().hex[:16])
    status_code = "ERROR" if rep.failed else "OK"
    severity = "ERROR" if rep.failed else "INFO"
    now_iso = datetime.now(UTC).isoformat()

    _COLLECTED_SPANS.append(
        {
            "traceId": trace_id,
            "spanId": span_id,
            "serviceName": "fastapi-blog",
            "name": item.nodeid,
            "status": {
                "code": status_code,
                "message": str(rep.longrepr)[:400] if rep.failed else "passed",
            },
            "attributes": {
                "test.nodeid": item.nodeid,
                "test.outcome": rep.outcome,
                "test.duration_ms": round(rep.duration * 1000, 2),
            },
            "observed_at": now_iso,
        }
    )
    _COLLECTED_LOGS.append(
        {
            "trace_id": trace_id,
            "span_id": span_id,
            "service_name": "fastapi-blog",
            "severity": severity,
            "message": (
                f"Test {item.nodeid} {rep.outcome} in {rep.duration * 1000:.1f}ms"
                + (f": {str(rep.longrepr)[:300]}" if rep.failed else "")
            ),
            "observed_at": now_iso,
        }
    )


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Export captured W3C trace spans & logs to OTEL_OUTPUT_FILE for CI ingestion."""
    if not _COLLECTED_SPANS:
        return
    custom_path = os.environ.get("OTEL_OUTPUT_FILE", "").strip()
    if custom_path:
        out_file = Path(custom_path)
        if not out_file.is_absolute():
            out_file = Path(session.config.rootpath) / out_file
        out_file.parent.mkdir(parents=True, exist_ok=True)
    else:
        out_dir = Path(session.config.rootpath) / "reports"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / "otel-telemetry.json"
    out_file.write_text(
        json.dumps({"spans": _COLLECTED_SPANS, "logs": _COLLECTED_LOGS}, indent=2),
        encoding="utf-8",
    )


@pytest.fixture(scope="session")
def test_engine():
    engine = create_async_engine(
        os.environ["DATABASE_URL"],
        poolclass=NullPool,
    )
    return engine


@pytest.fixture(scope="session")
async def setup_database(test_engine):
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    yield

    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    await test_engine.dispose()


@pytest.fixture
async def db_session(
    test_engine,
    setup_database,
) -> AsyncGenerator[AsyncSession]:
    conn = await test_engine.connect()
    trans = await conn.begin()

    test_async_session = async_sessionmaker(
        bind=conn,
        class_=AsyncSession,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async with test_async_session() as session:
        try:
            yield session
        finally:
            await session.close()
            await trans.rollback()
            await conn.close()


@pytest.fixture
def mocked_aws():
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=os.environ["S3_BUCKET_NAME"])
        yield s3


@pytest.fixture
async def client(
    db_session: AsyncSession,
    mocked_aws,
) -> AsyncGenerator[AsyncClient]:

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as ac:
        yield ac

    app.dependency_overrides.clear()


async def create_test_user(
    client: AsyncClient,
    username: str = "testuser",
    email: str = "test@example.com",
    password: str = "testpassword123",
) -> dict:
    response = await client.post(
        "/api/users",
        json={
            "username": username,
            "email": email,
            "password": password,
        },
    )
    assert response.status_code == 201, f"Failed to create user: {response.text}"
    return response.json()


async def login_user(
    client: AsyncClient,
    email: str = "test@example.com",
    password: str = "testpassword123",
) -> str:
    response = await client.post(
        "/api/users/token",
        data={
            "username": email,
            "password": password,
        },
    )
    assert response.status_code == 200, f"Failed to login: {response.text}"
    return response.json()["access_token"]


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def sql_query_counter(test_engine):
    """Record SQL statements executed against test_engine during a test (for N+1 detection)."""
    queries: list[str] = []

    def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)

    event.listen(test_engine.sync_engine, "before_cursor_execute", _before_cursor_execute)
    try:
        yield queries
    finally:
        event.remove(test_engine.sync_engine, "before_cursor_execute", _before_cursor_execute)
