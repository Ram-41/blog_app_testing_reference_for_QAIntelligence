"""Playwright E2E UI Tests for Dynamic Pagination, Multi-User RBAC, XSS Guard & Auth Recovery."""

from __future__ import annotations

import uuid

import allure
import httpx
import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages import HomePage, LoginPage, PostDetailPage, UserPostsPage


def _seed_user(e2e_api: httpx.Client, prefix: str = "pw") -> tuple[dict, str]:
    suffix = uuid.uuid4().hex[:8]
    username = f"{prefix}_{suffix}"
    email = f"{prefix}_{suffix}@example.com"
    password = "StrongPassword123!"
    user_resp = e2e_api.post(
        "/api/users",
        json={"username": username, "email": email, "password": password},
    )
    assert user_resp.status_code == 201, user_resp.text
    tok_resp = e2e_api.post("/api/users/token", data={"username": email, "password": password})
    assert tok_resp.status_code == 200, tok_resp.text
    return user_resp.json(), tok_resp.json()["access_token"]


@allure.feature("Browser E2E — Multi-User UI RBAC")
@pytest.mark.e2e
def test_e2e_post_actions_hidden_for_non_owner_and_visible_for_owner(
    e2e_page: Page,
    e2e_api: httpx.Client,
):
    _owner, owner_token = _seed_user(e2e_api, prefix="owner")
    _viewer, viewer_token = _seed_user(e2e_api, prefix="viewer")

    post_resp = e2e_api.post(
        "/api/posts",
        json={"title": f"RBAC Post {uuid.uuid4().hex[:6]}", "content": "Owner-only controls"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert post_resp.status_code == 201
    post_id = post_resp.json()["id"]

    # Logged out -> actions hidden
    detail = PostDetailPage(e2e_page).open(post_id)
    expect(detail.post_actions).to_be_hidden()

    # Logged in as different user -> actions MUST remain hidden
    detail.set_access_token(viewer_token)
    e2e_page.reload()
    detail.expect_logged_in()
    expect(detail.post_actions).to_be_hidden()

    # Logged in as post owner -> Edit & Delete actions appear
    detail.set_access_token(owner_token)
    e2e_page.reload()
    expect(detail.post_actions).to_be_visible()


@allure.feature("Browser E2E — Dynamic JS Pagination & XSS Protection")
@pytest.mark.e2e
def test_e2e_user_posts_load_more_pagination_and_xss_escaping(
    e2e_page: Page,
    e2e_api: httpx.Client,
):
    user, token = _seed_user(e2e_api, prefix="pagin")
    headers = {"Authorization": f"Bearer {token}"}

    # Seed 12 posts so initial page renders 10 and "Load More Posts" loads remaining 2
    # Include an XSS payload in both the earliest post (fetched via JS Load More) and newest (SSR)
    xss_payload = '<img src=x onerror="window.__xssTriggered=true">'
    for idx in range(12):
        title = f"Paginated-{idx:02d} {xss_payload}" if idx in (0, 11) else f"Paginated-{idx:02d}"
        r = e2e_api.post(
            "/api/posts",
            json={"title": title, "content": f"Body {idx} {xss_payload}"},
            headers=headers,
        )
        assert r.status_code == 201

    user_posts = UserPostsPage(e2e_page).open(user["id"])
    expect(user_posts.articles).to_have_count(10)
    expect(user_posts.load_more_button).to_be_visible()

    # Click Load More -> appends remaining 2 posts and hides the button
    user_posts.click_load_more()
    expect(user_posts.articles).to_have_count(12)
    expect(user_posts.load_more_button).to_be_hidden()

    # Neither SSR nor JS-appended posts may execute injected HTML/JS
    xss_flag = e2e_page.evaluate("() => window.__xssTriggered")
    assert xss_flag is None


@allure.feature("Browser E2E — Empty States, Login Errors & Stale Token Recovery")
@pytest.mark.e2e
def test_e2e_empty_user_posts_login_error_and_tampered_token_recovery(
    e2e_page: Page,
    e2e_api: httpx.Client,
):
    user, _token = _seed_user(e2e_api, prefix="empty")

    # 1. User with zero posts renders friendly empty state
    UserPostsPage(e2e_page).open(user["id"])
    expect(e2e_page.locator("body")).to_contain_text("No posts by this user yet.")

    # 2. Invalid credentials on /login display #errorModal
    login = LoginPage(e2e_page).open()
    login.fill_credentials(email=user["email"], password="DefinitelyWrongPassword!").submit()
    login.wait_and_dismiss_error_modal("Incorrect email or password")

    # 3. Corrupted/expired JWT in localStorage is automatically purged on page load
    home = HomePage(e2e_page).open()
    home.set_access_token("tampered.invalid.jwt")
    e2e_page.reload()
    home.expect_logged_out()
    assert home.get_access_token() is None
