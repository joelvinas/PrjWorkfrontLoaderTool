"use strict";
let last = null, selection = null;
const COLOR = { purge: "red", not_found: null, id_mismatch: "yellow", loaded_skipped: "yellow", rejected: "yellow" };

async function requestBody() {
  const include = { include_loaded: $("includeLoaded").checked };
  if (selection) return Object.assign({ filters: selection }, include);
  const f = await readFileInput($("file"));
  return Object.assign({ text: f.text, file_name: f.name }, include);
}
function forget() { last = null; clear($("result")); $("btnPurge").hidden = true; $("btnReport").disabled = true; setMsg("msg", ""); }
function draw(d) {
  const s = d.summary;
  const rows = d.entries.map((e) => el("tr", { class: e.outcome === "purge" ? "red" : null }, tdn(e.line), td(tag(d.words[e.outcome], COLOR[e.outcome])), td(e.source_table), td(el("code", { text: e.source_key })), td(e.obj_code),
    td(e.obj_id ? el("code", { text: e.obj_id }) : ""), td(e.origin || ""), td(e.reason), tdn(e.children || "")));
  fill($("result"),
    el("div", { class: "row" }, tag("will purge: " + num(s.n), s.n ? "red" : null), tag("not found: " + num(s.counts.not_found)), tag("obj_id differs: " + num(s.counts.id_mismatch)),
      tag("loaded, not included: " + num(s.counts.loaded_skipped)), tag("rejected: " + num(s.counts.rejected), s.counts.rejected ? "yellow" : null), tag("current host: " + (s.environment || "none configured"))),
    s.parents ? note("warn", num(s.parents) + " of the rows to purge are parents of other crosswalk rows (" + num(s.children) + " children). The children keep their stored IDs, but a rerun could no longer resolve them through these rows.") : null,
    table([{ text: "Line", num: true }, "Outcome", "Source table", "Source key", "Object", "Workfront ID", "Origin", "Reason", { text: "Children", num: true }], rows, { empty: "No row to look at.", label: "Dry run" }));
  $("btnPurge").hidden = !s.n;
  $("btnReport").disabled = false;
}
async function dryRun() {
  forget();
  const body = await requestBody();
  const d = await post("/api/purge/dry-run", body);
  last = { body, result: d };
  draw(d);
  setMsg("msg", "Dry run: nothing has been deleted.");
}
const nothing = () => setMsg("msg", "Nothing was changed.", "ok");
async function purge() {
  let s = last.result.summary;
  const first = el("div", {}, el("p", {}, "You are about to purge crosswalk rows using ", el("b", { text: s.file_name }), " on host ", el("b", { text: s.environment || "(none configured)" }),
    ". This removes records from the tool's database only; nothing in Workfront is changed. Continue?"));
  if (!(await dialog({ title: "Purge crosswalk rows?", body: first, confirm: "Continue", prod: s.production }))) { nothing(); return; }
  for (;;) {
    const second = el("div", {}, el("p", {}, el("b", { text: num(s.n) }), " records will be purged (" + num(s.manual) + " manual, " + num(s.loaded) + " loaded) from " + s.tables.join(", ") + ", on ",
      el("b", { text: s.environment || "(none configured)" }), ". " + num(s.untouched) + " rows in the file will not be touched."),
      s.production ? note("err", "PRODUCTION host: " + s.environment) : null,
      el("p", { text: "A later load treats these records as new and would create them again." }));
    if (!(await dialog({ title: "Confirm the number", body: second, confirm: "Purge " + s.n + " records", cancel: "Cancel, keep everything", typed: s.n, danger: true, prod: s.production }))) { nothing(); return; }
    try {
      const done = await post("/api/purge/run", Object.assign({}, last.body, { confirmed: true, expected: s.n, typed: String(s.n), token: s.token }));
      forget();
      setMsg("msg", "Purged " + num(done.purged) + " record(s) (" + done.purge_id + "). The kept copy is listed below.", "ok");
      await history();
      return;
    } catch (e) {
      if (!e.data || !e.data.summary || !e.data.summary.n) throw e;
      showError(e);
      s = e.data.summary;
    }
  }
}
async function history() {
  const d = await get("/api/purge/state");
  fill($("history"), table(["Purge", "When", "From", { text: "Rows", num: true }, { text: "Manual", num: true }, { text: "Loaded", num: true }, "Restored"],
    d.purges.map((p) => el("tr", {}, td(p.purge_id), td(when(p.purged_at)), td(p.file_name), tdn(num(p.n)), tdn(num(p.manual)), tdn(num(p.loaded)), td(p.restored_at ? when(p.restored_at) : ""))),
    { empty: "Nothing has been purged.", label: "Earlier purges" }));
  $("btnUndo").disabled = !d.purges.some((p) => !p.restored_at);
  $("btnClear").disabled = !d.purges.length;
}
async function undo() {
  if (!(await dialog({ title: "Undo the last purge?", body: el("p", { text: "The rows of the last purge are put back into the tool's database. Nothing is sent to Workfront." }), confirm: "Restore the rows" }))) { nothing(); return; }
  const d = await post("/api/purge/undo", { confirm: true });
  setMsg("msg", "Restored " + num(d.restored) + " record(s).", "ok");
  await history();
}
async function clearSnapshots() {
  const ask = await post("/api/purge/clear-snapshots", {});
  if (!(await dialog({ title: "Clear the kept snapshots?", body: el("p", { text: "The " + num(ask.rows) + " kept row(s) of earlier purges are removed for good, and those purges can no longer be undone." }), confirm: "Clear them", typed: ask.rows, danger: true }))) { nothing(); return; }
  await post("/api/purge/clear-snapshots", { confirm: true, typed: String(ask.rows) });
  setMsg("msg", "Snapshots cleared.", "ok");
  await history();
}

initPage(async () => {
  const url = new URLSearchParams(location.search);
  if (url.get("selection")) {
    selection = {};
    ["environment", "source_table", "obj_code", "status", "origin", "run_id", "definition_id", "text"].forEach((k) => { if (url.get(k)) selection[k] = url.get(k); });
    const words = Object.entries(selection).map(([k, v]) => k + " = " + v).join(", ") || "no filter: the whole crosswalk";
    fill($("selection"), note("warn", "Working on the rows selected on the crosswalk page (" + words + "). ", el("a", { href: "/crosswalk/purge", text: "Use a file instead" })));
    $("fileRow").hidden = true;
  }
  ["file", "includeLoaded"].forEach((id) => $(id).addEventListener("change", forget));
  $("btnDry").addEventListener("click", (ev) => act(ev.target, dryRun));
  $("btnReport").addEventListener("click", (ev) => act(ev.target, async () => offerFile("msg", await post("/api/purge/report", last.body))));
  $("btnPurge").addEventListener("click", (ev) => act(ev.target, purge));
  $("btnUndo").addEventListener("click", (ev) => act(ev.target, undo));
  $("btnClear").addEventListener("click", (ev) => act(ev.target, clearSnapshots));
  await history();
});
