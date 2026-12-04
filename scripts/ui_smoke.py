"""Browser check of the web UI (Task 6): every view, as a viewer and as an admin, in headless Chromium.

Needs the running system (`docker compose up -d`) with crawled data. Runs in the worker image, which has
Chromium, on the Compose network:

    docker run --rm --network recipeai_default -v "$PWD/docs/images":/out -v "$PWD/scripts":/scripts:ro \
        recipeai-worker python /scripts/ui_smoke.py

Saves a screenshot of each view in docs/images/ (ui-*.png). Passwords: ADMIN_PASSWORD / VIEWER_PASSWORD
(default admin / viewer). Note: it starts an incremental crawl of the local `editable` site.
"""

import os
import re

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("UI_URL", "http://ui")
OUT = os.environ.get("OUT_DIR", "/out")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin")
VIEWER_PASSWORD = os.environ.get("VIEWER_PASSWORD", "viewer")
errors = []

def login(page, user, pw):
    page.goto(BASE + "/")
    expect(page).to_have_url(re.compile("/login"))
    page.get_by_label("Username").fill(user)
    page.get_by_label("Password").fill(pw)
    page.get_by_role("button", name="Log in").click()
    expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()

with sync_playwright() as p:
    b = p.chromium.launch()
    # ---- wrong password
    page = b.new_page(viewport={"width": 1366, "height": 900})
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(BASE + "/login")
    page.get_by_label("Username").fill("viewer")
    page.get_by_label("Password").fill("not-the-password")
    page.get_by_role("button", name="Log in").click()
    expect(page.get_by_text("wrong username or password")).to_be_visible()
    print("wrong password refused")

    # ---- viewer
    login(page, "viewer", VIEWER_PASSWORD)
    expect(page.get_by_text("Active workers")).to_be_visible()
    start_form = page.get_by_role("heading", name=re.compile("Start a crawl"))
    assert start_form.count() == 0, "viewer sees admin form"
    assert page.get_by_role("heading", name=re.compile("Failed jobs")).count() == 0
    page.wait_for_timeout(1500)
    page.screenshot(path=f"{OUT}/ui-dashboard-viewer.png", full_page=True)
    print("viewer dashboard ok, no admin controls")

    page.get_by_role("link", name="Search").click()
    page.get_by_placeholder(re.compile("chickpea")).fill("chickpea lemon")
    page.get_by_role("button", name="Search").click()
    expect(page.get_by_text(re.compile(r"\d+ results? for"))).to_be_visible()
    n_all = page.locator(".results > li").count()
    page.get_by_label("Site").select_option("eatfresh")
    expect(page.get_by_text(re.compile(r"results? for chickpea lemon on eatfresh"))).to_be_visible()
    marks = page.locator(".results mark").count()
    print("search results on page:", n_all, "| eatfresh marks:", marks, "| url:", page.url)
    page.screenshot(path=f"{OUT}/ui-search.png", full_page=True)
    page.locator(".results .title").first.click()
    expect(page.get_by_role("heading", name="Version history")).to_be_visible()
    expect(page.get_by_text("Recipe fields")).to_be_visible()
    page.screenshot(path=f"{OUT}/ui-document.png", full_page=True)
    print("document page:", page.locator("h1").inner_text())

    page.get_by_role("link", name="Documents").click()
    page.get_by_label("Versions").select_option("2")
    page.get_by_role("link", name="Hummus").first.click()
    expect(page.get_by_role("heading", name="Version history")).to_be_visible()
    rows = page.locator("aside table tbody tr").count()
    page.get_by_role("link", name="v1").click()
    expect(page.get_by_text("This is an older version")).to_be_visible()
    page.get_by_role("button", name=re.compile("Show raw HTML")).click()
    expect(page.locator("pre.raw")).to_be_visible()
    page.screenshot(path=f"{OUT}/ui-version-history.png", full_page=True)
    print("hummus versions:", rows, "| old version notice + raw HTML ok")
    page.get_by_role("button", name="Log out").click()
    expect(page).to_have_url(re.compile("/login"))

    # ---- admin
    login(page, "admin", ADMIN_PASSWORD)
    expect(page.get_by_role("heading", name=re.compile("Start a crawl"))).to_be_visible()
    expect(page.get_by_role("heading", name=re.compile("Failed jobs"))).to_be_visible()
    page.get_by_label("Site").select_option("editable")
    page.get_by_label("Mode").select_option("incremental")
    page.get_by_role("button", name="Start crawl").click()
    expect(page.get_by_text(re.compile("Started crawl"))).to_be_visible()
    expect(page.locator("tr.selected .badge.status-finished")).to_be_visible(timeout=20000)   # live update
    retry_buttons = page.get_by_role("button", name="Retry").count()
    page.screenshot(path=f"{OUT}/ui-dashboard-admin.png", full_page=True)
    print("admin started a crawl, it finished live; retry buttons:", retry_buttons)
    b.close()
# the only expected console error is the refused login (401) at the start
print("console errors:", errors)
