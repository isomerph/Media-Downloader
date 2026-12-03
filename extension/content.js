// Adds a small "Download" button over videos. The button sends the PAGE address; the app's yt-dlp works out the
// real media. Turn it off in the toolbar popup.
(() => {
  // Callbacks are used below, and the chrome.* namespace takes them in both Chrome and Firefox (browser.* wants promises).
  const api = typeof chrome !== "undefined" && chrome.runtime ? chrome : browser;
  const BTN_ATTR = "data-mdu-button";
  let enabled = true;
  let captureMagnets = false;
  api.storage.local.get({ showVideoButton: true, captureMagnets: false }, (v) => {
    enabled = v.showVideoButton; captureMagnets = !!v.captureMagnets; scan();
  });
  api.storage.onChanged.addListener((c) => {
    if (c.showVideoButton) { enabled = c.showVideoButton.newValue; scan(); }
    if (c.captureMagnets) captureMagnets = !!c.captureMagnets.newValue;
  });

  // Magnet links: when the person turned this on, a plain click sends the link to the app. If the app cannot take it
  // (closed, or the local API is off) the click is repeated for the browser, so the magnet still opens as usual.
  // Ctrl, Shift, Alt, Meta and middle clicks are left alone.
  let replaying = false;
  document.addEventListener("click", (e) => {
    if (replaying || !captureMagnets || e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.shiftKey || e.altKey || e.metaKey) return;
    const link = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    const magnet = link && typeof mduMagnetFromClick === "function" ? mduMagnetFromClick(link.href, { captureMagnets }) : "";
    if (!magnet) return;
    e.preventDefault(); e.stopPropagation();
    const fallBack = () => { replaying = true; try { link.click(); } finally { replaying = false; } };
    try {
      api.runtime.sendMessage({ type: "send-urls", urls: [magnet] }, (r) => {
        void api.runtime.lastError;
        if (!(r && r.ok)) fallBack();
      });
    } catch (err) { fallBack(); }               // the extension was reloaded: this page's script is stale
  }, true);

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
      const show = (text) => { b.textContent = text; setTimeout(() => { b.textContent = "⬇ Download"; }, 2500); };
      try {
        api.runtime.sendMessage({ type: "send-urls", urls: [location.href] }, (r) => {
          void api.runtime.lastError;                    // read it so the browser does not log "Unchecked runtime.lastError"
          show(r && r.ok ? "✓ Sent" : "! App not running");
        });
      } catch (err) {                                    // the extension was reloaded or updated: this page's script is stale
        show("↻ Reload this page");
      }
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
  // Scroll events do not bubble, so listen in the capture phase to also hear scrolling inside page sections, and
  // repaint at most once per animation frame.
  let framePending = false;
  function scanOnFrame() {
    if (framePending) return;
    framePending = true;
    requestAnimationFrame(() => { framePending = false; scan(); });
  }
  addEventListener("scroll", scanOnFrame, { passive: true, capture: true });
  addEventListener("resize", scanOnFrame);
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
