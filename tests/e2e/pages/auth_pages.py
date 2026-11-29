"""Page Objects for authentication flows: Register, Login, Forgot Password, Reset Password."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.e2e.pages.base_page import BasePage


class RegisterPage(BasePage):
    def open(self) -> RegisterPage:
        self.goto("/register")
        expect(self.page.locator("h2")).to_have_text("Register")
        return self

    def fill_form(
        self,
        *,
        username: str,
        email: str,
        password: str,
        confirm_password: str | None = None,
    ) -> RegisterPage:
        self.page.fill("#username", username)
        self.page.fill("#email", email)
        self.page.fill("#password", password)
        self.page.fill("#confirmPassword", password if confirm_password is None else confirm_password)
        return self

    def submit(self) -> None:
        self.page.click("#registerForm button[type='submit']")

    def register_successfully(self, *, username: str, email: str, password: str) -> None:
        self.open()
        self.fill_form(username=username, email=email, password=password)
        self.submit()
        self.wait_and_dismiss_success_modal("Account created successfully")
        self.page.wait_for_url("**/login")


class LoginPage(BasePage):
    def open(self) -> LoginPage:
        self.goto("/login")
        expect(self.page.locator("h2")).to_have_text("Login")
        return self

    def fill_credentials(self, *, email: str, password: str) -> LoginPage:
        self.page.fill("#email", email)
        self.page.fill("#password", password)
        return self

    def submit(self) -> None:
        self.page.click("#loginForm button[type='submit']")

    def login_successfully(self, *, email: str, password: str) -> None:
        self.open()
        self.fill_credentials(email=email, password=password)
        self.submit()
        self.wait_and_dismiss_success_modal("Login successful")
        self.page.wait_for_url("**/")
        self.expect_logged_in()


class ForgotPasswordPage(BasePage):
    def open(self) -> ForgotPasswordPage:
        self.goto("/forgot-password")
        expect(self.page.locator("h2")).to_have_text("Forgot Password")
        return self

    def request_reset(self, email: str) -> None:
        self.page.fill("#email", email)
        self.page.click("#submitBtn")


class ResetPasswordPage(BasePage):
    def open(self, token: str | None = None) -> ResetPasswordPage:
        url = f"/reset-password?token={token}" if token else "/reset-password"
        self.goto(url)
        expect(self.page.locator("h2")).to_have_text("Reset Password")
        return self

    def submit_new_password(self, *, new_password: str, confirm_password: str | None = None) -> None:
        self.page.fill("#newPassword", new_password)
        self.page.fill(
            "#confirmPassword",
            new_password if confirm_password is None else confirm_password,
        )
        self.page.click("#submitBtn")
