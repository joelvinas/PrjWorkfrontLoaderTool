"use strict";
let state = null, definitionId = null, shownRun = null, timer = null;
const COLOR = { created: "green", partial: "yellow", failed: "red", blocked: "red", pending: "blue" };
const onPage = (p) => !PAGES_AVAILABLE || PAGES_AVAILABLE.includes(p);

function drawChecks() {
  fill($("checks"), el("ul", { class: "checks" }, state.checks.map((c) => el("li", { class: c.ok ? "ok" : "bad" }, tag(c.warn ? "note" : c.ok ? "ok" : "stop", c.warn ? "yellow" : c.ok ? "green" : "red"), " " + c.message + " ", c.href ? el("a", { href: c.href, text: c.warn ? "Look" : "Fix it" }) : null))));
  fill($("numbers"), state.waiting === undefined ? null : [tag("records in the file: " + num(state.total)), tag("selected: " + num(state.selected)), tag("already in the crosswalk: " + num(state.in_crosswalk), "green"),
    tag("waiting: " + num(state.waiting), "blue"), tag("crosswalk table: " + state.source_table)]);
  fill($("plan"), el("ol", {}, state.plan.map((s) => el("li", { text: s }))));
  const running = !!state.active_run;
  $("btnStart").disabled = !state.ready || !state.waiting || running;
  $("btnCancel").hidden = !running;
}
function runLine(r) {
  return el("tr", {}, tdn(r.run_id), td(when(r.started_at)), td(r.requested), td(tag(r.status, r.status === "finished" ? "green" : r.status === "running" ? "blue" : "yellow"), r.stop_reason ? el("span", { class: "sub", text: r.stop_reason }) : null),
    tdn(r.rows_created), tdn(r.rows_amber), tdn(r.rows_failed), tdn(r.rows_blocked), td(button("Show", (ev) => act(ev.target, () => showRun(r.run_id)), "small"), " ", onPage("/crosswalk") ? el("a", { href: "/crosswalk?run_id=" + r.run_id, text: "Crosswalk" }) : null));
}
function drawRuns() {
  fill($("runs"), table([{ text: "Run", num: true }, "Started", "Asked for", "Status", { text: "Green", num: true }, { text: "Amber", num: true }, { text: "Red", num: true }, { text: "Blocked", num: true }, ""], state.runs.map(runLine), { empty: "No run yet.", label: "Runs" }));
}
async function showRun(id) {
  const d = await get("/api/load/run?" + qs({ run_id: id }));
  shownRun = id;
  const r = d.run;
  fill($("current"), el("h4", { text: "Run " + r.run_id + " to " + r.environment }),
    el("div", { class: "row" }, tag(r.status, r.status === "finished" ? "green" : r.status === "running" ? "blue" : "yellow"), tag("asked: " + r.rows_selected), tag("green: " + r.rows_created, "green"),
      tag("amber: " + r.rows_amber, r.rows_amber ? "yellow" : null), tag("red: " + r.rows_failed, r.rows_failed ? "red" : null), tag("blocked: " + r.rows_blocked, r.rows_blocked ? "red" : null), tag("skipped: " + r.rows_skipped)),
    r.stop_reason ? note("warn", r.stop_reason) : null,
    table([{ text: "#", num: true }, "Source key", "Status", "Workfront ID", "Error", "Failed fields"], d.rows.map((x) => el("tr", { class: x.status === "created" ? "green" : x.status === "partial" ? "yellow" : x.status === "pending" ? null : "red" },
      tdn(x.position), td(el("code", { text: x.source_key })), td(tag(d.words[x.status] || x.status, COLOR[x.status])), td(x.obj_id ? el("code", { text: x.obj_id }) : ""), td(x.error_text || ""), td(x.failed_fields || ""))), { empty: "No record yet.", label: "Rows of the run" }),
    el("p", {}, el("a", { href: "/log", text: "API call log" })));
  return r;
}
async function refresh() {
  state = await get("/api/load/state?" + qs({ definition_id: definitionId }));
  blockers($("blockers"), state.definition.problems);
  drawChecks(); drawRuns();
  const links = [["/crosswalk", "Crosswalk"], ["/reconciliation", "Reconciliation list"], ["/field-validation", "Validation"]].filter(([p]) => onPage(p));
  fill($("next"), links.map(([p, text]) => el("a", { class: "btn", href: p + "?definition=" + definitionId, text })));
}
function poll(id) {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    try {
      const r = await showRun(id);
      if (r.status === "running") { poll(id); return; }
      setMsg("runMsg", "Run " + id + " " + r.status + ".", r.status === "finished" ? "ok" : "warn");
      await refresh();
    } catch (e) { showError(e); }
  }, 600);
}
async function start() {
  const choice = document.querySelector("input[name=count]:checked").value;
  const count = choice === "other" ? Number($("other").value) : choice === "all" ? "all" : Number(choice);
  const n = count === "all" ? state.waiting : Math.min(count, state.waiting);
  const body = el("div", {}, el("p", {}, "This creates up to ", el("b", { text: num(n) + " " + state.definition.obj_code }), " object(s) in ", el("b", { text: state.environment }), ". The tool cannot delete them afterwards."));
  if (!(await dialog({ title: "Start the load?", body, confirm: "Load " + num(n), typed: state.production ? state.environment : undefined, prod: state.production }))) return;
  clear($("preview"));                       // it showed what was next before this run
  const d = await post("/api/load/start", { definition_id: definitionId, count, stop_on_failed_record: $("stopRecord").checked, stop_on_failed_field: $("stopField").checked, confirm_host: state.production ? state.environment : undefined });
  setMsg("runMsg", "Run " + d.run_id + " started.");
  $("btnStart").disabled = true; $("btnCancel").hidden = false; shownRun = d.run_id; state.active_run = d.run_id;
  poll(d.run_id);
}
async function preview() {
  const d = await post("/api/load/preview", { definition_id: definitionId });
  if (!d.record) { fill($("preview"), note("info", "No record is waiting.")); return; }
  const block = (title, obj) => (obj && Object.keys(obj).length ? el("div", {}, el("p", { text: title }), el("pre", { text: JSON.stringify(obj, null, 2) })) : null);
  fill($("preview"), el("p", {}, "Next record: ", el("code", { text: d.record }), " (on screen only)"), d.problems.length ? note("err", "It would not be sent: " + d.problems.join("; ")) : null,
    block("1. Create", d.create), d.forms ? el("div", {}, el("p", { text: "2. assignCategories, the full list in sequence" }), el("pre", { text: d.forms.join("\n") })) : null,
    block((d.forms ? "3" : "2") + ". Custom field values", d.values));
}
async function load(id) {
  definitionId = id; clearTimeout(timer); clear($("current")); clear($("preview")); setMsg("runMsg", ""); shownRun = null;
  await refresh();
  if (state.active_run && state.runs.some((r) => r.run_id === state.active_run)) { await showRun(state.active_run); poll(state.active_run); }
  else if (state.runs.length) await showRun(state.runs[0].run_id);
}

initPage(async () => {
  $("btnStart").addEventListener("click", () => act(null, start));
  $("btnCancel").addEventListener("click", (ev) => act(ev.target, async () => { await post("/api/load/cancel", { run_id: state.active_run }); setMsg("runMsg", "Cancelling after the record in flight...", "warn"); }));
  $("btnPreview").addEventListener("click", (ev) => act(ev.target, preview));
  $("btnPackage").addEventListener("click", (ev) => act(ev.target, async () => offerFile("packageMsg", await post("/api/deliverables", { definition_id: definitionId }))));
  $("btnRecheck").addEventListener("click", (ev) => act(ev.target, refresh));
  await definitionPicker($("picker"), load);
});
