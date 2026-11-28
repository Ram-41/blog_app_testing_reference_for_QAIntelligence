"""Production Posts CRUD, User Public API, and HTML Web UI template tests."""

import allure
import pytest
from httpx import AsyncClient

from tests.conftest import auth_header, create_test_user, login_user


@allure.feature("Posts CRUD & Authorization")
@pytest.mark.anyio
async def test_put_update_and_delete_post_lifecycle(client: AsyncClient):
    await create_test_user(client, username="author1", email="author1@example.com")
    token1 = await login_user(client, email="author1@example.com")
    await create_test_user(client, username="author2", email="author2@example.com")
    token2 = await login_user(client, email="author2@example.com")

    created = await client.post(
        "/api/posts",
        json={"title": "Initial Title", "content": "Initial body"},
        headers=auth_header(token1),
    )
    assert created.status_code == 201
    post_id = created.json()["id"]

    # Full PUT by wrong user blocked
    bad_put = await client.put(
        f"/api/posts/{post_id}",
        json={"title": "Hijacked", "content": "Nope"},
        headers=auth_header(token2),
    )
    assert bad_put.status_code == 403

    # Full PUT by owner succeeds
    good_put = await client.put(
        f"/api/posts/{post_id}",
        json={"title": "Replaced Title", "content": "Replaced body"},
        headers=auth_header(token1),
    )
    assert good_put.status_code == 200
    assert good_put.json()["title"] == "Replaced Title"
    assert good_put.json()["content"] == "Replaced body"

    # Delete by wrong user blocked
    bad_del = await client.delete(f"/api/posts/{post_id}", headers=auth_header(token2))
    assert bad_del.status_code == 403

    # Delete by owner succeeds and post disappears
    good_del = await client.delete(f"/api/posts/{post_id}", headers=auth_header(token1))
    assert good_del.status_code == 204

    missing = await client.get(f"/api/posts/{post_id}")
    assert missing.status_code == 404


@allure.feature("Posts CRUD & Authorization")
@pytest.mark.anyio
async def test_public_user_profile_and_user_posts_pagination(client: AsyncClient):
    user = await create_test_user(client, username="blogger", email="blogger@example.com")
    token = await login_user(client, email="blogger@example.com")

    for idx in range(3):
        res = await client.post(
            "/api/posts",
            json={"title": f"Article {idx}", "content": f"Body {idx}"},
            headers=auth_header(token),
        )
        assert res.status_code == 201

    pub = await client.get(f"/api/users/{user['id']}")
    assert pub.status_code == 200
    pub_data = pub.json()
    assert pub_data["username"] == "blogger"
    assert "email" not in pub_data  # UserPublic must not leak private email

    not_found = await client.get("/api/users/999999")
    assert not_found.status_code == 404

    user_posts = await client.get(f"/api/users/{user['id']}/posts?skip=0&limit=2")
    assert user_posts.status_code == 200
    up_data = user_posts.json()
    assert up_data["total"] == 3
    assert len(up_data["posts"]) == 2
    assert up_data["has_more"] is True


@allure.feature("Web HTML UI & Error Handlers")
@pytest.mark.anyio
async def test_html_pages_and_security_headers(client: AsyncClient):
    user = await create_test_user(client, username="webuser", email="webuser@example.com")
    token = await login_user(client, email="webuser@example.com")
    post = (
        await client.post(
            "/api/posts",
            json={"title": "Rendered Post", "content": "Visible on HTML home page"},
            headers=auth_header(token),
        )
    ).json()

    for path in (
        "/",
        "/posts",
        f"/posts/{post['id']}",
        f"/users/{user['id']}/posts",
        "/login",
        "/register",
        "/account",
        "/forgot-password",
    ):
        resp = await client.get(path)
        assert resp.status_code == 200, f"Expected 200 for {path}, got {resp.status_code}"
        assert "text/html" in resp.headers["content-type"]

    # Verify reset-password sets Referrer-Policy: no-referrer to protect reset token in URL
    reset_page = await client.get("/reset-password")
    assert reset_page.status_code == 200
    assert reset_page.headers.get("referrer-policy") == "no-referrer"

    # Verify home page renders created post title
    home = await client.get("/")
    assert "Rendered Post" in home.text

    # Verify HTML 404 & 422 custom error templates (vs JSON on /api/*)
    html_404 = await client.get("/posts/99999")
    assert html_404.status_code == 404
    assert "text/html" in html_404.headers["content-type"]

    html_422 = await client.get("/posts/not-an-integer")
    assert html_422.status_code == 422
    assert "text/html" in html_422.headers["content-type"]
