// Media Downloader Ultra - background worker.
// All talking to the app goes through the native-messaging host "com.mdu.host", which forwards to the
// app's local API with the access token (the extension never sees the token).
const HOST = "com.mdu.host";
const api = typeof browser !== "undefined" ? browser : chrome;
if (typeof mduShouldCapture === "undefined" && typeof importScripts === "function") importScripts("rules.js");   // Chrome's service worker

function sendToHost(message) {
  return new Promise((resolve) => {
    try {
      api.runtime.sendNativeMessage(HOST, message, (reply) => {
        if (api.runtime.lastError || !reply) {
          resolve({ ok: false, error: (api.runtime.lastError && api.runtime.lastError.message) || "No reply from the host" });
        } else {
          resolve(reply);
        }
      });
    } catch (e) {
      resolve({ ok: false, error: String(e) });
    }
  });
}

function isHttp(url) { return /^https?:\/\//i.test(url || ""); }
function isSendable(url) { return isHttp(url) || /^magnet:\?/i.test(url || ""); }

async function sendUrls(urls, tabId) {
  const good = urls.filter(isSendable);
  if (!good.length) return { ok: false, error: "Nothing to send" };
  const saved = await api.storage.local.get({ sendFolder: "" });
  const folder = mduCleanFolder(saved.sendFolder);
  const reply = await sendToHost(Object.assign({ type: "add", urls: good }, folder ? { folder } : {}));
  notify(reply.ok ? `Queued ${good.length} link${good.length > 1 ? "s" : ""}` : (reply.error || "Could not reach the app"), reply.ok, tabId);
  return reply;
}

function notify(text, ok, tabId) {
  api.action.setBadgeText({ text: ok ? "OK" : "!" });
  api.action.setBadgeBackgroundColor({ color: ok ? "#2e7d32" : "#c62828" });
  api.action.setTitle({ title: "Media Downloader Ultra: " + text });
  // A service worker can be stopped before a timer fires, so the badge is cleared by an alarm instead.
  try { api.alarms.create("mdu-clear-badge", { when: Date.now() + 4000 }); } catch (e) { api.action.setBadgeText({ text: "" }); }
}
api.alarms.onAlarm.addListener((alarm) => { if (alarm.name === "mdu-clear-badge") api.action.setBadgeText({ text: "" }); });

api.runtime.onInstalled.addListener(() => {
  api.contextMenus.removeAll(() => {
    api.contextMenus.create({ id: "mdu-link", title: "Download link with Media Downloader", contexts: ["link"] });
    api.contextMenus.create({ id: "mdu-media", title: "Download this media with Media Downloader", contexts: ["video", "audio"] });
    api.contextMenus.create({ id: "mdu-page", title: "Download this page with Media Downloader", contexts: ["page"] });
  });
});

api.contextMenus.onClicked.addListener((info, tab) => {
  const url = info.menuItemId === "mdu-link" ? info.linkUrl
    : info.menuItemId === "mdu-media" ? (info.srcUrl && isHttp(info.srcUrl) ? info.srcUrl : info.pageUrl)
    : info.pageUrl;
  sendUrls([url], tab && tab.id);
});

api.runtime.onMessage.addListener((msg, sender, respond) => {
  if (msg && msg.type === "send-urls") { sendUrls(msg.urls || [], sender.tab && sender.tab.id).then(respond); return true; }
  if (msg && msg.type === "status") { sendToHost({ type: "status" }).then(respond); return true; }
  if (msg && msg.type === "queue") { sendToHost({ type: "queue" }).then(respond); return true; }
  return false;
});

// Take over browser downloads. The browser's own download is cancelled ONLY after the app has accepted the link, so
// if the app is closed or says no, the browser carries on as normal. Which downloads count is decided by rules.js.
async function requestDetails(item, rules, url) {
  const headers = { user_agent: navigator.userAgent };
  if (item.referrer && isHttp(item.referrer)) headers.referer = item.referrer;
  if (rules.passLogins && api.cookies) {
    try {
      const cookies = await api.cookies.getAll({ url });
      if (cookies.length) headers.cookie = cookies.map((c) => `${c.name}=${c.value}`).join("; ");
    } catch (e) { /* permission not granted: send the link without cookies */ }
  }
  return headers;
}

api.downloads.onCreated.addListener(async (item) => {
  const stored = await api.storage.local.get(Object.assign({}, MDU_DEFAULT_RULES));
  const verdict = mduShouldCapture(item, stored);
  if (!verdict.capture) return;
  const url = item.finalUrl || item.url;
  // Hold the browser's own download while the app is asked, so a small file cannot finish in the meantime.
  const hold = new Promise((done) => { try { api.downloads.pause(item.id, () => { void api.runtime.lastError; done(); }); } catch (e) { done(); } });
  const reply = await sendToHost({ type: "add", urls: [url], headers: await requestDetails(item, stored, url) });
  await hold;
  if (reply && reply.ok) {
    api.downloads.cancel(item.id, () => { void api.runtime.lastError; api.downloads.erase({ id: item.id }); });
    notify("Sent to Media Downloader", true);
  } else {
    api.downloads.resume(item.id, () => { void api.runtime.lastError; });      // the app said no: carry on as normal
  }
});
