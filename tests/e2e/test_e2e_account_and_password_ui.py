"""Playwright E2E UI Tests for Account Settings, Password Change, Account Deletion & Reset Flows."""

from __future__ import annotations

import uuid
from pathlib import Path

import allure
import httpx
import pytest
from playwright.sync_api import Page, expect

from tests.e2e.pages import (
    AccountPage,
    ForgotPasswordPage,
    HomePage,
    LoginPage,
    ResetPasswordPage,
)


def _seed_user_via_api(
    e2e_api: httpx.Client,
    *,
    prefix: str = "pwacct",
    password: str = "AccountPass123!",
) -> tuple[dict, str]:
    suffix = uuid.uuid4().hex[:8]
    username = f"{prefix}_{suffix}"
    email = f"{prefix}_{suffix}@example.com"
    r = e2e_api.post(
        "/api/users",
        json={"username": username, "email": email, "password": password},
    )
    assert r.status_code == 201, r.text
    tok = e2e_api.post("/api/users/token", data={"username": email, "password": password})
    assert tok.status_code == 200, tok.text
    return r.json(), tok.json()["access_token"]


@allure.feature("Browser E2E — Account & Profile Management")
@pytest.mark.e2e
def test_e2e_update_profile_and_duplicate_conflict_modal(e2e_page: Page, e2e_api: httpx.Client):
    user1, token1 = _seed_user_via_api(e2e_api, prefix="upd1")
    user2, _token2 = _seed_user_via_api(e2e_api, prefix="upd2")

    HomePage(e2e_page).open().set_access_token(token1)
    account = AccountPage(e2e_page).open()
    account.expect_loaded_for(username=user1["username"], email=user1["email"])

    # Attempting to claim user2's username displays error modal
    account.update_profile(username=user2["username"], email=user1["email"])
    account.wait_and_dismiss_error_modal("Username already exists")

    # Updating to a unique username + email succeeds and updates header display
    new_username = f"renamed_{uuid.uuid4().hex[:6]}"
    new_email = f"{new_username}@example.com"
    account.update_profile(username=new_username, email=new_email)
    account.wait_and_dismiss_success_modal("Profile updated successfully")
    account.expect_loaded_for(username=new_username, email=new_email)

    # Persists across reload
    e2e_page.reload()
    account.expect_loaded_for(username=new_username, email=new_email)


@allure.feature("Browser E2E — Account & Profile Management")
@pytest.mark.e2e
def test_e2e_change_password_validation_and_relogin_in_browser(
    e2e_page: Page,
    e2e_api: httpx.Client,
):
    old_pw = "OldPassword123!"
    new_pw = "NewStrongPass456!"
    user, token = _seed_user_via_api(e2e_api, prefix="chpw", password=old_pw)

    HomePage(e2e_page).open().set_access_token(token)
    account = AccountPage(e2e_page).open()
    account.expect_loaded_for(username=user["username"], email=user["email"])

    # 1. Client-side mismatch shows error modal
    account.submit_change_password(
        current_password=old_pw,
        new_password=new_pw,
        confirm_new_password="DifferentNewPassword!",
    )
    account.wait_and_dismiss_error_modal("New passwords do not match")

    # 2. Wrong current password returns 400 error modal
    account.submit_change_password(current_password="WrongOldPassword!", new_password=new_pw)
    account.wait_and_dismiss_error_modal("Current password is incorrect")

    # 3. Valid password change succeeds, then logout and log back in with new password
    account.submit_change_password(current_password=old_pw, new_password=new_pw)
    account.wait_and_dismiss_success_modal("Password changed successfully")

    account.logout()
    LoginPage(e2e_page).login_successfully(email=user["email"], password=new_pw)


@allure.feature("Browser E2E — Account & Profile Management")
@pytest.mark.e2e
def test_e2e_profile_picture_preview_and_invalid_file_rejection(
    e2e_page: Page,
    e2e_api: httpx.Client,
    tmp_path: Path,
):
    user, token = _seed_user_via_api(e2e_api, prefix="picui")

    HomePage(e2e_page).open().set_access_token(token)
    account = AccountPage(e2e_page).open()
    account.expect_loaded_for(username=user["username"], email=user["email"])

    upload_btn = e2e_page.locator("#uploadPictureBtn")
    expect(upload_btn).to_be_disabled()

    # Selecting a valid image renders FileReader preview and enables Upload button
    sample_img = Path(__file__).resolve().parents[1] / "test_image.jpg"
    account.select_picture_file(sample_img)
    expect(e2e_page.locator("#imagePreview")).to_be_visible()
    expect(upload_btn).to_be_enabled()

    # Uploading a corrupt non-image file surfaces the server's 400 error in #errorModal
    bad_file = tmp_path / "corrupt.jpg"
    bad_file.write_bytes(b"definitely-not-a-valid-image")
    account.select_picture_file(bad_file)
    account.click_upload_picture()
    account.wait_and_dismiss_error_modal("Invalid image file")


@allure.feature("Browser E2E — Account & Profile Management")
@pytest.mark.e2e
def test_e2e_delete_account_clears_session_and_cascades_posts(
    e2e_page: Page,
    e2e_api: httpx.Client,
):
    password = "DeleteMePass123!"
    user, token = _seed_user_via_api(e2e_api, prefix="delme", password=password)
    post_title = f"Doomed Post {uuid.uuid4().hex[:6]}"
    create_resp = e2e_api.post(
        "/api/posts",
        json={"title": post_title, "content": "Will disappear when account is deleted."},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert create_resp.status_code == 201

    HomePage(e2e_page).open().set_access_token(token)
    account = AccountPage(e2e_page).open()
    account.expect_loaded_for(username=user["username"], email=user["email"])

    account.delete_account()
    home = HomePage(e2e_page)
    home.expect_logged_out()
    assert home.get_access_token() is None
    expect(e2e_page.locator("a.article-title", has_text=post_title)).to_have_count(0)

    # Deleted user can no longer log in
    login = LoginPage(e2e_page).open()
    login.fill_credentials(email=user["email"], password=password).submit()
    login.wait_and_dismiss_error_modal("Incorrect email or password")


@allure.feature("Browser E2E — Forgot & Reset Password Flows")
@pytest.mark.e2e
def test_e2e_forgot_password_and_reset_password_ui_guards(e2e_page: Page):
    # 1. Forgot Password always returns anti-enumeration 202 modal and clears form
    forgot = ForgotPasswordPage(e2e_page).open()
    forgot.request_reset("anyone@example.com")
    forgot.wait_and_dismiss_success_modal("If an account exists with this email")
    expect(e2e_page.locator("#email")).to_have_value("")

    # 2. Reset Password without ?token= shows error modal and disables Submit button
    reset_no_token = ResetPasswordPage(e2e_page).open(token=None)
    reset_no_token.wait_and_dismiss_error_modal("Invalid or missing reset token")
    expect(e2e_page.locator("#submitBtn")).to_be_disabled()

    # 3. Reset Password with token: mismatch triggers client error modal; bad token triggers 400 modal
    reset_with_token = ResetPasswordPage(e2e_page).open(token="forged-invalid-token")
    expect(e2e_page.locator("#submitBtn")).to_be_enabled()
    reset_with_token.submit_new_password(
        new_password="BrandNewPassword123!",
        confirm_password="MismatchPassword123!",
    )
    reset_with_token.wait_and_dismiss_error_modal("Passwords do not match")

    reset_with_token.submit_new_password(new_password="BrandNewPassword123!")
    reset_with_token.wait_and_dismiss_error_modal("Invalid or expired reset token")
