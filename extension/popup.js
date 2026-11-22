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

const RULES = typeof MDU_DEFAULT_RULES !== "undefined" ? MDU_DEFAULT_RULES : { captureDownloads: true, minMb: 1, blockedSites: [], passLogins: false };
let activeHost = "";

api.storage.local.get(Object.assign({ showVideoButton: true }, RULES), (v) => {
  $("capture").checked = v.captureDownloads;
  $("button").checked = v.showVideoButton;
  $("minmb").value = v.minMb;
  $("logins").checked = v.passLogins;
  api.tabs.query({ active: true, currentWindow: true }, (tabs) => {
    activeHost = tabs && tabs[0] ? mduHost(tabs[0].url) : "";
    $("host").textContent = activeHost || "this site";
    $("site").disabled = !activeHost;
    $("site").checked = !!activeHost && v.blockedSites.some((s) => mduSiteMatches(activeHost, s));
  });
});
$("capture").onchange = (e) => api.storage.local.set({ captureDownloads: e.target.checked });
$("button").onchange = (e) => api.storage.local.set({ showVideoButton: e.target.checked });
$("minmb").onchange = (e) => api.storage.local.set({ minMb: Math.max(0, Number(e.target.value) || 0) });
$("site").onchange = (e) => api.storage.local.get({ blockedSites: [] }, (v) => {
  const rest = v.blockedSites.filter((s) => !mduSiteMatches(activeHost, s));
  api.storage.local.set({ blockedSites: e.target.checked ? rest.concat([activeHost]) : rest });
});
// Cookies are an optional permission: the browser asks the person the first time, and only if they switch this on.
$("logins").onchange = (e) => {
  if (!e.target.checked) { api.storage.local.set({ passLogins: false }); return; }
  api.permissions.request({ permissions: ["cookies"], origins: ["<all_urls>"] }, (granted) => {
    $("logins").checked = !!granted;
    api.storage.local.set({ passLogins: !!granted });
  });
};
