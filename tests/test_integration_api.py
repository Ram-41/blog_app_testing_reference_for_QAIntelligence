"""Comprehensive API, PostgreSQL ORM, S3 atomicity, and SSR HTML integration tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import AsyncMock, patch

import allure
import pytest
from botocore.exceptions import ClientError
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import auth
import models
from config import settings
from tests.factories import (
    create_authenticated_user,
    create_sample_post,
    make_image_bytes,
)


@allure.feature("Integration — Users & Profile Lifecycle")
@pytest.mark.integration
class TestUsersIntegration:
    @pytest.mark.anyio
    async def test_email_normalized_to_lowercase_and_duplicate_case_insensitive_rejected(
        self,
        client: AsyncClient,
    ):
        resp = await client.post(
            "/api/users",
            json={
                "username": "MixedCase",
                "email": "Mixed.Case@Example.COM",
                "password": "ValidPassword123!",
            },
        )
        assert resp.status_code == 201
        assert resp.json()["email"] == "mixed.case@example.com"

        dup = await client.post(
            "/api/users",
            json={
                "username": "AnotherUser",
                "email": "MIXED.CASE@example.com",
                "password": "ValidPassword123!",
            },
        )
        assert dup.status_code == 400
        assert dup.json()["detail"] == "Email already registered"

    @pytest.mark.anyio
    async def test_update_user_partial_fields_case_rename_and_conflict_checks(
        self,
        client: AsyncClient,
    ):
        u1, _t1, h1 = await create_authenticated_user(
            client,
            username="AliceDev",
            email="alice@example.com",
        )
        await create_authenticated_user(
            client,
            username="BobDev",
            email="bob@example.com",
        )

        # Case-only self-rename should succeed (not conflict with self)
        case_rename = await client.patch(
            f"/api/users/{u1['id']}",
            json={"username": "alicedev"},
            headers=h1,
        )
        assert case_rename.status_code == 200
        assert case_rename.json()["username"] == "alicedev"

        # Update email only (normalized to lowercase)
        email_upd = await client.patch(
            f"/api/users/{u1['id']}",
            json={"email": "Alice.New@Example.COM"},
            headers=h1,
        )
        assert email_upd.status_code == 200
        assert email_upd.json()["email"] == "alice.new@example.com"

        # Empty update payload is a clean no-op
        noop = await client.patch(f"/api/users/{u1['id']}", json={}, headers=h1)
        assert noop.status_code == 200
        assert noop.json()["username"] == "alicedev"

        # Conflict with existing username (case-insensitive)
        dup_user = await client.patch(
            f"/api/users/{u1['id']}",
            json={"username": "bobdev"},
            headers=h1,
        )
        assert dup_user.status_code == 400
        assert dup_user.json()["detail"] == "Username already exists"

        # Conflict with existing email (case-insensitive)
        dup_email = await client.patch(
            f"/api/users/{u1['id']}",
            json={"email": "BOB@EXAMPLE.COM"},
            headers=h1,
        )
        assert dup_email.status_code == 400
        assert dup_email.json()["detail"] == "Email already registered"

    @pytest.mark.anyio
    async def test_delete_user_cascades_posts_reset_tokens_and_deletes_s3_avatar(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        mocked_aws,
    ):
        user, _token, headers = await create_authenticated_user(client)
        post = await create_sample_post(client, headers)

        # Upload profile picture to S3
        img = make_image_bytes(fmt="JPEG")
        up = await client.patch(
            f"/api/users/{user['id']}/picture",
            files={"file": ("avatar.jpg", BytesIO(img), "image/jpeg")},
            headers=headers,
        )
        assert up.status_code == 200
        assert len(mocked_aws.list_objects_v2(Bucket="test-bucket").get("Contents", [])) == 1

        # Create a password reset token for this user
        with patch("routers.users.send_password_reset_email", new_callable=AsyncMock):
            fp = await client.post("/api/users/forgot-password", json={"email": user["email"]})
            assert fp.status_code == 202

        # Delete user -> removes DB user, posts, reset_tokens, AND S3 object
        del_resp = await client.delete(f"/api/users/{user['id']}", headers=headers)
        assert del_resp.status_code == 204

        assert (await client.get(f"/api/users/{user['id']}")).status_code == 404
        assert (await client.get(f"/api/posts/{post['id']}")).status_code == 404
        assert mocked_aws.list_objects_v2(Bucket="test-bucket").get("Contents") is None

        tokens = (
            await db_session.execute(
                select(models.PasswordResetToken).where(
                    models.PasswordResetToken.user_id == user["id"],
                ),
            )
        ).scalars().all()
        assert tokens == []

    @pytest.mark.anyio
    async def test_s3_upload_client_error_returns_500_without_corrupting_db(
        self,
        client: AsyncClient,
    ):
        user, _token, headers = await create_authenticated_user(client)
        img = make_image_bytes(fmt="PNG", mode="RGBA", color=(10, 20, 30, 255))

        error = ClientError(
            {"Error": {"Code": "InternalError", "Message": "Simulated S3 outage"}},
            "PutObject",
        )
        with patch("routers.users.upload_profile_image", side_effect=error):
            resp = await client.patch(
                f"/api/users/{user['id']}/picture",
                files={"file": ("avatar.png", BytesIO(img), "image/png")},
                headers=headers,
            )

        assert resp.status_code == 500
        assert "Failed to upload image" in resp.json()["detail"]

        # DB state must remain untouched (image_file still None)
        me = await client.get("/api/users/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["image_file"] is None

    @pytest.mark.anyio
    async def test_delete_profile_picture_cross_user_forbidden(
        self,
        client: AsyncClient,
        mocked_aws,
    ):
        u1, _t1, h1 = await create_authenticated_user(client)
        _u2, _t2, h2 = await create_authenticated_user(client)

        img = make_image_bytes(fmt="JPEG")
        up = await client.patch(
            f"/api/users/{u1['id']}/picture",
            files={"file": ("avatar.jpg", BytesIO(img), "image/jpeg")},
            headers=h1,
        )
        assert up.status_code == 200

        forbidden = await client.delete(f"/api/users/{u1['id']}/picture", headers=h2)
        assert forbidden.status_code == 403
        assert len(mocked_aws.list_objects_v2(Bucket="test-bucket").get("Contents", [])) == 1


@allure.feature("Integration — Password Reset Edge Cases")
@pytest.mark.integration
class TestPasswordResetEdgeCases:
    @pytest.mark.anyio
    async def test_expired_reset_token_rejected_and_purged_from_db(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
    ):
        user, _token, _headers = await create_authenticated_user(client)
        raw_token = auth.generate_reset_token()
        token_hash = auth.hash_reset_token(raw_token)

        expired_row = models.PasswordResetToken(
            user_id=user["id"],
            token_hash=token_hash,
            expires_at=datetime.now(UTC) - timedelta(minutes=5),
        )
        db_session.add(expired_row)
        await db_session.commit()

        resp = await client.post(
            "/api/users/reset-password",
            json={"token": raw_token, "new_password": "NewValidPassword123!"},
        )
        assert resp.status_code == 400
        assert resp.json()["detail"] == "Invalid or expired reset token"

        # Expired token must be deleted from DB on rejection
        remaining = (
            await db_session.execute(
                select(models.PasswordResetToken).where(
                    models.PasswordResetToken.token_hash == token_hash,
                ),
            )
        ).scalars().first()
        assert remaining is None

    @pytest.mark.anyio
    async def test_second_forgot_password_invalidates_previous_token(self, client: AsyncClient):
        user, _token, _headers = await create_authenticated_user(client)

        with patch("routers.users.send_password_reset_email", new_callable=AsyncMock) as mock_send:
            await client.post("/api/users/forgot-password", json={"email": user["email"]})
            first_token = mock_send.call_args.kwargs["token"]

            await client.post("/api/users/forgot-password", json={"email": user["email"]})
            second_token = mock_send.call_args.kwargs["token"]

        assert first_token != second_token

        old_resp = await client.post(
            "/api/users/reset-password",
            json={"token": first_token, "new_password": "NewValidPassword123!"},
        )
        assert old_resp.status_code == 400

        new_resp = await client.post(
            "/api/users/reset-password",
            json={"token": second_token, "new_password": "NewValidPassword123!"},
        )
        assert new_resp.status_code == 200

    @pytest.mark.anyio
    async def test_change_password_invalidates_outstanding_reset_tokens(
        self,
        client: AsyncClient,
    ):
        user, _token, headers = await create_authenticated_user(
            client,
            password="InitialPassword123!",
        )

        with patch("routers.users.send_password_reset_email", new_callable=AsyncMock) as mock_send:
            await client.post("/api/users/forgot-password", json={"email": user["email"]})
            pending_token = mock_send.call_args.kwargs["token"]

        chg = await client.patch(
            "/api/users/me/password",
            json={
                "current_password": "InitialPassword123!",
                "new_password": "ChangedPassword123!",
            },
            headers=headers,
        )
        assert chg.status_code == 200

        stale_reset = await client.post(
            "/api/users/reset-password",
            json={"token": pending_token, "new_password": "HijackPassword123!"},
        )
        assert stale_reset.status_code == 400


@allure.feature("Integration — Posts CRUD, Ordering & Pagination Boundaries")
@pytest.mark.integration
class TestPostsIntegration:
    @pytest.mark.anyio
    async def test_posts_put_patch_delete_404_and_partial_update_branches(
        self,
        client: AsyncClient,
    ):
        _user, _token, headers = await create_authenticated_user(client)

        assert (
            await client.put(
                "/api/posts/999999",
                json={"title": "Missing", "content": "Missing"},
                headers=headers,
            )
        ).status_code == 404
        assert (
            await client.patch(
                "/api/posts/999999",
                json={"title": "Missing"},
                headers=headers,
            )
        ).status_code == 404
        assert (await client.delete("/api/posts/999999", headers=headers)).status_code == 404

        post = await create_sample_post(client, headers, title="Keep Title", content="Old Body")

        # Content-only PATCH preserves title
        upd = await client.patch(
            f"/api/posts/{post['id']}",
            json={"content": "New Body"},
            headers=headers,
        )
        assert upd.status_code == 200
        assert upd.json()["title"] == "Keep Title"
        assert upd.json()["content"] == "New Body"

        # Empty PATCH is a safe no-op
        noop = await client.patch(f"/api/posts/{post['id']}", json={}, headers=headers)
        assert noop.status_code == 200
        assert noop.json()["content"] == "New Body"

    @pytest.mark.anyio
    async def test_pagination_boundaries_and_user_posts_edge_cases(self, client: AsyncClient):
        user, _token, headers = await create_authenticated_user(client)

        # Unknown user's posts -> 404
        assert (await client.get("/api/users/999999/posts")).status_code == 404

        # Existing user with 0 posts
        empty = await client.get(f"/api/users/{user['id']}/posts")
        assert empty.status_code == 200
        assert empty.json() == {
            "posts": [],
            "total": 0,
            "skip": 0,
            "limit": settings.posts_per_page,
            "has_more": False,
        }

        # Invalid pagination query bounds rejected with 422
        for bad_query in ("?skip=-1", "?limit=0", "?limit=101"):
            assert (await client.get(f"/api/posts{bad_query}")).status_code == 422
            assert (await client.get(f"/api/users/{user['id']}/posts{bad_query}")).status_code == 422

        # Skip beyond total returns empty page cleanly
        await create_sample_post(client, headers)
        beyond = await client.get("/api/posts?skip=50&limit=10")
        assert beyond.status_code == 200
        assert beyond.json()["posts"] == []
        assert beyond.json()["total"] == 1
        assert beyond.json()["has_more"] is False

    @pytest.mark.anyio
    async def test_ssr_pages_pagination_button_title_truncation_and_html_errors(
        self,
        client: AsyncClient,
    ):
        user, _token, headers = await create_authenticated_user(client)

        # Create posts_per_page + 2 posts to exercise has_more=True on SSR / and /users/{id}/posts
        long_title = "A" * 75
        long_title_post_id: int | None = None
        for idx in range(settings.posts_per_page + 2):
            title = long_title if idx == 0 else f"Paginated Post {idx}"
            created = await create_sample_post(client, headers, title=title, content="Body")
            if idx == 0:
                long_title_post_id = created["id"]

        home_resp = await client.get("/")
        assert home_resp.status_code == 200
        assert 'id="loadMoreBtn"' in home_resp.text

        user_posts_resp = await client.get(f"/users/{user['id']}/posts")
        assert user_posts_resp.status_code == 200
        assert 'id="loadMoreBtn"' in user_posts_resp.text
        assert user["username"] in user_posts_resp.text

        # Long post title truncated to 50 chars in HTML <title>
        assert long_title_post_id is not None
        detail_resp = await client.get(f"/posts/{long_title_post_id}")
        assert detail_resp.status_code == 200
        assert f"<title>FastAPI Blog - {'A' * 50}</title>" in detail_resp.text

        # Nonexistent user HTML route returns custom 404 template
        missing_user_html = await client.get("/users/999999/posts")
        assert missing_user_html.status_code == 404
        assert "text/html" in missing_user_html.headers["content-type"]
        assert "User not found" in missing_user_html.text

        # Invalid user_id HTML route returns custom 422 template
        invalid_user_html = await client.get("/users/not-a-number/posts")
        assert invalid_user_html.status_code == 422
        assert "text/html" in invalid_user_html.headers["content-type"]
