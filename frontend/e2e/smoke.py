"""Browser-level smoke coverage for core DataLens workspace flows.

The browser is real and the API is deterministic/mocked. Production API and
Compose integration are exercised by separate CI jobs; this suite verifies
the frontend's upload, navigation, review, refresh, AI-stream, theme and
authentication interactions without external credentials.
"""
from __future__ import annotations

import json
import os

from playwright.sync_api import sync_playwright

BASE_URL = os.environ.get("DATALENS_E2E_BASE_URL", "http://127.0.0.1:4173")
PROJECT_ID = "browser-e2e-project"
VERSION_ID = "version-e2e"


def fulfill(route, body: dict, status: int = 200) -> None:
    route.fulfill(status=status, content_type="application/json", body=json.dumps(body))


def main() -> None:
    review_state = {"status": "inferred", "updates": 0, "rebuilds": 0}
    tables = [
        {
            "id": "table-customers",
            "tableName": "customers",
            "rowCount": 2,
            "columns": [{"id": "customer-id", "columnName": "id", "inferredType": "integer", "isPkCandidate": True}],
        },
        {
            "id": "table-orders",
            "tableName": "orders",
            "rowCount": 2,
            "columns": [{"id": "order-customer-id", "columnName": "customer_id", "inferredType": "integer"}],
        },
    ]

    def relationship_payload():
        return {
            "relationships": [{
                "id": "relationship-e2e",
                "parentTable": "customers",
                "parentColumn": "id",
                "parentColumns": ["id"],
                "childTable": "orders",
                "childColumn": "customer_id",
                "childColumns": ["customer_id"],
                "confidence": 0.95,
                "confidenceBand": "high",
                "status": review_state["status"],
                "valueOverlap": 1.0,
                "orphanCount": 0,
                "orphanPercentage": 0.0,
                "orphanExamples": [],
                "evidence": {
                    "verification_level": "unambiguous",
                    "relationship_shape": "one_to_many",
                    "parent_columns": ["id"],
                    "child_columns": ["customer_id"],
                },
            }],
            "tables": tables,
            "manyToManyRelationships": [],
            "primaryKeyCandidates": [],
            "profileMode": "full",
        }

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
                    "projectId": PROJECT_ID,
                    "projectName": "Browser E2E workspace",
                }
            }),
        )
        page.route(
            f"**/api/projects/{PROJECT_ID}/versions",
            lambda route: fulfill(route, {"versions": [{"id": VERSION_ID, "status": "ready"}]}),
        )
        page.route(
            f"**/api/projects/{PROJECT_ID}",
            lambda route: fulfill(route, {"name": "Browser E2E workspace"}),
        )
        page.route("**/api/health/ready", lambda route: fulfill(route, {"status": "ready"}))
        page.route("**/api/auth/logout", lambda route: fulfill(route, {"ok": True}))

        def upload_handler(route):
            fulfill(route, {
                "projectId": PROJECT_ID,
                "versionId": VERSION_ID,
                "fileCount": 1,
                "profiling": {
                    "profileMode": "full",
                    "issueCount": 0,
                    "relationshipCount": 1,
                    "primaryKeyCandidateCount": 1,
                },
            })

        page.route("**/api/uploads/validate", upload_handler)
        page.route(
            f"**/api/projects/{PROJECT_ID}/versions/{VERSION_ID}/tables",
            lambda route: fulfill(route, {"tables": tables}),
        )
        page.route(
            f"**/api/projects/{PROJECT_ID}/versions/{VERSION_ID}/issues**",
            lambda route: fulfill(route, {
                "issues": [],
                "totalCountAll": 0,
                "severityCounts": {"critical": 0, "high": 0, "medium": 0, "low": 0},
            }),
        )
        page.route(
            f"**/api/projects/{PROJECT_ID}/versions/{VERSION_ID}/quality-score",
            lambda route: fulfill(route, {"score": {
                "overallScore": 96,
                "completeness": 100,
                "uniqueness": 100,
                "validity": 95,
                "consistency": 95,
                "referentialIntegrity": 90,
            }}),
        )
        page.route(
            f"**/api/projects/{PROJECT_ID}/versions/{VERSION_ID}/relationships",
            lambda route: fulfill(route, relationship_payload()),
        )

        def update_relationship(route):
            payload = route.request.post_data_json
            review_state["status"] = payload["status"]
            review_state["updates"] += 1
            fulfill(route, {"ok": True})

        page.route(
            f"**/api/projects/{PROJECT_ID}/versions/{VERSION_ID}/relationships/relationship-e2e/status",
            update_relationship,
        )

        def rebuild_relationships(route):
            review_state["rebuilds"] += 1
            fulfill(route, {"relationshipCount": 1, "relationships": relationship_payload()["relationships"]})

        page.route(
            f"**/api/projects/{PROJECT_ID}/versions/{VERSION_ID}/relationships/recompute",
            rebuild_relationships,
        )
        page.route(
            f"**/api/projects/{PROJECT_ID}/ai/sessions",
            lambda route: fulfill(route, {"sessions": []}),
        )
        page.route(
            f"**/api/projects/{PROJECT_ID}/ai/chat/stream",
            lambda route: route.fulfill(
                status=200,
                content_type="text/event-stream",
                body=(
                    'data: {"type":"meta","sessionId":"session-e2e","sources":[]}\\n\\n'
                    'data: {"type":"delta","text":"Hello from the DataLens test assistant."}\\n\\n'
                    'data: {"type":"done","messageId":"message-e2e"}\\n\\n'
                ),
            ),
        )

        # Account creation and session restoration.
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

        # Upload and profile a real browser-selected CSV file.
        page.get_by_role("link", name="Upload CSVs").click()
        page.locator("input[type='file']").first.set_input_files({
            "name": "customers.csv",
            "mimeType": "text/csv",
            "buffer": b"id,email\\n1,ada@example.test\\n2,grace@example.test\\n",
        })
        page.locator(".profile-mode-option").nth(1).click()
        assert page.locator(".profile-mode-option").nth(1).get_attribute("aria-pressed") == "true"
        page.get_by_role("button", name="Start profiling").click()
        page.get_by_role("heading", name="Profiling completed").wait_for()
        page.get_by_role("button", name="Explore results").click()

        # Dashboard data is populated from the newly selected version.
        page.get_by_role("link", name="Overview").click()
        page.get_by_role("heading", name="Good morning").wait_for()
        assert page.get_by_text("96.0", exact=True).count() > 0

        # Confirm a relationship, refresh it, and verify the reviewed state
        # remains visible after the frontend reloads the API response.
        page.get_by_role("link", name="Relationships").click()
        page.get_by_role("button", name="Confirm relationship").wait_for()
        page.get_by_role("button", name="Confirm relationship").click()
        page.get_by_text("Relationship confirmed and saved.").wait_for()
        assert review_state["updates"] == 1
        page.get_by_role("button", name="Refresh").click()
        page.get_by_text("Confirmed", exact=True).wait_for()
        assert page.get_by_role("button", name="Confirm relationship").count() == 0
        page.get_by_role("button", name="Rebuild from saved CSVs").click()
        page.get_by_text("Relationship rebuild completed:", exact=False).wait_for()
        assert review_state["rebuilds"] == 1
        assert page.get_by_role("button", name="Confirm relationship").count() == 0

        # Stream a response through the AI workspace UI.
        page.get_by_role("link", name="AI workspace").click()
        page.get_by_label("Message DataLens").fill("Summarize the dataset")
        page.get_by_role("button", name="Send message").click()
        page.get_by_text("Hello from the DataLens test assistant.", exact=True).wait_for()

        # Theme interaction and logout.
        page.get_by_role("button", name="Switch to dark mode").click()
        assert page.locator("html").get_attribute("data-theme") == "dark"
        page.get_by_role("button", name="Sign out Browser Test").click()
        page.get_by_role("heading", name="Sign in to your workspace").wait_for()

        browser.close()
        print(
            "PASS: browser signup, CSV upload, profiling result, dashboard, "
            "relationship review/refresh/rebuild, AI stream, theme, and logout"
        )


if __name__ == "__main__":
    main()
