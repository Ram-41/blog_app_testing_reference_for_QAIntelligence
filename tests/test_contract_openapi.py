"""API Contract, OpenAPI 3.x Schema, Pydantic Conformance, and HTTP Header Invariant Tests."""

from __future__ import annotations

import allure
import pytest
from httpx import AsyncClient

import schemas
from tests.factories import create_authenticated_user, create_sample_post


@allure.feature("API Contract & OpenAPI Schema")
@pytest.mark.contract
class TestOpenAPIAndContracts:
    @pytest.mark.anyio
    async def test_openapi_schema_exposes_only_api_routes_with_expected_methods(
        self,
        client: AsyncClient,
    ):
        resp = await client.get("/openapi.json")
        assert resp.status_code == 200
        spec = resp.json()

        paths = spec["paths"]
        # HTML routes MUST be excluded via include_in_schema=False
        for html_route in ("/", "/posts", "/login", "/register", "/account", "/forgot-password"):
            assert html_route not in paths, f"HTML route leaked into OpenAPI schema: {html_route}"

        expected_contract = {
            "/health": {"get"},
            "/health/ready": {"get"},
            "/api/users": {"post"},
            "/api/users/token": {"post"},
            "/api/users/me": {"get"},
            "/api/users/me/password": {"patch"},
            "/api/users/forgot-password": {"post"},
            "/api/users/reset-password": {"post"},
            "/api/users/{user_id}": {"get", "patch", "delete"},
            "/api/users/{user_id}/posts": {"get"},
            "/api/users/{user_id}/picture": {"patch", "delete"},
            "/api/posts": {"get", "post"},
            "/api/posts/{post_id}": {"get", "put", "patch", "delete"},
        }
        for route, methods in expected_contract.items():
            assert route in paths, f"Missing API route from OpenAPI spec: {route}"
            assert methods.issubset(set(paths[route].keys())), (
                f"Route {route} missing methods: {methods - set(paths[route].keys())}"
            )

    @pytest.mark.anyio
    async def test_response_payloads_strictly_validate_against_pydantic_contracts(
        self,
        client: AsyncClient,
    ):
        user_raw, token, headers = await create_authenticated_user(client)

        # UserPrivate contract on /api/users and /api/users/me
        schemas.UserPrivate.model_validate(user_raw)
        assert "password_hash" not in user_raw
        assert "password" not in user_raw

        me_resp = await client.get("/api/users/me", headers=headers)
        assert me_resp.headers["content-type"].startswith("application/json")
        schemas.UserPrivate.model_validate(me_resp.json())

        # UserPublic contract MUST NOT expose email or password_hash
        pub_resp = await client.get(f"/api/users/{user_raw['id']}")
        pub_data = pub_resp.json()
        schemas.UserPublic.model_validate(pub_data)
        assert "email" not in pub_data
        assert "password_hash" not in pub_data

        # Token contract
        login_resp = await client.post(
            "/api/users/token",
            data={"username": user_raw["email"], "password": "StrongPass123!"},
        )
        token_model = schemas.Token.model_validate(login_resp.json())
        assert token_model.token_type == "bearer"
        assert len(token) > 20

        # PostResponse & PaginatedPostsResponse contracts
        post_raw = await create_sample_post(client, headers)
        schemas.PostResponse.model_validate(post_raw)
        assert "email" not in post_raw["author"]

        list_resp = await client.get("/api/posts")
        schemas.PaginatedPostsResponse.model_validate(list_resp.json())

    @pytest.mark.anyio
    async def test_http_header_and_error_format_contracts(self, client: AsyncClient):
        # 401 on protected endpoint must include WWW-Authenticate: Bearer and JSON body
        unauth = await client.get("/api/users/me")
        assert unauth.status_code == 401
        assert unauth.headers["content-type"].startswith("application/json")
        assert unauth.headers.get("www-authenticate", "").lower() == "bearer"

        # /api/* 404 and 422 MUST return JSON, NOT HTML
        api_404 = await client.get("/api/posts/999999")
        assert api_404.status_code == 404
        assert api_404.headers["content-type"].startswith("application/json")

        api_422 = await client.get("/api/posts/not-an-int")
        assert api_422.status_code == 422
        assert api_422.headers["content-type"].startswith("application/json")
        assert "detail" in api_422.json()

        # Unsupported HTTP methods return 405 Method Not Allowed
        method_not_allowed = await client.delete("/api/posts")
        assert method_not_allowed.status_code == 405

        # /reset-password MUST enforce Referrer-Policy: no-referrer
        reset_html = await client.get("/reset-password")
        assert reset_html.status_code == 200
        assert reset_html.headers.get("referrer-policy") == "no-referrer"
