"""Browser-level smoke coverage for the built DataLens React application.

The API is stubbed so this test focuses on real browser rendering and
interaction. Production API/Compose integration is covered by separate CI
smoke tests; this test does not claim to replace those checks.
"""
from __future__ import annotations

import json
import os

from playwright.sync_api import sync_playwright

BASE_URL = os.environ.get("DATALENS_E2E_BASE_URL", "http://127.0.0.1:4173")


def fulfill(route, body: dict, status: int = 200) -> None:
    route.fulfill(status=status, content_type="application/json", body=json.dumps(body))


def main() -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/api/auth/session",
            lambda route: fulfill(route, {
                "authEnabled": True,
                "registrationAllowed": True,
                "authenticated": False,
                "user": None,
            }),
        )
        page.route(
            "**/api/auth/register",
            lambda route: fulfill(route, {
                "user": {
                    "id": "browser-e2e-user",
                    "name": "Browser Test",
                    "email": "browser-e2e@example.test",
                    "projectId": "browser-e2e-project",
                    "projectName": "Browser E2E workspace",
                }
            }),
        )
        page.route(
            "**/api/projects/browser-e2e-project/versions",
            lambda route: fulfill(route, {"versions": []}),
        )
        page.route("**/api/health/ready", lambda route: fulfill(route, {"status": "ready"}))
        page.route("**/api/auth/logout", lambda route: fulfill(route, {"ok": True}))

        page.goto(BASE_URL, wait_until="networkidle")
        page.get_by_role("heading", name="Sign in to your workspace").wait_for()
        page.get_by_role("tab", name="Create account").click()
        page.get_by_label("Full name").fill("Browser Test")
        page.get_by_label("Email address").fill("browser-e2e@example.test")
        page.locator("#account-password").fill("StrongTestPassword123!")
        page.get_by_label("Confirm password").fill("StrongTestPassword123!")
        page.locator("form button[type='submit']").click()

        page.get_by_role("link", name="Upload CSVs").wait_for()
        page.locator(".api-status.ready").wait_for()
        assert "Browser E2E workspace" in page.locator(".workspace-switch").inner_text()

        for path, link_name, breadcrumb in [
            ("/upload", "Upload CSVs", "Upload CSVs"),
            ("/datasets", "Data catalog", "Data catalog"),
            ("/issues", "Quality issues", "Quality issues"),
            ("/relationships", "Relationships", "Relationships"),
            ("/ai", "AI workspace", "AI workspace"),
            ("/", "Overview", "Overview"),
        ]:
            page.get_by_role("link", name=link_name).click()
            page.wait_for_url(f"**{path}")
            page.wait_for_function(
                "(expected) => document.querySelector('.crumb strong')?.textContent === expected",
                arg=breadcrumb,
            )
            assert page.locator(".crumb strong").inner_text() == breadcrumb

        page.get_by_role("button", name="Switch to dark mode").click()
        assert page.locator("html").get_attribute("data-theme") == "dark"
        page.get_by_role("button", name="Sign out Browser Test").click()
        page.get_by_role("heading", name="Sign in to your workspace").wait_for()

        browser.close()
        print("PASS: browser auth, workspace navigation, API status, theme, and logout")


if __name__ == "__main__":
    main()
