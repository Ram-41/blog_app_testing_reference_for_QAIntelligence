"""Critical-path smoke test suite for fast post-deploy and PR sanity gating."""

from __future__ import annotations

import allure
import pytest
from httpx import AsyncClient

from tests.factories import create_authenticated_user, create_sample_post


@allure.feature("Smoke Suite")
@pytest.mark.smoke
class TestSmokeCriticalPaths:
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
