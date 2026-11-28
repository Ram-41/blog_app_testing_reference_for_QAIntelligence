"""Production authentication, authorization, password lifecycle, and user security tests."""

from unittest.mock import AsyncMock, patch

import allure
import pytest
from httpx import AsyncClient

from tests.conftest import auth_header, create_test_user, login_user


@allure.feature("Authentication & Security")
@pytest.mark.anyio
async def test_create_user_duplicate_username_case_insensitive(client: AsyncClient):
    await create_test_user(client, username="AliceDev", email="alice@example.com")

    resp = await client.post(
        "/api/users",
        json={
            "username": "alicedev",
            "email": "alice2@example.com",
            "password": "password123",
        },
    )
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Username already exists"


@allure.feature("Authentication & Security")
@pytest.mark.anyio
async def test_login_case_insensitive_email_and_get_me(client: AsyncClient):
    user = await create_test_user(client, username="caseuser", email="CaseUser@Example.com")
    token = await login_user(client, email="caseuser@example.com")

    me_resp = await client.get("/api/users/me", headers=auth_header(token))
    assert me_resp.status_code == 200
    data = me_resp.json()
    assert data["id"] == user["id"]
    assert data["email"] == "caseuser@example.com"
    assert "password_hash" not in data


@allure.feature("Authentication & Security")
@pytest.mark.anyio
async def test_login_rejects_wrong_password_and_unknown_email(client: AsyncClient):
    await create_test_user(client)

    bad_pw = await client.post(
        "/api/users/token",
        data={"username": "test@example.com", "password": "wrongpassword"},
    )
    assert bad_pw.status_code == 401
    assert bad_pw.json()["detail"] == "Incorrect email or password"

    bad_email = await client.post(
        "/api/users/token",
        data={"username": "nobody@example.com", "password": "testpassword123"},
    )
    assert bad_email.status_code == 401
    assert bad_email.json()["detail"] == "Incorrect email or password"


@allure.feature("Authentication & Security")
@pytest.mark.anyio
async def test_me_rejects_missing_and_tampered_jwt(client: AsyncClient):
    no_auth = await client.get("/api/users/me")
    assert no_auth.status_code == 401

    bad_jwt = await client.get(
        "/api/users/me",
        headers=auth_header("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.tampered.sig"),
    )
    assert bad_jwt.status_code == 401


@allure.feature("Authentication & Security")
@pytest.mark.anyio
async def test_change_password_and_relogin_flow(client: AsyncClient):
    await create_test_user(client)
    token = await login_user(client)

    wrong = await client.patch(
        "/api/users/me/password",
        json={"current_password": "wrong_current", "new_password": "newsecurepassword123"},
        headers=auth_header(token),
    )
    assert wrong.status_code == 400
    assert wrong.json()["detail"] == "Current password is incorrect"

    ok = await client.patch(
        "/api/users/me/password",
        json={"current_password": "testpassword123", "new_password": "newsecurepassword123"},
        headers=auth_header(token),
    )
    assert ok.status_code == 200

    old_login = await client.post(
        "/api/users/token",
        data={"username": "test@example.com", "password": "testpassword123"},
    )
    assert old_login.status_code == 401

    new_token = await login_user(client, password="newsecurepassword123")
    assert len(new_token) > 20


@allure.feature("Authentication & Security")
@pytest.mark.anyio
async def test_forgot_and_reset_password_full_lifecycle_and_single_use(client: AsyncClient):
    await create_test_user(client)

    with patch("routers.users.send_password_reset_email", new_callable=AsyncMock) as mock_send:
        # Unknown email still returns 202 (anti-enumeration) without sending email
        unknown = await client.post(
            "/api/users/forgot-password",
            json={"email": "unknown@example.com"},
        )
        assert unknown.status_code == 202
        mock_send.assert_not_awaited()

        # Registered email triggers reset email with one-time token
        known = await client.post(
            "/api/users/forgot-password",
            json={"email": "test@example.com"},
        )
        assert known.status_code == 202
        mock_send.assert_awaited_once()
        reset_token = mock_send.call_args.kwargs["token"]

    # Invalid token rejected
    invalid = await client.post(
        "/api/users/reset-password",
        json={"token": "invalid-reset-token", "new_password": "brandnewpassword123"},
    )
    assert invalid.status_code == 400

    # Valid reset succeeds
    reset_ok = await client.post(
        "/api/users/reset-password",
        json={"token": reset_token, "new_password": "brandnewpassword123"},
    )
    assert reset_ok.status_code == 200

    # Reusing the same token must fail (single-use)
    reuse = await client.post(
        "/api/users/reset-password",
        json={"token": reset_token, "new_password": "anotherpassword123"},
    )
    assert reuse.status_code == 400

    # Login succeeds with the new password
    new_token = await login_user(client, password="brandnewpassword123")
    assert new_token


@allure.feature("Authentication & Security")
@pytest.mark.anyio
async def test_user_update_and_delete_authorization_and_cascade(client: AsyncClient):
    user1 = await create_test_user(client, username="owner1", email="owner1@example.com")
    token1 = await login_user(client, email="owner1@example.com")
    user2 = await create_test_user(client, username="other2", email="other2@example.com")
    token2 = await login_user(client, email="other2@example.com")

    # Cross-user update & delete forbidden (403)
    bad_upd = await client.patch(
        f"/api/users/{user1['id']}",
        json={"username": "hijacked"},
        headers=auth_header(token2),
    )
    assert bad_upd.status_code == 403

    bad_del = await client.delete(
        f"/api/users/{user1['id']}",
        headers=auth_header(token2),
    )
    assert bad_del.status_code == 403

    # Self update succeeds
    upd = await client.patch(
        f"/api/users/{user1['id']}",
        json={"username": "owner1_renamed"},
        headers=auth_header(token1),
    )
    assert upd.status_code == 200
    assert upd.json()["username"] == "owner1_renamed"

    # Create a post under user2, then delete user2 -> post cascades cleanly
    post_resp = await client.post(
        "/api/posts",
        json={"title": "Cascade Post", "content": "Will be removed with user"},
        headers=auth_header(token2),
    )
    assert post_resp.status_code == 201
    post_id = post_resp.json()["id"]

    del_resp = await client.delete(f"/api/users/{user2['id']}", headers=auth_header(token2))
    assert del_resp.status_code == 204

    get_post = await client.get(f"/api/posts/{post_id}")
    assert get_post.status_code == 404
