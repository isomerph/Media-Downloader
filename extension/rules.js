// Which browser downloads the app should take over. Pure functions, no browser calls, so they can be tested with node.
var MDU_DEFAULT_RULES = {
  captureDownloads: true,   // take over downloads the browser starts
  minMb: 1,                 // leave files smaller than this to the browser (0 = take everything)
  blockedSites: [],         // never take over downloads from these sites (and their sub-sites)
  skipExtensions: [],       // file types the browser keeps, for example ["pdf"]
  passLogins: false,        // send the browser's cookies for the download, so logged-in downloads work
};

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

if (typeof module !== "undefined") module.exports = { MDU_DEFAULT_RULES, mduHost, mduSiteMatches, mduExtension, mduShouldCapture };
