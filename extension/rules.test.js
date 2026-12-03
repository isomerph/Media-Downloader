// Run with: node extension/rules.test.js
const assert = require("assert");
const { mduCleanFolder, mduShouldCapture, mduSiteMatches, mduHost, mduPickable, mduMagnetFromClick } = require("./rules.js");
const dl = (o) => Object.assign({ url: "https://files.example.com/a/setup.exe", fileSize: 50 * 1048576 }, o);

assert.strictEqual(mduShouldCapture(dl({}), {}).capture, true);
assert.strictEqual(mduShouldCapture(dl({}), { captureDownloads: false }).capture, false);
assert.strictEqual(mduShouldCapture(dl({ url: "blob:https://x/1" }), {}).capture, false);
assert.strictEqual(mduShouldCapture(dl({ url: "data:text/plain,hi" }), {}).capture, false);
assert.strictEqual(mduShouldCapture(dl({ byExtensionId: "abc" }), {}).capture, false);
// size: small files stay with the browser, unknown sizes are captured
assert.strictEqual(mduShouldCapture(dl({ fileSize: 200 * 1024 }), { minMb: 1 }).capture, false);
assert.strictEqual(mduShouldCapture(dl({ fileSize: -1 }), { minMb: 1 }).capture, true);
assert.strictEqual(mduShouldCapture(dl({ fileSize: 0, totalBytes: 0 }), { minMb: 1 }).capture, true);
assert.strictEqual(mduShouldCapture(dl({ fileSize: 10 }), { minMb: 0 }).capture, true);
// sites: exact and sub-sites, never look-alikes; the page the download started from counts too
assert.strictEqual(mduSiteMatches("cdn.example.com", "example.com"), true);
assert.strictEqual(mduSiteMatches("notexample.com", "example.com"), false);
assert.strictEqual(mduShouldCapture(dl({}), { blockedSites: ["example.com"] }).capture, false);
assert.strictEqual(mduShouldCapture(dl({ url: "https://cdn.other.net/f.zip", referrer: "https://www.example.com/page" }), { blockedSites: ["example.com"] }).capture, false);
assert.strictEqual(mduShouldCapture(dl({ url: "https://cdn.other.net/f.zip" }), { blockedSites: ["example.com"] }).capture, true);
// types: from the file name, else from the address
assert.strictEqual(mduShouldCapture(dl({ filename: "C:\\Users\\me\\Downloads\\paper.PDF" }), { skipExtensions: ["pdf"] }).capture, false);
assert.strictEqual(mduShouldCapture(dl({ url: "https://x.test/doc.pdf?dl=1" }), { skipExtensions: [".pdf"] }).capture, false);
assert.strictEqual(mduShouldCapture(dl({}), { skipExtensions: ["pdf"] }).capture, true);
assert.strictEqual(mduHost("https://WWW.Example.com/x"), "example.com");
// pickable links: magnets, torrents and media files only, no duplicates, no odd schemes
const picked = mduPickable([
  { url: "magnet:?xt=urn:btih:abc", text: "  Game   v1 " }, { url: "https://x.test/a.torrent?id=1", text: "t" },
  { url: "https://x.test/v/clip.MP4", text: "clip" }, { url: "https://x.test/v/clip.MP4", text: "again" },
  { url: "https://x.test/page.html", text: "page" }, { url: "javascript:alert(1)", text: "bad" },
  { url: "ftp://x.test/a.zip", text: "ftp" }, { url: "", text: "none" }, { url: "https://x.test/notes.pdf", text: "n" },
]);
assert.deepStrictEqual(picked.map((p) => p.kind), ["magnet", "torrent", "file", "file"]);
assert.strictEqual(picked[0].text, "Game v1");
assert.strictEqual(mduPickable(null).length, 0);
console.log("rules.js: all checks passed");

assert.strictEqual(mduCleanFolder("  D:\\Games  "), "D:\\Games");
assert.strictEqual(mduCleanFolder(""), "");
assert.strictEqual(mduCleanFolder("a\nb"), "");
assert.strictEqual(mduCleanFolder("x".repeat(501)), "");
assert.strictEqual(mduCleanFolder(null), "");

// magnet capture: off by default, and only for real torrent magnets
const BT = "magnet:?xt=urn:btih:" + "a".repeat(40) + "&dn=x";
assert.strictEqual(mduMagnetFromClick(BT, {}), "");
assert.strictEqual(mduMagnetFromClick(BT, { captureMagnets: true }), BT);
assert.strictEqual(mduMagnetFromClick("magnet:?dn=nothing", { captureMagnets: true }), "");
assert.strictEqual(mduMagnetFromClick("https://x.test/?xt=urn:btih:" + "a".repeat(40), { captureMagnets: true }), "");
assert.strictEqual(mduMagnetFromClick("javascript:alert(1)", { captureMagnets: true }), "");
assert.strictEqual(mduMagnetFromClick("magnet:?xt=urn:btih:short", { captureMagnets: true }), "");
assert.strictEqual(mduMagnetFromClick("magnet:?xt=urn:btmh:1220" + "b".repeat(64), { captureMagnets: true }), "magnet:?xt=urn:btmh:1220" + "b".repeat(64));
assert.strictEqual(mduMagnetFromClick(null, { captureMagnets: true }), "");
assert.strictEqual(mduMagnetFromClick(BT + "&x=" + "y".repeat(5000), { captureMagnets: true }), "");
