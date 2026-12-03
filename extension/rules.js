// Which browser downloads the app should take over. Pure functions, no browser calls, so they can be tested with node.
var MDU_DEFAULT_RULES = {
  captureDownloads: true,   // take over downloads the browser starts
  minMb: 1,                 // leave files smaller than this to the browser (0 = take everything)
  blockedSites: [],         // never take over downloads from these sites (and their sub-sites)
  skipExtensions: [],       // file types the browser keeps, for example ["pdf"]
  passLogins: false,        // send the browser's cookies for the download, so logged-in downloads work
  captureMagnets: false,    // send clicked magnet links to the app instead of the computer's torrent program
};

// The magnet link to send when a page link was clicked, or "" to leave the click to the browser. Only real torrent
// magnets (with an info hash) are taken, and only when the person turned this on.
function mduMagnetFromClick(href, rules) {
  const r = Object.assign({}, MDU_DEFAULT_RULES, rules || {});
  if (!r.captureMagnets || typeof href !== "string") return "";
  const link = href.trim();
  if (link.length > 4000 || !/^magnet:\?/i.test(link)) return "";
  return /[?&]xt=urn:bt(?:ih|mh):[0-9a-z]{32,72}(?:&|$)/i.test(link) ? link : "";
}

function mduHost(url) {
  try { return new URL(url).hostname.toLowerCase().replace(/^www\./, ""); } catch (e) { return ""; }
}

function mduSiteMatches(host, site) {
  site = String(site || "").trim().toLowerCase().replace(/^www\./, "");
  return !!site && !!host && (host === site || host.endsWith("." + site));
}

function mduExtension(item) {
  const name = (item.filename || "").split(/[\\/]/).pop() || "";
  let ext = name.includes(".") ? name.split(".").pop() : "";
  if (!ext) {
    try { const p = new URL(item.finalUrl || item.url).pathname.split("/").pop() || ""; ext = p.includes(".") ? p.split(".").pop() : ""; } catch (e) { /* no extension */ }
  }
  return ext.toLowerCase();
}

// -> { capture: boolean, reason: string }. An unknown size (-1 or 0) is captured: most servers do not announce it.
function mduShouldCapture(item, rules) {
  const r = Object.assign({}, MDU_DEFAULT_RULES, rules || {});
  const url = item.finalUrl || item.url || "";
  if (!r.captureDownloads) return { capture: false, reason: "capture is off" };
  if (!/^https?:\/\//i.test(url)) return { capture: false, reason: "not a web link" };
  if (item.byExtensionId) return { capture: false, reason: "started by another extension" };
  const hosts = [mduHost(url), mduHost(item.referrer || "")].filter(Boolean);
  if (r.blockedSites.some((s) => hosts.some((h) => mduSiteMatches(h, s)))) return { capture: false, reason: "site is blocked" };
  const ext = mduExtension(item);
  if (ext && r.skipExtensions.map((e) => String(e).toLowerCase().replace(/^\./, "")).includes(ext)) return { capture: false, reason: "file type is kept by the browser" };
  const size = item.fileSize > 0 ? item.fileSize : (item.totalBytes > 0 ? item.totalBytes : 0);
  if (size > 0 && r.minMb > 0 && size < r.minMb * 1048576) return { capture: false, reason: "smaller than the minimum size" };
  return { capture: true, reason: "" };
}

// Links worth offering in "Choose links on this page": magnets, .torrent files and common media or archive files.
// -> [{ url, text, kind }] with kind "magnet", "torrent" or "file"; duplicates removed, at most 300.
var MDU_FILE_TYPES = ["mp4", "mkv", "webm", "mov", "avi", "m4v", "flv", "mp3", "m4a", "flac", "wav", "ogg", "opus", "aac",
  "zip", "rar", "7z", "gz", "tar", "iso", "pdf", "epub", "exe", "msi", "dmg", "apk", "metalink", "meta4"];
function mduPickable(links) {
  const seen = new Set(), out = [];
  for (const link of links || []) {
    const url = String((link && link.url) || "").trim();
    if (!url || seen.has(url)) continue;
    let kind = "";
    if (/^magnet:\?/i.test(url)) kind = "magnet";
    else if (/^https?:\/\//i.test(url)) {
      let path = "";
      try { path = new URL(url).pathname.toLowerCase(); } catch (e) { continue; }
      const ext = path.includes(".") ? path.split(".").pop() : "";
      if (ext === "torrent") kind = "torrent";
      else if (MDU_FILE_TYPES.includes(ext)) kind = "file";
    }
    if (!kind) continue;
    seen.add(url);
    out.push({ url, text: String((link && link.text) || "").replace(/\s+/g, " ").trim().slice(0, 120), kind });
    if (out.length >= 300) break;
  }
  return out;
}

// The folder typed into the popup for links sent by hand: trimmed, one line, no control characters, at most 500 characters.
function mduCleanFolder(text) {
  const t = String(text || "").trim();
  if (!t || t.length > 500 || /[\u0000-\u001f]/.test(t)) return "";
  return t;
}

if (typeof module !== "undefined") module.exports = { mduCleanFolder, MDU_DEFAULT_RULES, mduHost, mduSiteMatches, mduExtension, mduShouldCapture, mduPickable, mduMagnetFromClick };
