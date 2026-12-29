"use strict";
// Web version: loaded before app.js, replaces the local server with the Python worker.
(() => {
  const $ = s => document.querySelector(s);
  const calls = new Map(); let seq = 0, failed = null;
  const worker = new Worker("worker.js?v=__V__", { type: "module" });
  const fail = msg => {
    failed = msg; $("#oLoad").hidden = false; $("#oBar").hidden = true;
    $("#oText").textContent = `The laser engine did not load (${msg}). Check the connection and reload the page.`;
    calls.forEach(c => c.reject(new Error("The laser engine did not load"))); calls.clear();
  };
  worker.onerror = e => fail(e.message || "worker error");
  worker.onmessage = ({ data: m }) => {
    if (m.failed) return fail(m.failed);
    if (m.ready) { $("#oLoad").hidden = true; return; }
    if (m.progress) {
      const { done, total } = m.progress;
      $("#oLoad").hidden = false; $("#oBar").value = done / total;
      $("#oText").textContent = done < total ? `Loading the laser engine: ${Math.floor(100 * done / total)}% (slow only the first time)` : "Starting the laser engine…";
      return;
    }
    const c = calls.get(m.id), r = JSON.parse(m.result); calls.delete(m.id);
    r.error ? c.reject(new Error(r.error)) : c.resolve(r.ok);
  };
  window.scOnline = (path, body) => new Promise((resolve, reject) => {
    if (failed) return reject(new Error("The laser engine did not load"));
    calls.set(++seq, { resolve, reject }); worker.postMessage({ id: seq, path, body: JSON.stringify(body) });
  });
  const safety = $("#oSafety");
  $("#oSafetyBtn").onclick = () => safety.showModal();
  safety.addEventListener("close", () => localStorage.setItem("sc.safety", "1"));
  if (!localStorage.getItem("sc.safety")) safety.showModal();
})();
