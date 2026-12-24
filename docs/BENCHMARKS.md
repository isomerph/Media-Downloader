# Benchmarks

`benchmarks/benchmark_matrix.py` compares download tools under server behaviours that can be reproduced. It exists so
that speed work on the direct-download engine starts from a measurement and ends with one (roadmap Q05 and Q06).

## How it works

- A local HTTP server runs in its own process and can: limit each connection, close connections at random, answer
  `429` with `Retry-After` above a connection count, wait before every response, or slow the request for the first
  bytes of the file.
- Each round runs every tool once, in a random order, into a fresh folder. The result must have the right SHA-256, or
  the run counts as a failure and no speed is reported.
- The table gives the median and the lowest-to-highest speed of the trials, and the number of failures.
- Tools: `mdu-default` (this app with its default limit of 8 connections per server), `mdu-16` (limit raised to 16),
  `curl` (one connection, no retries) and `aria2c-16` (`-x16 -s16 -k1M`) when aria2c is installed.

## What the numbers mean

Everything is on `127.0.0.1`. The figures describe how a tool behaves against a modelled server. They are **not** the
speed to expect on the internet. On a real link, many servers already give one connection the full speed of the line,
and extra connections then gain nothing. A throttled scenario shows what happens when a server limits each connection,
which many file hosts do.

## Latest run (32 MiB file, 3 trials, 2 CPUs, 8 GiB RAM, Linux, Python 3.13; aria2c not installed)

Median MiB/s (lowest-highest in brackets):

| Scenario | mdu-default | mdu-16 | curl (1 connection) |
|---|---|---|---|
| Clean localhost (overhead only) | 186.5 | 180.3 | 981.8 |
| Throttle, 4 MiB/s per connection | 30.4 | 57.5 | 3.9 |
| Drops, 3 MiB/s, 2% of blocks | 21.9 | 42.2 | failed 3 of 3 |
| 429 above 4 connections | 9.0 (4.9-9.0) | 9.0 | 3.9 |
| 150 ms latency, 4 MiB/s | 23.6 | 42.4 | 3.8 |
| Slow first part | 15.5 | 15.5 | 3.9 |

Full table: `benchmarks/last_matrix.md` (rewritten by every run).

## What the run shows (the starting point for Q06)

1. **Per-connection throttling:** many connections win by a wide margin (about 8 times curl at the default limit, 15
   times at 16). The default limit of 8 per server halves the result against 16; that limit is a politeness choice,
   not a defect, and raising it stays an opt-in decision.
2. **Rate limits:** against a server that allows 4 connections and answers 429 above that, the app used to end at
   about one connection (4.9 MiB/s) because every refusal of one burst lowered the cap again. Fixed (unreleased): the
   refusals of a burst are counted together and the cap settles at what the server accepted, a lone refusal is
   ignored, and the cap is probed upward after a quiet spell. Re-run with a 64 MiB file: median 6.3 MiB/s at both
   settings (range 4.8-6.3), curl 3.9. The ideal for 4 connections is about 16 MiB/s; the rest is lost to the waits
   the server asks for (`Retry-After`) and to connections the server still counts after the app closed them.
   Second fix (2026-12-25, 64 MiB, 3 trials): in a long download the parts end together and reopen together while
   the server still counts the old connections, and the resulting refusal bursts were taken as proof of a lower
   limit, so the cap fell to 1 after about nine seconds (128 MiB file: 7.4 MiB/s, cap 1 for the rest of the run).
   A burst that begins within a second of one of the app's own answers ending no longer lowers what the server is
   known to accept: the same file now runs at about 11 MiB/s with the cap staying at 4, and the 64 MiB median is
   9.0 (one run in three still fell to 4.9, so the spread is wide).
3. **Slow first part:** a part that would still take more than 1.5 seconds at the speed it has shown is now split
   with an idle connection (no byte is fetched twice). With a 64 MiB file: 16 connections 24.6 -> 35.6 MiB/s; at the
   default limit of 8 there is no change (20.7 before and after), because the other connections are still busy with
   other parts while the slow one runs.
4. **Clean localhost:** curl moves about five times more data than the app. The Python engine spends time per 64 KiB
   block (a lock and a limiter call each). This only matters on very fast links; a larger read size and a writer
   thread are Q06 items to try, and kept only if they win.
5. **Dropped connections:** the app finishes every run with the right file; curl has no resume and fails.

## Not covered yet

Many small files, aria2c and other managers (not installed in the test environment; run the script on a machine that
has them), real internet servers, and HTTP/2 or HTTP/3 servers.

## Reporting a result

State the machine, the operating system, the network, the server, the file size, the number of connections, the number
of trials, the median and the spread, and whether the checksum matched. Never present a localhost number as an
expected internet speed.
