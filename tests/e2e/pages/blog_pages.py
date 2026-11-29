"""Page Objects for Home, User Posts, Post Detail, and Account Settings views."""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import Locator, expect

from tests.e2e.pages.base_page import BasePage


class HomePage(BasePage):
    def open(self) -> HomePage:
        self.goto("/")
        expect(self.page).to_have_title("FastAPI Blog - Home")
        return self

    @property
    def articles(self) -> Locator:
        return self.page.locator("#postsContainer article")

    @property
    def load_more_button(self) -> Locator:
        return self.page.locator("#loadMoreBtn")

    def open_post_by_title(self, title: str) -> None:
        link = self.page.locator("a.article-title", has_text=title).first
        expect(link).to_be_visible()
        link.click()
        self.page.wait_for_url("**/posts/*")

    def click_load_more(self) -> None:
        expect(self.load_more_button).to_be_visible()
        self.load_more_button.click()


class UserPostsPage(BasePage):
    def open(self, user_id: int) -> UserPostsPage:
        self.goto(f"/users/{user_id}/posts")
        return self

    @property
    def articles(self) -> Locator:
        return self.page.locator("#postsContainer article")

    @property
    def load_more_button(self) -> Locator:
        return self.page.locator("#loadMoreBtn")

    def click_load_more(self) -> None:
        expect(self.load_more_button).to_be_visible()
        self.load_more_button.click()


class PostDetailPage(BasePage):
    def open(self, post_id: int) -> PostDetailPage:
        self.goto(f"/posts/{post_id}")
        return self

    @property
    def post_actions(self) -> Locator:
        return self.page.locator("#postActions")

    def edit_post(self, *, title: str | None = None, content: str | None = None) -> None:
        expect(self.post_actions).to_be_visible()
        self.page.click("button[data-bs-target='#editModal']")
        expect(self.page.locator("#editModal.show")).to_be_visible()
        self.page.wait_for_timeout(350)
        if title is not None:
            self.page.fill("#editTitle", title)
        if content is not None:
            self.page.fill("#editContent", content)
        self.page.click("#editPostForm button[type='submit']")
        self.wait_and_dismiss_success_modal("Post updated successfully")

    def delete_post(self) -> None:
        expect(self.post_actions).to_be_visible()
        self.page.click("button[data-bs-target='#deleteModal']")
        expect(self.page.locator("#deleteModal.show")).to_be_visible()
        self.page.wait_for_timeout(350)
        self.page.click("#confirmDelete")
        self.page.wait_for_url("**/")


class AccountPage(BasePage):
    def open(self) -> AccountPage:
        self.goto("/account")
        return self

    def expect_loaded_for(self, *, username: str, email: str) -> None:
        expect(self.page.locator("#displayUsername")).to_have_text(username)
        expect(self.page.locator("#displayEmail")).to_have_text(email)

    def update_profile(self, *, username: str, email: str) -> None:
        self.page.fill("#username", username)
        self.page.fill("#email", email)
        self.page.click("#updateProfileForm button[type='submit']")

    def select_picture_file(self, file_path: Path | str) -> None:
        self.page.set_input_files("#pictureInput", str(file_path))

    def click_upload_picture(self) -> None:
        self.page.click("#uploadPictureBtn")

    def submit_change_password(
        self,
        *,
        current_password: str,
        new_password: str,
        confirm_new_password: str | None = None,
    ) -> None:
        self.page.fill("#currentPassword", current_password)
        self.page.fill("#newPassword", new_password)
        self.page.fill(
            "#confirmNewPassword",
            new_password if confirm_new_password is None else confirm_new_password,
        )
        self.page.click("#changePasswordBtn")

    def logout(self) -> None:
        self.page.click("#logoutBtn")
        self.page.wait_for_url("**/")
        self.expect_logged_out()

    def delete_account(self) -> None:
        self.page.click("button[data-bs-target='#deleteAccountModal']")
        expect(self.page.locator("#deleteAccountModal.show")).to_be_visible()
        self.page.wait_for_timeout(350)
        self.page.click("#confirmDeleteAccount")
        self.page.wait_for_url("**/")
