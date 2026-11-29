"""Base Page Object with shared Bootstrap 5 modal, theme, auth, and navbar helpers."""

from __future__ import annotations

from playwright.sync_api import Page, expect


class BasePage:
    def __init__(self, page: Page) -> None:
        self.page = page

    def goto(self, path: str):
        return self.page.goto(path)

    # --- Bootstrap 5 Modal Helpers ---
    def wait_and_dismiss_success_modal(self, expected_text: str | None = None) -> None:
        modal = self.page.locator("#successModal.show")
        expect(modal).to_be_visible()
        if expected_text:
            expect(self.page.locator("#successMessage")).to_contain_text(expected_text)
        # Allow Bootstrap 5's 300ms fade-in transition to complete before dismissing
        self.page.wait_for_timeout(400)
        self.page.locator("#successModal .modal-footer button[data-bs-dismiss='modal']").click()

    def wait_and_dismiss_error_modal(self, expected_text: str | None = None) -> None:
        modal = self.page.locator("#errorModal.show")
        expect(modal).to_be_visible()
        if expected_text:
            expect(self.page.locator("#errorMessage")).to_contain_text(expected_text)
        self.page.wait_for_timeout(400)
        self.page.locator("#errorModal .modal-footer button[data-bs-dismiss='modal']").click()

    # --- Theme & Navbar Helpers ---
    def set_theme(self, value: str) -> None:
        self.page.click("#bd-theme")
        self.page.click(f"button[data-bs-theme-value='{value}']")

    def expect_theme(self, value: str) -> None:
        expect(self.page.locator("html")).to_have_attribute("data-bs-theme", value)

    def expect_logged_in(self, username: str | None = None) -> None:
        expect(self.page.locator("#loggedInNav")).to_be_visible()
        if username:
            expect(self.page.locator("#accountBtn")).to_have_text(username)

    def expect_logged_out(self) -> None:
        expect(self.page.locator("#loggedOutNav")).to_be_visible()

    def get_access_token(self) -> str | None:
        return self.page.evaluate("() => localStorage.getItem('access_token')")

    def set_access_token(self, token: str) -> None:
        self.page.evaluate("(t) => localStorage.setItem('access_token', t)", token)

    def open_account(self) -> None:
        self.page.click("#accountBtn")
        self.page.wait_for_url("**/account")

    # --- Global Create Post Modal ---
    def create_post_via_modal(self, *, title: str, content: str) -> None:
        self.page.click("button[data-bs-target='#createPostModal']")
        expect(self.page.locator("#createPostModal.show")).to_be_visible()
        self.page.wait_for_timeout(350)
        self.page.fill("#createPostForm #title", title)
        self.page.fill("#createPostForm #content", content)
        self.page.click("#createPostForm button[type='submit']")
        self.wait_and_dismiss_success_modal("created successfully")
