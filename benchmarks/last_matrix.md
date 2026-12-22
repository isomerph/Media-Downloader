# Download benchmark matrix

Machine: Linux-6.18.44-fc-v4990-x86_64-with-glibc2.39, 2 CPUs, 8 GiB RAM, Python 3.13.18
File: 32 MiB of seeded random data; 3 trials per tool, random order each round; SHA-256 checked.
All traffic is on 127.0.0.1: these numbers describe behaviour against a modelled server, not internet speed.
Tools run: mdu-default, mdu-16, curl. Not installed or unknown: aria2c-16.

| Scenario | Tool | Median MiB/s | Min-max MiB/s | Failures |
|---|---|---|---|---|
| **clean**: Unthrottled localhost (a measure of overhead, not of the internet) | | | | |
| | mdu-default | 186.5 | 179.8-191.4 | 0 of 3 |
| | mdu-16 | 180.3 | 174.0-189.4 | 0 of 3 |
| | curl | 981.8 | 496.9-991.4 | 0 of 3 |
| **throttle**: Every connection limited to 4 MiB/s | | | | |
| | mdu-default | 30.4 | 30.2-30.4 | 0 of 3 |
| | mdu-16 | 57.5 | 57.3-57.8 | 0 of 3 |
| | curl | 3.9 | 3.9-3.9 | 0 of 3 |
| **drops**: 3 MiB/s per connection, 2% of 64 KiB blocks end the connection | | | | |
| | mdu-default | 21.9 | 19.3-21.9 | 0 of 3 |
| | mdu-16 | 42.2 | 42.2-42.3 | 0 of 3 |
| | curl | - | - | 3 of 3 (CalledProcessError) |
| **limit429**: 4 MiB/s per connection; more than 4 at once get 429 + Retry-After | | | | |
| | mdu-default | 7.0 | 4.9-7.0 | 0 of 3 |
| | mdu-16 | 4.9 | 4.9-4.9 | 0 of 3 |
| | curl | 3.9 | 3.9-3.9 | 0 of 3 |
| **latency**: 4 MiB/s per connection plus 150 ms before every response | | | | |
| | mdu-default | 23.6 | 23.4-23.7 | 0 of 3 |
| | mdu-16 | 42.4 | 42.1-42.5 | 0 of 3 |
| | curl | 3.8 | 3.8-3.9 | 0 of 3 |
| **slowtail**: 4 MiB/s per connection; the request for the first bytes of the file runs at a quarter of that | | | | |
| | mdu-default | 15.5 | 15.5-15.5 | 0 of 3 |
| | mdu-16 | 15.5 | 15.5-15.6 | 0 of 3 |
| | curl | 3.9 | 3.9-3.9 | 0 of 3 |
