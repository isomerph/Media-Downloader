const api = typeof browser !== "undefined" ? browser : chrome;
const $ = (id) => document.getElementById(id);

api.runtime.sendMessage({ type: "status" }, (r) => {
  const el = $("status");
  if (r && r.ok) { el.className = "ok"; el.textContent = `Connected – ${r.status.counts.active} active, ${r.status.counts.queued} queued`; }
  else { el.className = "bad"; el.textContent = (r && r.error) || "App not running, or Local API is off (Settings → Automation)."; }
});

$("send").onclick = () => api.tabs.query({ active: true, currentWindow: true }, (tabs) => {
  api.runtime.sendMessage({ type: "send-urls", urls: [tabs[0].url] }, (r) => {
    $("status").className = r && r.ok ? "ok" : "bad";
    $("status").textContent = r && r.ok ? "Sent to the app" : ((r && r.error) || "Could not reach the app");
  });
});

api.storage.local.get({ captureDownloads: false, showVideoButton: true }, (v) => {
  $("capture").checked = v.captureDownloads; $("button").checked = v.showVideoButton;
});
$("capture").onchange = (e) => api.storage.local.set({ captureDownloads: e.target.checked });
$("button").onchange = (e) => api.storage.local.set({ showVideoButton: e.target.checked });
