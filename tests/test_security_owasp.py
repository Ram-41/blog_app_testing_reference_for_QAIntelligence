"""OWASP Top 10 & Application Security Test Suite.

Covers JWT attack vectors, BOLA/IDOR authorization matrix, SQL injection resistance,
stored XSS output escaping, mass assignment protection, anti-enumeration, and upload hardening.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import AsyncMock, patch

import allure
import jwt
import pytest
from httpx import AsyncClient

import auth
from config import settings
from tests.conftest import auth_header
from tests.factories import (
    create_authenticated_user,
    create_sample_post,
    make_image_bytes,
)


@allure.feature("Security — JWT & Authentication Hardening")
@pytest.mark.security
class TestJWTSecurity:
    @pytest.mark.anyio
    async def test_rejects_expired_wrong_secret_alg_none_and_malformed_sub_jwts(
        self,
        client: AsyncClient,
    ):
        user, _token, _headers = await create_authenticated_user(client)

        expired = auth.create_access_token(
            {"sub": str(user["id"])},
            expires_delta=timedelta(seconds=-5),
        )
        wrong_secret = jwt.encode(
            {"sub": str(user["id"]), "exp": datetime.now(UTC) + timedelta(minutes=10)},
            "attacker-forged-secret-key-32-bytes-long!!",
            algorithm=settings.algorithm,
        )
        alg_none = jwt.encode(
            {"sub": str(user["id"]), "exp": datetime.now(UTC) + timedelta(minutes=10)},
            key="",
            algorithm="none",
        )
        non_int_sub = auth.create_access_token({"sub": "admin-string-sub"})
        missing_sub = jwt.encode(
            {"exp": datetime.now(UTC) + timedelta(minutes=10)},
            settings.secret_key.get_secret_value(),
            algorithm=settings.algorithm,
        )

        for bad_token in (expired, wrong_secret, alg_none, non_int_sub, missing_sub):
            resp = await client.get("/api/users/me", headers=auth_header(bad_token))
            assert resp.status_code == 401
            assert resp.headers.get("www-authenticate", "").lower() == "bearer"

    @pytest.mark.anyio
    async def test_jwt_for_deleted_user_is_rejected_with_401(self, client: AsyncClient):
        user, _token, headers = await create_authenticated_user(client)
        del_resp = await client.delete(f"/api/users/{user['id']}", headers=headers)
        assert del_resp.status_code == 204

        stale_me = await client.get("/api/users/me", headers=headers)
        assert stale_me.status_code == 401
        assert stale_me.json()["detail"] == "User not found"


@allure.feature("Security — BOLA / IDOR Authorization Matrix")
@pytest.mark.security
class TestAuthorizationMatrix:
    @pytest.mark.anyio
    async def test_unauthenticated_and_cross_user_bola_matrix(self, client: AsyncClient):
        victim, _t1, h1 = await create_authenticated_user(
            client,
            username="victim_user",
            email="victim@example.com",
        )
        _attacker, _t2, h2 = await create_authenticated_user(
            client,
            username="attacker_user",
            email="attacker@example.com",
        )
        post = await create_sample_post(client, h1, title="Victim Post", content="Private edit")
        img = make_image_bytes(fmt="JPEG")

        # Unauthenticated calls MUST return 401
        assert (await client.get("/api/users/me")).status_code == 401
        assert (
            await client.patch(
                "/api/users/me/password",
                json={"current_password": "a", "new_password": "newpassword123"},
            )
        ).status_code == 401
        assert (
            await client.patch(f"/api/users/{victim['id']}", json={"username": "pwned"})
        ).status_code == 401
        assert (await client.delete(f"/api/users/{victim['id']}")).status_code == 401
        assert (
            await client.patch(
                f"/api/users/{victim['id']}/picture",
                files={"file": ("a.jpg", BytesIO(img), "image/jpeg")},
            )
        ).status_code == 401
        assert (await client.delete(f"/api/users/{victim['id']}/picture")).status_code == 401
        assert (
            await client.put(
                f"/api/posts/{post['id']}",
                json={"title": "x", "content": "y"},
            )
        ).status_code == 401
        assert (
            await client.patch(f"/api/posts/{post['id']}", json={"title": "x"})
        ).status_code == 401
        assert (await client.delete(f"/api/posts/{post['id']}")).status_code == 401

        # Cross-user (BOLA/IDOR) calls MUST return 403
        assert (
            await client.patch(
                f"/api/users/{victim['id']}",
                json={"username": "pwned"},
                headers=h2,
            )
        ).status_code == 403
        assert (
            await client.delete(f"/api/users/{victim['id']}", headers=h2)
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/users/{victim['id']}/picture",
                files={"file": ("a.jpg", BytesIO(img), "image/jpeg")},
                headers=h2,
            )
        ).status_code == 403
        assert (
            await client.delete(f"/api/users/{victim['id']}/picture", headers=h2)
        ).status_code == 403
        assert (
            await client.put(
                f"/api/posts/{post['id']}",
                json={"title": "pwned", "content": "pwned"},
                headers=h2,
            )
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/posts/{post['id']}",
                json={"title": "pwned"},
                headers=h2,
            )
        ).status_code == 403
        assert (
            await client.delete(f"/api/posts/{post['id']}", headers=h2)
        ).status_code == 403


@allure.feature("Security — Injection, XSS, Mass Assignment & Anti-Enumeration")
@pytest.mark.security
class TestInjectionXssAndUploadHardening:
    @pytest.mark.anyio
    async def test_sql_injection_payloads_cannot_bypass_login_or_corrupt_db(
        self,
        client: AsyncClient,
    ):
        user, _token, headers = await create_authenticated_user(client)
        await create_sample_post(
            client,
            headers,
            title="'; DROP TABLE posts; --",
            content="1 OR 1=1; DELETE FROM users; --",
        )

        for sqli in ("' OR '1'='1", "admin@example.com' --", "' UNION SELECT 1,2,3 --"):
            resp = await client.post(
                "/api/users/token",
                data={"username": sqli, "password": "' OR '1'='1"},
            )
            assert resp.status_code == 401

        # Tables remain intact and original user/posts still readable
        posts = await client.get("/api/posts")
        assert posts.status_code == 200
        assert posts.json()["total"] == 1
        assert (await client.get(f"/api/users/{user['id']}")).status_code == 200

    @pytest.mark.anyio
    async def test_stored_xss_payloads_are_html_escaped_in_ssr_templates(
        self,
        client: AsyncClient,
    ):
        xss_title = '<script>alert("xss-title")</script>'
        xss_content = '<img src=x onerror="alert(1)">'
        xss_username = '<b>evil"user</b>'

        user, _token, headers = await create_authenticated_user(
            client,
            username=xss_username,
            email="xss@example.com",
        )
        post = await create_sample_post(client, headers, title=xss_title, content=xss_content)

        for path in ("/", f"/posts/{post['id']}", f"/users/{user['id']}/posts"):
            html = (await client.get(path)).text
            assert "<script>alert(" not in html
            assert '<img src=x onerror="alert(1)">' not in html
            assert "&lt;script&gt;alert(" in html
            assert "&lt;img src=x onerror=" in html

    @pytest.mark.anyio
    async def test_mass_assignment_extra_fields_are_ignored(self, client: AsyncClient):
        reg = await client.post(
            "/api/users",
            json={
                "id": 99999,
                "username": "massassign",
                "email": "mass@example.com",
                "password": "ValidPassword123!",
                "image_file": "injected.jpg",
                "password_hash": "fakehash",
            },
        )
        assert reg.status_code == 201
        data = reg.json()
        assert data["id"] != 99999
        assert data["image_file"] is None

        login = await client.post(
            "/api/users/token",
            data={"username": "mass@example.com", "password": "ValidPassword123!"},
        )
        headers = auth_header(login.json()["access_token"])

        post_resp = await client.post(
            "/api/posts",
            json={
                "id": 88888,
                "user_id": 99999,
                "title": "Legit",
                "content": "Body",
                "likes": 999999,
            },
            headers=headers,
        )
        assert post_resp.status_code == 201
        pdata = post_resp.json()
        assert pdata["id"] != 88888
        assert pdata["user_id"] == data["id"]

    @pytest.mark.anyio
    async def test_anti_enumeration_responses_are_identical(self, client: AsyncClient):
        user, _token, _headers = await create_authenticated_user(client)

        # Login error message identical for unknown email vs bad password
        r_unknown = await client.post(
            "/api/users/token",
            data={"username": "nonexistent@example.com", "password": "StrongPass123!"},
        )
        r_wrong_pw = await client.post(
            "/api/users/token",
            data={"username": user["email"], "password": "WrongPassword999!"},
        )
        assert r_unknown.status_code == r_wrong_pw.status_code == 401
        assert r_unknown.json() == r_wrong_pw.json()

        # Forgot-password response identical for existing vs non-existing email
        with patch("routers.users.send_password_reset_email", new_callable=AsyncMock):
            f_known = await client.post("/api/users/forgot-password", json={"email": user["email"]})
            f_unknown = await client.post(
                "/api/users/forgot-password",
                json={"email": "ghost@example.com"},
            )
        assert f_known.status_code == f_unknown.status_code == 202
        assert f_known.json() == f_unknown.json()

    @pytest.mark.anyio
    async def test_upload_rejects_spoofed_svg_html_and_empty_payloads(self, client: AsyncClient):
        user, _token, headers = await create_authenticated_user(client)

        malicious_payloads = [
            ("evil.jpg", b"<svg onload=alert(1)></svg>", "image/jpeg"),
            ("evil.png", b"<html><script>alert(1)</script></html>", "image/png"),
            ("empty.jpg", b"", "image/jpeg"),
        ]
        for fname, content, mime in malicious_payloads:
            resp = await client.patch(
                f"/api/users/{user['id']}/picture",
                files={"file": (fname, BytesIO(content), mime)},
                headers=headers,
            )
            assert resp.status_code == 400
            assert "Invalid image file" in resp.json()["detail"]
