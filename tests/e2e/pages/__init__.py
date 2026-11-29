"""Page Object Model (POM) classes for FastAPI Blog Playwright UI automation."""

from tests.e2e.pages.auth_pages import (
    ForgotPasswordPage,
    LoginPage,
    RegisterPage,
    ResetPasswordPage,
)
from tests.e2e.pages.base_page import BasePage
from tests.e2e.pages.blog_pages import (
    AccountPage,
    HomePage,
    PostDetailPage,
    UserPostsPage,
)

__all__ = [
    "AccountPage",
    "BasePage",
    "ForgotPasswordPage",
    "HomePage",
    "LoginPage",
    "PostDetailPage",
    "RegisterPage",
    "ResetPasswordPage",
    "UserPostsPage",
]
