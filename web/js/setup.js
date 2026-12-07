"use strict";
function draw(s) {
  const c = s.config;
  const line = (k, v) => el("tr", {}, el("th", { text: k }), td(v));
  fill($("config"),
    c.problem ? note("err", c.problem) : null,
    el("table", { class: "grid" }, el("tbody", {},
      line("Working folder", el("code", { text: s.working_folder })),
      line("Workfront address", c.workfront_url ? el("code", { text: c.workfront_url }) : "not set"),
      line("Workfront API version", c.api_version),
      line("Workfront API key", c.workfront_key ? "configured" : "not configured"),
      line("Marked as production", c.production ? "yes" : "no"),
      line("Push to this host", c.push_allowed ? "allowed" : "refused (set workfront.allow_push to true in config.json to allow a push to a real instance)"),
      line("Airtable token", c.airtable_token ? "configured" : "not configured (only needed for the Import schema button)"),
      line("Airtable base ID", c.airtable_base_id || "not set"))));
  fill($("dbState"), s.db.connected ? note(s.db.problem ? "err" : "ok", s.db.problem || ("Connected: " + s.db.path)) : note("warn", "No database is connected."));
  if (s.db.path && !$("dbPath").value) $("dbPath").value = s.db.path;
  fill($("counts"), table(["Table", { text: "Rows", num: true }], Object.entries(s.db.counts).map(([k, v]) => el("tr", {}, td(k), tdn(num(v))))));
  $("fileBacked").checked = s.staging.file_backed;
}
initPage(async (s) => {
  draw(s);
  const dbAction = (path, done) => (ev) => act(ev.target, async () => { draw(await post(path, { path: $("dbPath").value })); setMsg("dbMsg", done, "ok"); });
  $("btnConnect").addEventListener("click", dbAction("/api/db/connect", "Connected."));
  $("btnCreate").addEventListener("click", dbAction("/api/db/create", "Created and connected."));
  $("fileBacked").addEventListener("change", () => act(null, async () => { draw(await post("/api/staging/settings", { file_backed: $("fileBacked").checked })); setMsg("stagingMsg", "Saved.", "ok"); }));
  $("btnClear").addEventListener("click", async (ev) => {
    if (!(await dialog({ title: "Clear the reference-data cache?", body: el("p", { text: "Cached portfolios, parent lists, custom forms, fields and options are removed from this database. Definitions and mappings stay; refresh the cache before using them again. Nothing in Workfront changes." }), confirm: "Clear the cache", danger: true }))) return;
    act(ev.target, async () => { await post("/api/cache/clear", { confirm: true }); setMsg("cacheMsg", "The cache was cleared.", "ok"); draw(await get("/api/status")); });
  });
});
