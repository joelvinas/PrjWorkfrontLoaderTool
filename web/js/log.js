"use strict";
async function load() {
  const d = await get("/api/calllog?" + qs({ system: $("system").value, failures: $("failures").checked ? "1" : "", run_id: new URLSearchParams(location.search).get("run_id") }));
  $("totals").textContent = num(d.total) + " attempt(s), " + num(d.succeeded) + " succeeded";
  fill($("log"), table(["Time", "System", "Purpose", "Method", "Path", { text: "Try", num: true }, { text: "Status", num: true }, "Result", { text: "ms", num: true }, "Error", { text: "Run", num: true }],
    d.calls.map((c) => el("tr", { class: c.success ? "green" : "red" }, td(when(c.timestamp)), td(c.source_system), td(c.purpose), td(c.http_method), td(el("code", { text: c.endpoint })),
      tdn(c.attempt), tdn(c.http_status), td(c.success ? "ok" : "failed"), tdn(c.duration_ms), td(c.error_message || ""), tdn(c.run_id))), { empty: "No calls yet." }));
}
initPage(async () => {
  ["system", "failures"].forEach((id) => $(id).addEventListener("change", () => act(null, load)));
  $("btnReload").addEventListener("click", (ev) => act(ev.target, load));
  await load();
});
