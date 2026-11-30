"""Headless Chromium checks for the live Step 4 reviewer dashboard.

The stale-proposal mutation is a CI-only test control against the disposable
local billing_demo database. Approval requests and UI refreshes still pass
through the real FastAPI service and PostgreSQL database.
"""

import asyncio
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import asyncpg
from playwright.sync_api import sync_playwright


API_BASE_URL = os.environ.get("API_BASE_URL", "http://127.0.0.1:8000")
DASHBOARD_URL = os.environ.get(
    "DASHBOARD_URL", "http://127.0.0.1:4173/prototype/"
)
DATABASE_URL = os.environ["DATABASE_URL"]
IMPORTER_TOKEN = "synthetic-importer-token"
REVIEWER_TOKEN = "synthetic-reviewer-token"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_DATABASE_WORKER = ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="step4-asyncpg",
)


def run_database(coroutine):
    """Run an asyncpg helper off Playwright's event-loop thread."""
    return _DATABASE_WORKER.submit(asyncio.run, coroutine).result()


def log_evidence(label, evidence):
    print(f"{label} {json.dumps(evidence, sort_keys=True)}", flush=True)


def is_decision_response(response):
    return (
        response.request.method == "POST"
        and urlsplit(response.url).path.endswith("/decisions")
    )


def browser_page(browser):
    context = browser.new_context(
        viewport={"width": 1280, "height": 900},
        service_workers="block",
    )
    page = context.new_page()
    blocked_external = []

    def local_only(route):
        host = urlsplit(route.request.url).hostname
        if host in LOCAL_HOSTS:
            route.continue_()
        else:
            blocked_external.append(route.request.url)
            print(
                "BLOCKED_NONLOCAL_BROWSER_REQUEST "
                + json.dumps(
                    {
                        "method": route.request.method,
                        "url": route.request.url,
                    },
                    sort_keys=True,
                ),
                flush=True,
            )
            route.abort("blockedbyclient")

    page.route("**/*", local_only)
    return context, page, blocked_external


async def _database_counts():
    conn = await asyncpg.connect(DATABASE_URL)
    try:
        row = await conn.fetchrow(
            """SELECT
                (SELECT count(*)::int FROM approval_records) AS decisions,
                (SELECT count(*)::int FROM approved_adjustments) AS adjustments"""
        )
        return {"decisions": row["decisions"], "adjustments": row["adjustments"]}
    finally:
        await conn.close()


def database_counts():
    return run_database(_database_counts())


async def _proposal_status(proposal_id):
    conn = await asyncpg.connect(DATABASE_URL)
    try:
        return await conn.fetchval(
            "SELECT status FROM adjustment_proposals WHERE proposal_id=$1",
            proposal_id,
        )
    finally:
        await conn.close()


def proposal_status(proposal_id):
    return run_database(_proposal_status(proposal_id))


async def _approved_adjustment(proposal_id):
    conn = await asyncpg.connect(DATABASE_URL)
    try:
        return await conn.fetchrow(
            "SELECT adjustment_id, amount_minor FROM approved_adjustments WHERE proposal_id=$1",
            proposal_id,
        )
    finally:
        await conn.close()


def approved_adjustment(proposal_id):
    return run_database(_approved_adjustment(proposal_id))


async def _change_proposal_hash(proposal_id, displayed_hash):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("The stale-proposal control is restricted to GitHub Actions")
    if os.environ.get("STEP4_TEST_CONTROL_ENABLED") != "1":
        raise RuntimeError("STEP4_TEST_CONTROL_ENABLED must be 1")
    parsed = urlsplit(DATABASE_URL)
    if parsed.hostname not in LOCAL_HOSTS or parsed.path.lstrip("/") != "billing_demo":
        raise RuntimeError("The stale-proposal control requires the local billing_demo database")

    refreshed_hash = f"step4-stale-{uuid.uuid4().hex}"
    conn = await asyncpg.connect(DATABASE_URL)
    try:
        row = await conn.fetchrow(
            """UPDATE adjustment_proposals
               SET proposal_hash=$1
               WHERE proposal_id=$2 AND status='proposed' AND proposal_hash=$3
               RETURNING proposal_hash""",
            refreshed_hash,
            proposal_id,
            displayed_hash,
        )
        if row is None:
            raise AssertionError(
                "CI stale-proposal control did not find the displayed pending proposal"
            )
        return row["proposal_hash"]
    finally:
        await conn.close()


def change_proposal_hash(proposal_id, displayed_hash):
    return run_database(_change_proposal_hash(proposal_id, displayed_hash))


