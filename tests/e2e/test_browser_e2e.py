"""Core Production Playwright E2E Browser Tests using the Page Object Model."""

from __future__ import annotations

import uuid

import allure
import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages import (
    AccountPage,
    HomePage,
    LoginPage,
    PostDetailPage,
    RegisterPage,
)


@allure.feature("Browser E2E (Playwright)")
@pytest.mark.e2e
def test_e2e_home_navigation_and_theme_toggle(e2e_page: Page):
    home = HomePage(e2e_page).open()
    expect(e2e_page.locator("a.navbar-brand")).to_have_text("FastAPI Blog")
    home.expect_logged_out()

    # Switch to Dark mode via Bootstrap dropdown and verify persistence across reload
    home.set_theme("dark")
    home.expect_theme("dark")

    e2e_page.reload()
    home.expect_theme("dark")

    # Switch back to Light mode
    home.set_theme("light")
    home.expect_theme("light")


@allure.feature("Browser E2E (Playwright)")
@pytest.mark.e2e
def test_e2e_register_login_account_and_logout_journey(e2e_page: Page):
    suffix = uuid.uuid4().hex[:8]
    username = f"pwuser_{suffix}"
    email = f"pw_{suffix}@example.com"
    password = "PlaywrightPassword123!"

    # Verify client-side password mismatch feedback before submitting
    register_page = RegisterPage(e2e_page).open()
    register_page.fill_form(
        username=username,
        email=email,
        password=password,
        confirm_password="DifferentPass123!",
    )
    expect(e2e_page.locator("#passwordError")).to_be_visible()

    # Complete valid registration and login
    register_page.register_successfully(username=username, email=email, password=password)
    LoginPage(e2e_page).login_successfully(email=email, password=password)

    # Verify JWT stored and Account Settings renders user info
    home = HomePage(e2e_page)
    token = home.get_access_token()
    assert token and len(token) > 20

    home.open_account()
    account = AccountPage(e2e_page)
    account.expect_loaded_for(username=username, email=email)

    # Logout clears token and returns to logged-out navigation
    account.logout()
    assert account.get_access_token() is None


@allure.feature("Browser E2E (Playwright)")
@pytest.mark.e2e
def test_e2e_create_edit_and_delete_post_in_browser(e2e_page: Page):
    suffix = uuid.uuid4().hex[:8]
    username = f"pwauthor_{suffix}"
    email = f"pwauthor_{suffix}@example.com"
    password = "AuthorPassword123!"

    RegisterPage(e2e_page).register_successfully(username=username, email=email, password=password)
    LoginPage(e2e_page).login_successfully(email=email, password=password)

    # 1. Create a new post via the navbar modal
    post_title = f"Playwright E2E Post {suffix}"
    home = HomePage(e2e_page)
    home.create_post_via_modal(
        title=post_title,
        content="Created end-to-end in real Chromium via Playwright.",
    )

    # Verify post renders on Home and click through to its detail page
    home.open_post_by_title(post_title)

    # 2. Owner sees Edit/Delete actions -> Edit Post
    detail = PostDetailPage(e2e_page)
    updated_title = f"Updated E2E Post {suffix}"
    detail.edit_post(title=updated_title)
    expect(e2e_page.locator("h2.article-title")).to_have_text(updated_title)

    # 3. Delete Post via confirmation modal (redirects straight to Home)
    detail.delete_post()
    expect(e2e_page.locator("a.article-title", has_text=updated_title)).to_have_count(0)


@allure.feature("Browser E2E (Playwright)")
@pytest.mark.e2e
def test_e2e_unauthenticated_account_redirects_to_login(e2e_page: Page):
    AccountPage(e2e_page).open()
    e2e_page.wait_for_url("**/login")
    expect(e2e_page.locator("h2")).to_have_text("Login")


@allure.feature("Browser E2E (Playwright)")
@pytest.mark.e2e
def test_e2e_custom_404_error_page(e2e_page: Page):
    resp = e2e_page.goto("/posts/999999")
    assert resp is not None and resp.status == 404
    expect(e2e_page.locator("body")).to_contain_text("Post not found")
