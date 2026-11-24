// Adds a small "Download" button over videos. The button sends the PAGE address; the app's yt-dlp works out the
// real media. Turn it off in the toolbar popup.
(() => {
  const api = typeof browser !== "undefined" ? browser : chrome;
  const BTN_ATTR = "data-mdu-button";
  let enabled = true;
  api.storage.local.get({ showVideoButton: true }, (v) => { enabled = v.showVideoButton; scan(); });
  api.storage.onChanged.addListener((c) => { if (c.showVideoButton) { enabled = c.showVideoButton.newValue; scan(); } });

  function makeButton(video) {
    const b = document.createElement("button");
    b.setAttribute(BTN_ATTR, "1");
    b.type = "button";
    b.textContent = "⬇ Download";
    b.title = "Send this page to Media Downloader Ultra";
    Object.assign(b.style, {
      position: "fixed", zIndex: 2147483647, padding: "6px 10px", font: "600 12px system-ui, sans-serif",
      color: "#fff", background: "#1565c0", border: "0", borderRadius: "16px", cursor: "pointer",
      boxShadow: "0 1px 4px rgba(0,0,0,.4)", display: "none",
    });
    b.addEventListener("click", (e) => {
      e.preventDefault(); e.stopPropagation();
      api.runtime.sendMessage({ type: "send-urls", urls: [location.href] }, (r) => {
        b.textContent = r && r.ok ? "✓ Sent" : "! App not running";
        setTimeout(() => { b.textContent = "⬇ Download"; }, 2500);
      });
    });
    document.documentElement.appendChild(b);
    return b;
  }

  const tracked = new Map();
  function place(video, b) {
    const r = video.getBoundingClientRect();
    const visible = enabled && r.width > 200 && r.height > 120 && r.bottom > 0 && r.top < innerHeight;
    b.style.display = visible ? "block" : "none";
    if (visible) { b.style.top = Math.max(8, r.top + 8) + "px"; b.style.left = Math.max(8, r.left + 8) + "px"; }
  }
  function scan() {
    document.querySelectorAll("video").forEach((v) => { if (!tracked.has(v)) tracked.set(v, makeButton(v)); });
    for (const [v, b] of tracked) {
      if (!v.isConnected) { b.remove(); tracked.delete(v); } else { place(v, b); }
    }
  }
  addEventListener("scroll", scan, { passive: true });
  addEventListener("resize", scan);
  // Pages with video change constantly: scan at most once per 400 ms, and only look again on a timer
  // while there is a video button to keep in place.
  let pending = false;
  function scanSoon() {
    if (pending) return;
    pending = true;
    setTimeout(() => { pending = false; scan(); }, 400);
  }
  new MutationObserver(scanSoon).observe(document.documentElement, { childList: true, subtree: true });
  setInterval(() => { if (tracked.size) scan(); }, 2000);
})();
