"""Playwright Accessibility (WCAG Basics), Zero Console Error & Responsive Mobile UI Tests."""

from __future__ import annotations

import re

import allure
import pytest
from playwright.sync_api import Page, expect


@allure.feature("Browser E2E — Accessibility & Responsive UI")
@pytest.mark.e2e
@pytest.mark.accessibility
class TestAccessibilityAndResponsiveUI:
    @pytest.mark.parametrize("path", ["/", "/login", "/register", "/forgot-password"])
    def test_pages_have_semantic_landmarks_labels_alt_text_and_zero_js_errors(
        self,
        e2e_page: Page,
        path: str,
    ):
        resp = e2e_page.goto(path)
        assert resp is not None and resp.status == 200

        # Document language & non-empty title
        expect(e2e_page.locator("html")).to_have_attribute("lang", "en")
        assert e2e_page.title().startswith("FastAPI Blog")

        # Core WCAG landmarks present
        expect(e2e_page.locator("header nav")).to_have_count(1)
        expect(e2e_page.locator("main[role='main']")).to_have_count(1)
        expect(e2e_page.locator("footer")).to_have_count(1)

        # Every visible non-hidden form input has an associated <label for="...">
        unlabeled = e2e_page.evaluate(
            """() => {
                const inputs = Array.from(document.querySelectorAll('main input, main textarea'));
                return inputs
                    .filter(el => el.type !== 'hidden' && el.id)
                    .filter(el => !document.querySelector(`label[for="${el.id}"]`))
                    .map(el => el.id);
            }"""
        )
        assert unlabeled == [], f"Inputs missing <label for=...>: {unlabeled}"

        # Every image has a non-empty alt attribute
        missing_alt = e2e_page.evaluate(
            """() => {
                return Array.from(document.querySelectorAll('img'))
                    .filter(img => !img.getAttribute('alt') || img.getAttribute('alt').trim() === '')
                    .map(img => img.src);
            }"""
        )
        assert missing_alt == [], f"Images missing alt text: {missing_alt}"

        # Zero uncaught runtime JavaScript errors
        page_errors = getattr(e2e_page, "_captured_page_errors", [])
        assert page_errors == [], f"Uncaught JS page errors on {path}: {page_errors}"

    def test_mobile_viewport_navbar_collapse_and_no_horizontal_overflow(self, e2e_page: Page):
        e2e_page.set_viewport_size({"width": 375, "height": 812})
        e2e_page.goto("/")

        toggler = e2e_page.locator("button.navbar-toggler")
        expect(toggler).to_be_visible()
        expect(toggler).to_have_attribute("aria-label", "Toggle navigation")

        # Expand mobile menu and verify Login/Register links become visible
        toggler.click()
        expect(e2e_page.locator("#navbarToggle")).to_have_class(re.compile(r"\bshow\b"))
        expect(e2e_page.locator("#loggedOutNav a", has_text="Login")).to_be_visible()

        # Verify no horizontal layout overflow on mobile
        overflow = e2e_page.evaluate(
            "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        assert overflow <= 2, f"Horizontal overflow detected on mobile viewport: {overflow}px"
