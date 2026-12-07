"use strict";
let data = null, page = 0, upload = null;
const filters = {};
const FILTERS = [["environment", "Environment"], ["source_table", "Source table"], ["obj_code", "Object"], ["status", "Status"], ["origin", "Origin"], ["run_id", "Run"], ["definition_id", "Definition"]];
const COLOR = { created: "green", partial: "yellow", pending: "blue", blocked: "red", failed: "red" };
const filterQuery = () => Object.assign({}, filters, { text: $("text").value });

const label = (key, v) => (key === "status" ? data.status_words[v] || v : key === "definition_id" ? data.definitions[v] || "definition " + v : String(v));
function drawFilters() {
  fill($("filters"), FILTERS.map(([key, title]) => {
    const values = data.choices[key] || [];
    const s = el("select", { "aria-label": title }, el("option", { value: "", text: "All" }), values.map((v) => el("option", { value: v, text: label(key, v) })));
    s.value = filters[key] || "";
    s.addEventListener("change", () => { filters[key] = s.value; page = 0; act(null, refresh); });
    return el("label", { class: "field" }, title, s);
  }));
}
async function block(row) {
  if (!(await dialog({ title: "Mark this row blocked?", body: el("p", {}, "Record ", el("code", { text: row.source_key }), ". A change in the tool's database only: nothing is sent to Workfront, and a load will still skip the record."), confirm: "Mark blocked" }))) return;
  await post("/api/crosswalk/block", { crosswalk_id: row.crosswalk_id, confirm: true });
  await refresh();
}
function draw() {
  drawFilters();
  const rows = data.rows.map((r) => el("tr", { class: r.status === "partial" ? "yellow" : null },
    td(r.source_table), td(el("code", { text: r.source_key })), td(r.obj_code), td(r.obj_id ? el("code", { text: r.obj_id }) : ""), td(tag(data.status_words[r.status] || r.status, COLOR[r.status])), td(r.origin),
    td(r.environment), tdn(r.run_id || ""), td(when(r.updated_at)),
    td(r.failed_fields ? el("div", {}, el("b", { text: "Failed fields: " }), r.failed_fields) : null, r.error_text ? el("div", { class: "sub" }, r.error_text, " ", el("a", { href: "/log", text: "call log" })) : null, r.note ? el("div", { class: "sub", text: r.note }) : null),
    td(data.editing && r.status !== "blocked" ? button("Mark blocked", (ev) => act(ev.target, () => block(r)), "small") : null)));
  fill($("counts"), tag(num(data.total) + " row(s) match"), tag("current environment: " + (data.environment || "not configured")));
  fill($("grid"), table(["Source table", "Source key", "Object", "Workfront ID", "Status", "Origin", "Environment", { text: "Run", num: true }, "Updated", "Detail", ""], rows, { empty: "No crosswalk row matches.", label: "Crosswalk" }));
  const pages = Math.max(1, Math.ceil(data.total / data.page_size));
  fill($("pager"), pages > 1 ? [button("Previous", () => { page -= 1; act(null, refresh); }, "small", { disabled: page === 0 }), el("span", { text: "page " + (page + 1) + " of " + pages }), button("Next", () => { page += 1; act(null, refresh); }, "small", { disabled: page >= pages - 1 })] : null);
  fill($("summary"), table(["Definition", { text: "Run", num: true }, "Status", { text: "Rows", num: true }], data.summary.map((s) => el("tr", {}, td(s.definition_id ? data.definitions[s.definition_id] || "definition " + s.definition_id : "(entered by hand)"), tdn(s.run_id || ""), td(tag(data.status_words[s.status] || s.status, COLOR[s.status])), tdn(num(s.n)))), { empty: "Nothing yet.", label: "Summary" }));
  $("editing").checked = data.editing;
  $("toPurge").href = "/crosswalk/purge?" + qs(Object.assign({ selection: 1 }, filterQuery()));
  drawLastChange();
}
function drawLastChange() {
  const c = data.last_change;
  fill($("lastChange"), c ? [el("span", {}, "Last import: " + c.file_name + ", " + when(c.applied_at) + ". "), button("Undo this import", (ev) => act(ev.target, undo), "small")] : null);
}
async function undo() {
  if (!(await dialog({ title: "Undo the last import?", body: el("p", { text: "The rows it added are removed from the tool's database and the rows it changed are put back. Nothing is sent to Workfront." }), confirm: "Undo the import" }))) return;
  const d = await post("/api/crosswalk/upload/undo", { confirm: true });
  setMsg("uploadMsg", "Import undone: " + num(d.rows) + " row(s).", "ok");
  await refresh();
}

