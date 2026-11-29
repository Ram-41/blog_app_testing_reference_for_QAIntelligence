"""Critical-path smoke test suite for fast post-deploy and PR sanity gating."""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest
from httpx import AsyncClient

from database import get_db
from main import app
from tests.factories import create_authenticated_user, create_sample_post


@allure.feature("Smoke Suite")
@pytest.mark.smoke
class TestSmokeCriticalPaths:
    @pytest.mark.anyio
    async def test_smoke_health_liveness_and_readiness_probes(self, client: AsyncClient):
        live = await client.get("/health")
        assert live.status_code == 200
        assert live.json() == {"status": "ok"}

        ready = await client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready", "database": "connected"}

    @pytest.mark.anyio
    async def test_smoke_health_readiness_returns_503_json_when_db_down(self, client: AsyncClient):
        broken_db = AsyncMock()
        broken_db.execute.side_effect = RuntimeError("RDS unreachable")

        prev_override = app.dependency_overrides.get(get_db)

        async def _broken_db():
            yield broken_db

        app.dependency_overrides[get_db] = _broken_db
        try:
            resp = await client.get("/health/ready")
            assert resp.status_code == 503
            assert resp.headers["content-type"].startswith("application/json")
            assert resp.json() == {"status": "unready", "database": "unavailable"}
        finally:
            if prev_override is not None:
                app.dependency_overrides[get_db] = prev_override
            else:
                app.dependency_overrides.pop(get_db, None)

    @pytest.mark.anyio
    async def test_smoke_core_web_and_api_endpoints_respond(self, client: AsyncClient):
        for route in ("/", "/posts", "/login", "/register", "/forgot-password", "/reset-password"):
            resp = await client.get(route)
            assert resp.status_code == 200, f"Smoke failed for {route}: {resp.status_code}"

        api_posts = await client.get("/api/posts")
        assert api_posts.status_code == 200
        assert "posts" in api_posts.json()

        openapi = await client.get("/openapi.json")
        assert openapi.status_code == 200
        assert openapi.json()["openapi"].startswith("3.")

    @pytest.mark.anyio
    async def test_smoke_static_assets_served(self, client: AsyncClient):
        for asset in ("/static/css/main.css", "/static/js/auth.js", "/static/js/utils.js"):
            resp = await client.get(asset)
            assert resp.status_code == 200, f"Static asset failed: {asset}"

    @pytest.mark.anyio
    async def test_smoke_end_to_end_api_user_and_post_golden_path(self, client: AsyncClient):
        user, _token, headers = await create_authenticated_user(client)

        me = await client.get("/api/users/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["id"] == user["id"]

        post = await create_sample_post(client, headers, title="Smoke Post", content="Smoke body")
        fetched = await client.get(f"/api/posts/{post['id']}")
        assert fetched.status_code == 200
        assert fetched.json()["title"] == "Smoke Post"

        deleted = await client.delete(f"/api/posts/{post['id']}", headers=headers)
        assert deleted.status_code == 204
