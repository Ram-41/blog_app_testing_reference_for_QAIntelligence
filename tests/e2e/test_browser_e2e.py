"""Production Playwright E2E Browser Tests for FastAPI Blog Web Application."""

from __future__ import annotations

import uuid

import allure
import pytest
from playwright.sync_api import Page, expect


def _dismiss_success_modal(page: Page, expected_text: str | None = None) -> None:
    """Wait for Bootstrap 5 fade-in to settle, verify message, and dismiss #successModal cleanly."""
    modal = page.locator("#successModal.show")
    expect(modal).to_be_visible()
    if expected_text:
        expect(page.locator("#successMessage")).to_contain_text(expected_text)
    # Bootstrap 5 ignores dismiss clicks while its 300ms fade-in transition is active
    page.wait_for_timeout(450)
    page.locator("#successModal .modal-footer button[data-bs-dismiss='modal']").click()


def _register_and_login_via_ui(page: Page, *, username: str, email: str, password: str) -> None:
    """Walk the real browser through /register -> modal -> /login -> modal -> /."""
    page.goto("/register")
    page.fill("#username", username)
    page.fill("#email", email)
    page.fill("#password", password)
    page.fill("#confirmPassword", password)
    page.click("#registerForm button[type='submit']")

    _dismiss_success_modal(page, "Account created successfully")
    page.wait_for_url("**/login")

    page.fill("#email", email)
    page.fill("#password", password)
    page.click("#loginForm button[type='submit']")

    _dismiss_success_modal(page, "Login successful")
    page.wait_for_url("**/")
    expect(page.locator("#loggedInNav")).to_be_visible()


@allure.feature("Browser E2E (Playwright)")
@pytest.mark.e2e
def test_e2e_home_navigation_and_theme_toggle(e2e_page: Page):
    e2e_page.goto("/")
    expect(e2e_page).to_have_title("FastAPI Blog - Home")
    expect(e2e_page.locator("a.navbar-brand")).to_have_text("FastAPI Blog")
    expect(e2e_page.locator("#loggedOutNav")).to_be_visible()

    # Switch to Dark mode via Bootstrap dropdown and verify persistence across reload
    e2e_page.click("#bd-theme")
    e2e_page.click("button[data-bs-theme-value='dark']")
    expect(e2e_page.locator("html")).to_have_attribute("data-bs-theme", "dark")

    e2e_page.reload()
    expect(e2e_page.locator("html")).to_have_attribute("data-bs-theme", "dark")

    # Switch back to Light mode
    e2e_page.click("#bd-theme")
    e2e_page.click("button[data-bs-theme-value='light']")
    expect(e2e_page.locator("html")).to_have_attribute("data-bs-theme", "light")


@allure.feature("Browser E2E (Playwright)")
@pytest.mark.e2e
def test_e2e_register_login_account_and_logout_journey(e2e_page: Page):
    suffix = uuid.uuid4().hex[:8]
    username = f"pwuser_{suffix}"
    email = f"pw_{suffix}@example.com"
    password = "PlaywrightPassword123!"

    # Verify client-side password mismatch feedback before submitting
    e2e_page.goto("/register")
    e2e_page.fill("#username", username)
    e2e_page.fill("#email", email)
    e2e_page.fill("#password", password)
    e2e_page.fill("#confirmPassword", "DifferentPass123!")
    expect(e2e_page.locator("#passwordError")).to_be_visible()

    # Complete valid registration and login
    _register_and_login_via_ui(e2e_page, username=username, email=email, password=password)

    # Verify JWT stored and Account Settings renders user info
    token = e2e_page.evaluate("() => localStorage.getItem('access_token')")
    assert token and len(token) > 20

    e2e_page.click("#accountBtn")
    e2e_page.wait_for_url("**/account")
    expect(e2e_page.locator("#displayUsername")).to_have_text(username)
    expect(e2e_page.locator("#displayEmail")).to_have_text(email)

    # Logout clears token and returns to logged-out navigation
    e2e_page.click("#logoutBtn")
    e2e_page.wait_for_url("**/")
    expect(e2e_page.locator("#loggedOutNav")).to_be_visible()
    assert e2e_page.evaluate("() => localStorage.getItem('access_token')") is None


@allure.feature("Browser E2E (Playwright)")
@pytest.mark.e2e
def test_e2e_create_edit_and_delete_post_in_browser(e2e_page: Page):
    suffix = uuid.uuid4().hex[:8]
    username = f"pwauthor_{suffix}"
    email = f"pwauthor_{suffix}@example.com"
    password = "AuthorPassword123!"

    _register_and_login_via_ui(e2e_page, username=username, email=email, password=password)

    # 1. Create a new post via the navbar modal
    post_title = f"Playwright E2E Post {suffix}"
    e2e_page.click("button[data-bs-target='#createPostModal']")
    expect(e2e_page.locator("#createPostModal")).to_be_visible()
    e2e_page.fill("#createPostForm #title", post_title)
    e2e_page.fill("#createPostForm #content", "Created end-to-end in real Chromium via Playwright.")
    e2e_page.click("#createPostForm button[type='submit']")

    _dismiss_success_modal(page=e2e_page)

    # Verify post renders on Home and click through to its detail page
    post_link = e2e_page.locator("a.article-title", has_text=post_title).first
    expect(post_link).to_be_visible()
    post_link.click()
    e2e_page.wait_for_url("**/posts/*")

    # 2. Owner sees Edit/Delete actions -> Edit Post
    expect(e2e_page.locator("#postActions")).to_be_visible()
    e2e_page.click("button[data-bs-target='#editModal']")
    expect(e2e_page.locator("#editModal.show")).to_be_visible()
    e2e_page.wait_for_timeout(350)

    updated_title = f"Updated E2E Post {suffix}"
    e2e_page.fill("#editTitle", updated_title)
    e2e_page.click("#editPostForm button[type='submit']")
    _dismiss_success_modal(page=e2e_page)
    expect(e2e_page.locator("h2.article-title")).to_have_text(updated_title)

    # 3. Delete Post via confirmation modal (redirects straight to Home)
    e2e_page.click("button[data-bs-target='#deleteModal']")
    expect(e2e_page.locator("#deleteModal.show")).to_be_visible()
    e2e_page.wait_for_timeout(350)
    e2e_page.click("#confirmDelete")
    e2e_page.wait_for_url("**/")
    expect(e2e_page.locator("a.article-title", has_text=updated_title)).to_have_count(0)


@allure.feature("Browser E2E (Playwright)")
@pytest.mark.e2e
def test_e2e_unauthenticated_account_redirects_to_login(e2e_page: Page):
    e2e_page.goto("/account")
    e2e_page.wait_for_url("**/login")
    expect(e2e_page.locator("h2")).to_have_text("Login")


@allure.feature("Browser E2E (Playwright)")
@pytest.mark.e2e
def test_e2e_custom_404_error_page(e2e_page: Page):
    resp = e2e_page.goto("/posts/999999")
    assert resp is not None and resp.status == 404
    expect(e2e_page.locator("body")).to_contain_text("Post not found")
