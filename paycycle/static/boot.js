"use strict";
/* Standalone boot: give the Budget UI an api() that talks to this server, then open it.
 * api(path, {method, body}) resolves to {status, ok, data}; network errors reject (the UI shows a retry card). */
(() => {
  async function api(path, { method = "GET", body } = {}) {
    const opts = { method, headers: { Accept: "application/json" }, credentials: "same-origin", cache: "no-store" };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const r = await fetch(path, opts);
    let data = null;
    try { data = await r.json(); } catch { data = null; }
    return { status: r.status, ok: r.ok, data };
  }
  if (!location.hash) history.replaceState(null, "", "#budget/overview");
  if (document.getElementById("view-budget-root").dataset.demo === "true") {
    for (const event of ["dragover", "drop"]) window.addEventListener(event, (e) => e.preventDefault());
  }
  window.budgetTab.open(api);
  window.addEventListener("pagehide", () => window.budgetTab.clear());
})();
