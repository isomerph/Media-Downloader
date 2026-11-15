# Roadmap and progress

Goal: stay competitive with general download managers (Gopeed, Mister Download Manager) while keeping our edge: yt-dlp
site coverage, rules, subscriptions, media tools and verification.
Effort: S = days · M = 1-2 weeks · L = several weeks · XL = a month or more.
Status: ✅ done · 🟡 partly done · ⬜ not started.

## Overall progress

| Phase | Items | Status |
|---|---|---|
| 1. Automation foundation | 1, 3, 5 | 🟡 2 of 3 done |
| 2. Capture | 2, 12 | ⬜ |
| 3. Direct-file engine | 4, 8 | ⬜ |
| 4. Parity work | 6, 7, 9, 10, 11 | ⬜ |
| 5. Breadth | 13-19 | ⬜ |
| 6. Later | 20-22 | ⬜ |

## Items

| # | Item | Priority | Effort | Status | Notes |
|---|---|---|---|---|---|
| 1 | Local REST API over the queue | P0 | M | ✅ | `core/api_server.py`, Settings toggle, [docs/API.md](docs/API.md), tests |
| 3 | MCP server on the API | P0 | S-M | ✅ | `core/mcp_server.py`, stdio, 11 tools |
| 5 | Release hygiene: signing, auto-update, portable build | P0 | M | 🟡 | Update check and installer exist. Still needs: code-signing certificate, portable build, release workflow |
| 2 | Browser extension + native-messaging host | P0 | L | ⬜ | Needs item 1 (done). Next up |
| 4 | Direct-file engine (segmented, rebalancing, resume, per-host cap) | P0 | XL | ⬜ | Behind the same queue, so history, rules and verification apply |
| 6 | Queue windows + shutdown/sleep on finish | P1 | S-M | ⬜ | Extends bandwidth schedules and scheduled start |
| 7 | Adaptive politeness (429/503 backoff, per-host limits) | P1 | S | ⬜ | |
| 8 | Checksum/size verification for direct files | P1 | S-M | ⬜ | Reuses `media_verify`; after item 4 |
| 9 | Internationalisation (catalogs, RTL) | P1 | L | ⬜ | `tr()` hook exists, no catalogs yet |
| 10 | Accessibility pass | P1 | M | ⬜ | |
| 11 | Post-download actions (extract archives, move/rename, script) | P1 | S | ⬜ | Extends post-download rules |
| 12 | In-page video button | P1 | M | ⬜ | Via the extension |
| 13 | Plugin interface (Python) | P2 | L | ⬜ | |
| 14 | Headless mode + Docker image | P2 | M | ⬜ | |
| 15 | Web UI on the API | P2 | L | ⬜ | |
| 16 | BitTorrent via a library | P2 | XL | ⬜ | Only if users ask |
| 17 | Per-site mirror and proxy profiles | P2 | S | ⬜ | |
| 18 | IDM-style CLI switches | P2 | S | ⬜ | |
| 19 | Reproducible benchmarks | P2 | M | ⬜ | |
| 20 | macOS / Linux builds | P3 | L | ⬜ | |
| 21 | Mobile or companion app | P3 | XL | ⬜ | Probably not worth it |
| 22 | Cloud storage sources/destinations | P3 | L | ⬜ | After the plugin interface |

## Log

- 2026-11-15: items 1 and 3 shipped (API + MCP). Item 5 started (nothing signed yet; needs a certificate).