/* ---------- upload ---------- */
const WORDS = { new: ["New", "green"], change: ["Changed", "blue"], present: ["Already present", null], conflict: ["Needs your decision", "yellow"], older: ["Older, skipped", "yellow"], rejected: ["Rejected", "red"] };
async function uploadBody() {
  const f = await readFileInput($("file"));
  return { text: f.text, file_name: f.name, mode: document.querySelector("input[name=mode]:checked").value, verify: $("verify").checked, overwrite_older: $("olderToo").checked, override_environment: $("override").checked };
}
function forgetPreview() {
  upload = null; clear($("diff")); $("btnApply").hidden = true; $("btnRejects").disabled = true; setMsg("uploadMsg", "");
}
const changeText = (e) => Object.keys(e.after).sort().map((k) => k + ": " + (e.before[k] || "(blank)") + " \u2192 " + (e.after[k] || "(blank)")).join("; ");
function drawDiff(d) {
  const accept = new Set(), keep = new Set();
  const box = (set, line, text) => { const c = el("input", { type: "checkbox" }); c.addEventListener("change", () => { if (c.checked) set.add(line); else set.delete(line); }); return el("label", {}, c, " " + text); };
  upload.accept = accept; upload.keep = keep;
  const rows = d.entries.map((e) => el("tr", { class: e.outcome === "rejected" || e.check ? "red" : e.outcome === "conflict" || e.outcome === "older" ? "yellow" : null },
    tdn(e.line), td(tag(WORDS[e.outcome][0], WORDS[e.outcome][1])), td(e.source_table), td(el("code", { text: e.source_key })), td(e.obj_code), td(el("code", { text: e.obj_id })),
    td(Object.keys(e.after).length ? changeText(e) : "", e.reason ? el("div", { class: "sub", text: e.reason }) : null, e.check ? el("div", { class: "sub", text: "Workfront check: " + e.check }) : null),
    td(e.outcome === "conflict" ? box(accept, e.line, "overwrite") : null, e.check ? box(keep, e.line, "keep anyway") : null)));
  fill($("diff"), el("div", { class: "row" }, Object.keys(WORDS).map((k) => tag(WORDS[k][0] + ": " + num(d.counts[k]), d.counts[k] ? WORDS[k][1] : null)),
    d.verified ? tag("failed the Workfront check: " + num(d.failed_checks), d.failed_checks ? "red" : "green") : tag("not checked against Workfront", "yellow")),
    table([{ text: "Line", num: true }, "Outcome", "Source table", "Source key", "Object", "Workfront ID", "Detail", "Decide"], rows, { empty: "The file has no data row.", label: "Difference" }));
  $("btnApply").hidden = !(d.counts.new || d.counts.change || d.counts.conflict);
  $("btnRejects").disabled = false;
}
async function preview() {
  forgetPreview();
  const body = await uploadBody();
  const d = await post("/api/crosswalk/upload/preview", body);
  upload = { body, result: d };
  drawDiff(d);
  setMsg("uploadMsg", "Preview only: nothing has been written.");
}
async function apply() {
  const d = upload.result;
  const failedDropped = d.failed_checks - upload.keep.size;
  const body = el("div", {}, el("p", { text: "Into the tool's database for " + (d.environment || "(no host)") + ": " + num(d.counts.new) + " new, " + num(d.counts.change + upload.accept.size) + " changed" + (failedDropped > 0 ? ", less the " + num(failedDropped) + " that failed the check" : "") + ". Nothing in Workfront changes." }));
  if (!(await dialog({ title: "Apply the import?", body, confirm: "Apply", prod: d.production }))) { setMsg("uploadMsg", "Nothing was changed."); return; }
  const done = await post("/api/crosswalk/upload/apply", Object.assign({}, upload.body, { token: d.token, accept: Array.from(upload.accept), keep_failed: Array.from(upload.keep), confirm: true }));
  forgetPreview();
  setMsg("uploadMsg", "Applied: " + num(done.added) + " added, " + num(done.changed) + " changed, " + num(done.not_applied) + " row(s) of the file not applied.", "ok");
  await refresh();
}
async function refresh() {
  data = await get("/api/crosswalk?" + qs(Object.assign({ page }, filterQuery())));
  draw();
}

initPage(async () => {
  const url = new URLSearchParams(location.search);
  FILTERS.forEach(([key]) => { if (url.get(key)) filters[key] = url.get(key); });
  $("btnSearch").addEventListener("click", (ev) => act(ev.target, async () => { page = 0; await refresh(); }));
  $("text").addEventListener("keydown", (ev) => { if (ev.key === "Enter") act(null, async () => { page = 0; await refresh(); }); });
  $("btnClear").addEventListener("click", () => act(null, async () => { Object.keys(filters).forEach((k) => delete filters[k]); $("text").value = ""; page = 0; await refresh(); }));
  $("editing").addEventListener("change", () => act(null, async () => { await post("/api/crosswalk/editing", { on: $("editing").checked }); await refresh(); }));
  $("btnDownload").addEventListener("click", (ev) => act(ev.target, async () => offerFile("downloadMsg", await post("/api/crosswalk/download", { filters: filterQuery(), format: $("format").value, bom: $("bom").checked }))));
  ["file", "verify", "olderToo", "override"].forEach((id) => $(id).addEventListener("change", forgetPreview));
  document.querySelectorAll("input[name=mode]").forEach((r) => r.addEventListener("change", forgetPreview));
  $("btnPreview").addEventListener("click", (ev) => act(ev.target, preview));
  $("btnApply").addEventListener("click", (ev) => act(ev.target, apply));
  $("btnRejects").addEventListener("click", (ev) => act(ev.target, async () => offerFile("uploadMsg", await post("/api/crosswalk/upload/rejects", upload.body))));
  await refresh();
  $("verify").checked = !!(await get("/api/purge/state")).production;
});
