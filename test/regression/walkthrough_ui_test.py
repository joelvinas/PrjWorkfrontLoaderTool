"""The whole flow clicked through in a real browser against the mocks: every page loads without a script error or a failed request, and a program load and a project load
with a relationship file succeed. Optional: skipped when Playwright or its browser is not installed. Set UI_SHOTS to a folder to keep a screenshot of each page."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import flows

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("SKIP Playwright is not installed")
    sys.exit(0)

SHOTS = os.environ.get("UI_SHOTS")
PAGES = ["/setup", "/portfolio", "/source", "/custom-forms", "/definition", "/field-mapping", "/calculated-fields", "/options-mapping", "/field-validation", "/load", "/crosswalk",
         "/crosswalk/purge", "/reconciliation", "/log"]
errors = []


pending = set()


def watch(page):
    page.on("request", lambda r: pending.add(r))
    page.on("requestfinished", lambda r: pending.discard(r))
    page.on("requestfailed", lambda r: pending.discard(r))
    page.on("pageerror", lambda e: errors.append("script error on %s: %s" % (page.url, e)))
    page.on("console", lambda m: errors.append("console on %s: %s" % (page.url, m.text)) if m.type == "error" else None)
    page.on("response", lambda r: errors.append("%d from %s" % (r.status, r.url)) if r.status >= 400 else None)


def settle(page):
    """Wait until no request is in flight for a moment (the page may start the next one only when the last has answered)."""
    page.wait_for_load_state("load")
    quiet = 0
    for _ in range(600):
        page.wait_for_timeout(50)
        quiet = 0 if pending else quiet + 1
        if quiet >= 6:
            return


def go(page, path):
    page.goto(t.APP + path)
    settle(page)


def shot(page, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=True)


def banner(page):
    n = page.locator("#globalError")
    return "" if n.is_hidden() else n.inner_text()


def clean(page, label):
    """One check: the step left no error on the page, in the console or in a request."""
    found = ([banner(page)] if banner(page) else []) + errors[:4]
    t.check(label, not found, found)
    errors.clear()


def click(page, selector):
    page.click(selector)
    settle(page)


def pick(page, label, text):
    """Choose from a type-ahead."""
    box = page.get_by_role("combobox", name=label, exact=True)
    box.click()
    box.fill(text)
    page.locator(".combo-menu:visible li[data-n]").filter(has_text=text).first.dispatch_event("mousedown")
    settle(page)


def confirm(page, button, typed=None):
    if typed is not None:
        page.locator(".dialog input").fill(str(typed))
    page.locator(".dialog button", has_text=button).first.click()
    settle(page)


def add_source(page, table_id):
    go(page, "/source")
    page.locator("#files tr", has_text="airtable_data.json").locator("button", has_text="Choose").click()
    settle(page)
    page.check("input[name=origin][value=airtable]")
    page.fill("#airtablePath", flows.data_path("airtable_schema.json"))
    click(page, "#btnTables")
    page.select_option("#schemaTable", table_id)
    page.select_option("#dataTable", table_id)
    click(page, "#btnLoad")


def define(page, name, code, source_label, forms, parent=None, relationship=None):
    go(page, "/definition")
    click(page, "#btnNew")
    page.fill("#name", name)
    page.select_option("#objCode", code)
    settle(page)
    value = page.eval_on_selector("#source", "(s, w) => Array.from(s.options).find((o) => o.text.includes(w)).value", source_label)
    page.select_option("#source", value)
    for f in forms:
        page.fill("#newCategory", flows.FORM[f])
        click(page, "#btnAddCategory")
    if parent:
        page.fill("#parentId", parent)
    if relationship:
        page.check("input[name=mode][value=file]")
        page.fill("#relPath", relationship)
        click(page, "#btnCheckRel")
    click(page, "#btnSave")


def validate(page):
    go(page, "/field-validation")
    click(page, "#btnRun")


def acknowledge(page):
    box = page.locator("#summary input[type=checkbox]")
    if box.count():
        box.first.check()
    else:
        page.locator("#summary button", has_text="cknowledge").first.click()
    settle(page)


def load(page, count):
    page.eval_on_selector("#runMsg", "(m) => { m.textContent = ''; }")        # the earlier run's message must not satisfy the wait below
    page.check("input[name=count][value='%s']" % count)
    click(page, "#btnStart")
    page.locator(".dialog button.primary").click()
    page.wait_for_function("() => /finished|stopped|failed|cancelled/.test(document.getElementById('runMsg').textContent)", timeout=60000)
    settle(page)
    return page.inner_text("#runMsg")


with sync_playwright() as p:
    try:
        browser = p.chromium.launch()
    except Exception as e:                       # the browser itself is not installed
        print("SKIP the Playwright browser is not installed (%s)" % type(e).__name__)
        sys.exit(0)
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    watch(page)

    for path in PAGES:
        go(page, path)
        clean(page, "an empty tool shows %s without an error" % path)

    go(page, "/portfolio")
    click(page, "#btnPortfolios")
    clean(page, "portfolios refresh")
    portfolio = t.ok_get("/api/portfolio")["portfolios"]["items"][0]["obj_id"]

    add_source(page, flows.P_TABLE)
    clean(page, "the program source loads")
    add_source(page, flows.J_TABLE)
    clean(page, "the project source loads")

    go(page, "/custom-forms")
    for f in ("prg", "fund"):
        page.fill("#categoryId", flows.FORM[f])
        click(page, "#btnAdd")
    clean(page, "custom forms are added")

    define(page, "Programs", "PRGM", "Programs", ("prg", "fund"), parent=portfolio)
    t.check("the program definition saves", page.inner_text("#saveMsg") == "Saved.", [page.inner_text("#saveMsg"), page.inner_text("#state")])
    clean(page, "with no error on the definition page")

    go(page, "/field-mapping")
    click(page, "#btnSuggest")
    pick(page, "Target field for Program Name", "name")
    if page.get_by_role("combobox", name="Target field for Region", exact=True).input_value() != "DE:Region":
        pick(page, "Target field for Region", "DE:Region")
    click(page, "#btnApply")
    if page.locator(".dialog").count():
        page.locator(".dialog button.danger, .dialog button.primary").first.click()
        settle(page)
    t.check("the mapping applies", page.inner_text("#applyMsg").startswith("Applied"), page.inner_text("#applyMsg"))
    shot(page, "field-mapping")
    clean(page, "with no error on the mapping page")

    go(page, "/calculated-fields")
    click(page, "#btnReport")
    shot(page, "calculated-fields")
    clean(page, "the calculated fields report is made")

    validate(page)
    red = page.locator("#grid tr.red").count()
    t.check("the first validation shows the unresolved region", red >= 1, page.inner_text("#summary"))
    shot(page, "validation-red")
    clean(page, "validation runs")

    go(page, "/options-mapping")
    shot(page, "options-before")
    for box in page.locator("#fields input[aria-label^='Destination option for']").all():
        label = box.get_attribute("aria-label")
        if box.input_value() in ("", "(not mapped)"):
            pick(page, label, "North")
    if page.is_enabled("#btnApply"):
        click(page, "#btnApply")
    shot(page, "options-after")
    clean(page, "option values are mapped and applied")

    validate(page)
    t.check("then no field is red", page.locator("#grid tr.red").count() == 0, page.inner_text("#grid")[:600])
    acknowledge(page)
    shot(page, "validation")
    clean(page, "the warnings are acknowledged")

    go(page, "/load")
    t.check("the load can start", page.is_enabled("#btnStart"), page.inner_text("#checks"))
    click(page, "#btnPreview")
    ended = load(page, "1")
    t.check("one record loads", "finished" in ended, [ended, page.inner_text("#current")[:400]])
    ended = load(page, "all")
    t.check("then all the others", "finished" in ended and len(t.ok_get("/api/crosswalk")["rows"]) == 5, [ended, page.inner_text("#current")[:600]])
    click(page, "#btnPackage")
    shot(page, "load")
    clean(page, "the load page works through")

    define(page, "Projects", "PROJ", "Projects", (), relationship=flows.data_path("parent_mapping_projects.csv"))
    t.check("the project definition saves with a relationship file", page.inner_text("#saveMsg") == "Saved.", [page.inner_text("#saveMsg"), page.inner_text("#relResult")])
    go(page, "/field-mapping")
    pick(page, "Target field for Project Name", "name")
    click(page, "#btnApply")
    validate(page)
    acknowledge(page)
    go(page, "/load")
    ended = load(page, "all")
    t.check("the projects load under their programs", "finished" in ended and len(t.ok_get("/api/crosswalk?obj_code=PROJ")["rows"]) == 12, [ended, page.inner_text("#current")[:600]])
    clean(page, "with no error")

    go(page, "/crosswalk")
    click(page, "#btnDownload")
    path = t.ok_post("/api/crosswalk/download", {})["path"]
    page.set_input_files("#file", path)
    click(page, "#btnPreview")
    t.check("a downloaded crosswalk previews as unchanged", "Already present: 17" in page.inner_text("#diff"), page.inner_text("#diff")[:300])
    page.check("#editing")
    settle(page)
    t.check("editing shows the row actions", page.locator("#grid button", has_text="Mark blocked").count() > 0)
    page.uncheck("#editing")
    settle(page)
    shot(page, "crosswalk")
    clean(page, "the crosswalk page works through")

    go(page, "/crosswalk/purge?selection=1&obj_code=PROJ")
    page.check("#includeLoaded")
    click(page, "#btnDry")
    click(page, "#btnPurge")
    confirm(page, "Cancel")
    t.check("cancelling the first gate changes nothing", page.inner_text("#msg") == "Nothing was changed.")
    click(page, "#btnPurge")
    confirm(page, "Continue")
    t.check("the second gate waits for the number", page.locator(".dialog button.danger").is_disabled())
    shot(page, "purge-gate")
    confirm(page, "Purge 12 records", typed=12)
    t.check("the typed number purges", "Purged 12" in page.inner_text("#msg") and len(t.ok_get("/api/crosswalk")["rows"]) == 5, page.inner_text("#msg"))
    click(page, "#btnUndo")
    confirm(page, "Restore")
    t.check("and it can be undone", len(t.ok_get("/api/crosswalk")["rows"]) == 17)
    clean(page, "with no error on the purge page")

    go(page, "/reconciliation")
    click(page, "#btnList")
    t.check("the reconciliation list shows the loaded objects", "In the crosswalk: 12" in page.inner_text("#result"), page.inner_text("#result")[:300])
    shot(page, "reconciliation")
    clean(page, "with no error")

    for path in PAGES:
        go(page, path)
        shot(page, "page" + path.replace("/", "-"))
        clean(page, "with data, %s loads without an error" % path)
    narrow = browser.new_page(viewport={"width": 800, "height": 900})
    watch(narrow)
    wide = []
    for path in PAGES:
        go(narrow, path)
        if narrow.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 2"):
            wide.append(path)
    t.check("no page spills sideways in a narrow window", not wide, wide)
    errors.clear()
    browser.close()
t.finish()