def connect_and_open_proposal(page, token):
    page.goto(DASHBOARD_URL, wait_until="domcontentloaded")
    sample_workspace = page.locator("[data-action='enter-demo']")
    sample_workspace.wait_for(state="visible", timeout=15000)
    sample_workspace.click()
    page.locator("#connection-button").wait_for(state="visible", timeout=10000)
    page.locator("#connection-button").click()
    page.locator("#api-url").fill(API_BASE_URL)
    page.locator("#api-token").fill(token)
    page.locator("#connection-form button[type='submit']").click()
    invoice_button = page.locator(".nav-item[data-screen='invoice']")
    invoice_button.click(timeout=15000)
    finding_button = page.locator(".row-link[data-screen='finding']")
    finding_button.wait_for(state="visible", timeout=15000)
    finding_button.click()

    preview_button = page.locator("[data-action='preview']")
    preview_button.wait_for(state="visible", timeout=10000)
    with page.expect_response(
        lambda response: (
            response.request.method == "POST"
            and "/proposals" in urlsplit(response.url).path
        ),
        timeout=15000,
    ) as proposal_info:
        preview_button.click()
    proposal_response = proposal_info.value
    proposal_payload = proposal_response.json()
    if proposal_response.status != 200:
        raise AssertionError(
            f"Proposal preview returned HTTP {proposal_response.status}: {proposal_payload}"
        )
    if proposal_payload.get("status") != "proposed":
        raise AssertionError(f"Expected a pending proposal: {proposal_payload}")
    approve_button = page.locator("[data-action='approve']")
    approve_button.wait_for(state="visible", timeout=10000)
    return proposal_payload


def reconnect_with_token(page, token):
    page.locator("#connection-button").click()
    page.locator("#api-url").fill(API_BASE_URL)
    page.locator("#api-token").fill(token)
    page.locator("#connection-form button[type='submit']").click()
    page.locator(".nav-item[data-screen='invoice']").click(timeout=15000)
    finding_button = page.locator(".row-link[data-screen='finding']")
    finding_button.wait_for(state="visible", timeout=15000)
    finding_button.click()
    page.locator(".nav-item[data-screen='review']").click()


def displayed_proposal_hash(page):
    row = page.locator(".trace-row").filter(has_text="Proposal hash")
    return row.locator("strong").inner_text().strip()


def check_importer_approval(browser):
    context, page, blocked_external = browser_page(browser)
    try:
        proposal = connect_and_open_proposal(page, IMPORTER_TOKEN)
        proposal_id = proposal["proposal_id"]
        before = database_counts()
        if before != {"decisions": 0, "adjustments": 0}:
            raise AssertionError(f"Unexpected pre-approval ledger counts: {before}")

        with page.expect_response(is_decision_response, timeout=15000) as response_info:
            page.locator("[data-action='approve']").click()
        response = response_info.value
        payload = response.json()
        try:
            page.locator("[role='alert']").filter(
                has_text="reviewer role required"
            ).wait_for(state="visible", timeout=10000)
        except Exception:
            pass
        alerts = page.locator("[role='alert']").all_inner_texts()
        after = database_counts()
        status = proposal_status(proposal_id)
        log_evidence(
            "IMPORTER_APPROVAL",
            {
                "http_status": response.status,
                "api_code": payload.get("code"),
                "api_message": payload.get("message"),
                "ui_alerts": alerts,
                "proposal_status": status,
                "decision_count_before": before["decisions"],
                "decision_count_after": after["decisions"],
                "adjustment_count_before": before["adjustments"],
                "adjustment_count_after": after["adjustments"],
            },
        )
        if response.status != 403 or payload.get("code") != "forbidden":
            raise AssertionError(
                f"Importer approval must return HTTP 403 forbidden: {response.status}, {payload}"
            )
        if not any("reviewer role required" in text.lower() for text in alerts):
            raise AssertionError(f"Reviewer-required UI message missing: {alerts}")
        if before != after:
            raise AssertionError(f"Importer denial changed the ledger: {before} -> {after}")
        if status != "proposed":
            raise AssertionError(f"Importer denial changed proposal status to {status!r}")
        if blocked_external:
            raise AssertionError(f"Blocked non-local browser requests: {blocked_external}")
    finally:
        context.close()


