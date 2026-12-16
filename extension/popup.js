const api = typeof chrome !== "undefined" && chrome.runtime ? chrome : browser;   // callbacks work on chrome.* in Chrome and Firefox
const $ = (id) => document.getElementById(id);

api.runtime.sendMessage({ type: "status" }, (r) => {
  const el = $("status");
  if (r && r.ok) { el.className = "ok"; el.textContent = `Connected – ${r.status.counts.active + ((r.status.torrents || {}).active || 0)} active, ${r.status.counts.queued + ((r.status.torrents || {}).queued || 0)} queued`; }
  else { el.className = "bad"; el.textContent = (r && r.error) || "App not running, or Local API is off (Settings → Automation)."; }
});

$("send").onclick = () => api.tabs.query({ active: true, currentWindow: true }, (tabs) => {
  api.runtime.sendMessage({ type: "send-urls", urls: [tabs[0].url] }, (r) => {
    $("status").className = r && r.ok ? "ok" : "bad";
    $("status").textContent = r && r.ok ? "Sent to the app" : ((r && r.error) || "Could not reach the app");
  });
});

// Send every open tab of this window (web pages and magnets only; the app skips what it cannot download).
$("sendTabs").onclick = () => api.tabs.query({ currentWindow: true }, (tabs) => {
  const urls = (tabs || []).map((t) => t.url).filter((u) => /^https?:\/\//i.test(u || ""));
  if (!urls.length) { $("status").className = "bad"; $("status").textContent = "No web pages are open in this window."; return; }
  api.runtime.sendMessage({ type: "send-urls", urls: Array.from(new Set(urls)) }, (r) => {
    $("status").className = r && r.ok ? "ok" : "bad";
    $("status").textContent = r && r.ok ? `Sent ${urls.length} tab(s) to the app` : ((r && r.error) || "Could not reach the app");
  });
});

const RULES = typeof MDU_DEFAULT_RULES !== "undefined" ? MDU_DEFAULT_RULES : { captureDownloads: true, minMb: 1, blockedSites: [], passLogins: false };
let activeHost = "";

api.storage.local.get({ sendFolder: "" }, (v) => { $("folder").value = v.sendFolder; });
$("folder").onchange = (e) => api.storage.local.set({ sendFolder: mduCleanFolder(e.target.value) });

api.storage.local.get(Object.assign({ showVideoButton: true }, RULES), (v) => {
  $("capture").checked = v.captureDownloads;
  $("button").checked = v.showVideoButton;
  $("magnets").checked = !!v.captureMagnets;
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
$("magnets").onchange = (e) => api.storage.local.set({ captureMagnets: e.target.checked });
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

// Choose links on this page: lists magnets, .torrent files and media or archive files found on the page.
$("pick").onclick = () => api.tabs.query({ active: true, currentWindow: true }, (tabs) => {
  const tab = tabs && tabs[0];
  if (!tab) return;
  const say = (text, good) => { $("status").className = good ? "ok" : "bad"; $("status").textContent = text; };
  const collect = () => Array.from(document.querySelectorAll("a[href], video[src], audio[src], source[src]"))
    .map((el) => ({ url: el.href || el.src || "", text: el.textContent || el.title || el.getAttribute("aria-label") || "" }));
  Promise.resolve(api.scripting.executeScript({ target: { tabId: tab.id }, func: collect }))
    .then((results) => {
      const found = mduPickable(results && results[0] ? results[0].result : []);
      const list = $("pickList");
      list.textContent = "";
      found.forEach((item) => {
        const label = document.createElement("label");
        const box = document.createElement("input");
        box.type = "checkbox"; box.checked = true; box.value = item.url;
        label.appendChild(box);
        label.appendChild(document.createTextNode(" [" + item.kind + "] " + (item.text || item.url)));
        label.title = item.url;
        list.appendChild(label);
      });
      $("picker").hidden = false;
      if (!found.length) say("No magnet, torrent or media links were found on this page.", false);
    })
    .catch(() => say("This page cannot be read by the extension.", false));
});
const ticks = (on) => document.querySelectorAll("#pickList input").forEach((b) => { b.checked = on; });
$("pickAll").onclick = () => ticks(true);
$("pickNone").onclick = () => ticks(false);
$("pickSend").onclick = () => {
  const urls = Array.from(document.querySelectorAll("#pickList input:checked")).map((b) => b.value);
  if (!urls.length) return;
  api.runtime.sendMessage({ type: "send-urls", urls }, (r) => {
    $("status").className = r && r.ok ? "ok" : "bad";
    $("status").textContent = r && r.ok ? `Sent ${urls.length} link(s) to the app` : ((r && r.error) || "Could not reach the app");
  });
};