def check_stale_proposal_recovery(browser):
    context, page, blocked_external = browser_page(browser)
    try:
        proposal = connect_and_open_proposal(page, IMPORTER_TOKEN)
        proposal_id = proposal["proposal_id"]
        reconnect_with_token(page, REVIEWER_TOKEN)
        displayed_hash = displayed_proposal_hash(page)
        if not displayed_hash:
            raise AssertionError("The dashboard did not display a proposal hash")

        refreshed_hash = change_proposal_hash(proposal_id, displayed_hash)
        requests = []

        def record_decision_request(request):
            if (
                request.method == "POST"
                and urlsplit(request.url).path.endswith("/decisions")
            ):
                requests.append(json.loads(request.post_data or "{}"))

        page.on("request", record_decision_request)
        before = database_counts()

        with page.expect_response(is_decision_response, timeout=15000) as first_info:
            page.locator("[data-action='approve']").click()
        first_response = first_info.value
        first_payload = first_response.json()
        try:
            stale_alert = page.locator("[role='alert']").filter(
                has_text="stale_proposal"
            )
            stale_alert.wait_for(state="visible", timeout=10000)
            stale_message = stale_alert.inner_text()
        except Exception:
            stale_message = "<missing stale proposal alert>"

        refreshed_displayed_hash = displayed_proposal_hash(page)
        after_conflict = database_counts()
        approve_button = page.locator("[data-action='approve']")
        approve_enabled = approve_button.is_enabled()
        page.wait_for_timeout(250)
        request_count_before_second_click = len(requests)

        log_evidence(
            "STALE_PROPOSAL_FIRST_CLICK",
            {
                "http_status": first_response.status,
                "api_code": first_payload.get("code"),
                "api_message": first_payload.get("message"),
                "ui_message": stale_message,
                "displayed_hash_before_change": displayed_hash,
                "test_control_hash_after_change": refreshed_hash,
                "displayed_hash_after_refresh": refreshed_displayed_hash,
                "decision_request_count_before_second_click": request_count_before_second_click,
                "approve_button_enabled_for_reconfirmation": approve_enabled,
                "decision_count_before": before["decisions"],
                "decision_count_after_conflict": after_conflict["decisions"],
                "adjustment_count_before": before["adjustments"],
                "adjustment_count_after_conflict": after_conflict["adjustments"],
            },
        )

        if first_response.status != 409 or first_payload.get("code") != "stale_proposal":
            raise AssertionError(
                f"First reviewer approval must return HTTP 409 stale_proposal: "
                f"{first_response.status}, {first_payload}"
            )
        if "refreshed from the server" not in stale_message.lower():
            raise AssertionError(f"Stale-proposal refresh message missing: {stale_message}")
        if refreshed_displayed_hash != refreshed_hash:
            raise AssertionError(
                "Dashboard did not render the refreshed proposal hash: "
                f"expected {refreshed_hash}, got {refreshed_displayed_hash}"
            )
        if len(requests) != 1 or request_count_before_second_click != 1:
            raise AssertionError(
                "Dashboard submitted a decision without the second reviewer click: "
                f"{requests}"
            )
        if requests[0].get("expected_proposal_hash") != displayed_hash:
            raise AssertionError(
                "First click did not submit the originally displayed proposal hash: "
                f"{requests[0]}"
            )
        if not approve_enabled:
            raise AssertionError("Dashboard did not enable the explicit reconfirmation click")
        if before != after_conflict:
            raise AssertionError(
                f"Stale conflict changed the ledger: {before} -> {after_conflict}"
            )

        with page.expect_response(is_decision_response, timeout=15000) as second_info:
            approve_button.click()
        second_response = second_info.value
        second_payload = second_response.json()
        second_request = requests[-1]
        page.get_by_role("heading", name="Correction approved").wait_for(
            state="visible", timeout=10000
        )
        success_message = page.locator(".decision-hero h2 + p").inner_text()
        after_approval = database_counts()
        adjustment = approved_adjustment(proposal_id)

        log_evidence(
            "STALE_PROPOSAL_SECOND_CLICK",
            {
                "http_status": second_response.status,
                "api_status": second_payload.get("status"),
                "api_adjustment_id": second_payload.get("adjustment_id"),
                "ui_message": success_message,
                "submitted_proposal_hash": second_request.get("expected_proposal_hash"),
                "refreshed_proposal_hash": refreshed_hash,
                "decision_count_after": after_approval["decisions"],
                "adjustment_count_after": after_approval["adjustments"],
                "adjustment_id": adjustment["adjustment_id"] if adjustment else None,
                "adjustment_amount_minor": adjustment["amount_minor"] if adjustment else None,
            },
        )

        if second_response.status != 200 or second_payload.get("status") != "approved":
            raise AssertionError(
                f"Second reviewer click should approve the refreshed proposal: "
                f"{second_response.status}, {second_payload}"
            )
        if "committed" not in success_message.lower():
            raise AssertionError(f"Approval success UI message missing: {success_message}")
        if second_request.get("expected_proposal_hash") != refreshed_hash:
            raise AssertionError(
                "Second click did not submit the refreshed hash: "
                f"{second_request}"
            )
        if after_approval != {"decisions": 1, "adjustments": 1}:
            raise AssertionError(
                f"Expected exactly one committed decision and adjustment: {after_approval}"
            )
        if (
            not adjustment
            or adjustment["adjustment_id"] != "adj_wrong"
            or adjustment["amount_minor"] != -625
        ):
            raise AssertionError(f"Unexpected approved adjustment row: {adjustment}")
        if blocked_external:
            raise AssertionError(f"Blocked non-local browser requests: {blocked_external}")
    finally:
        context.close()


def main():
    initial_counts = database_counts()
    if initial_counts != {"decisions": 0, "adjustments": 0}:
        raise AssertionError(f"Browser checks require a fresh approval ledger: {initial_counts}")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            args=["--disable-background-networking", "--no-first-run"],
        )
        try:
            check_importer_approval(browser)
            check_stale_proposal_recovery(browser)
        finally:
            browser.close()
    print(
        "STEP4_BROWSER_VERIFICATION passed: importer 403 and reviewer stale-proposal recovery",
        flush=True,
    )


if __name__ == "__main__":
    main()
