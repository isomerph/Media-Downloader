# Error codes

Every failed download gets one category code. It decides the advice shown (title and suggestion), and whether the
queue may try again by itself. This file is made from `error_code_table()` in `src/core/history/error_classify.py` by
`python tools/make_error_codes.py`; a test keeps it current.

- **Retry** says whether the category is retryable at all: `yes`, `no`, or `by status` (an HTTP failure is retried only
  for server-side status codes, never for 404 or 403).
- **Setting** is the Settings switch that must also be on for the queue to retry (and the number of tries is the retry
  limit). An empty cell means the category is never retried by itself.
- **Source** says who picks the code: `message` (the text of the error), `app` (the app sets it directly, for example
  after a failed checksum or a virus-scan hit) or `fallback`.

| Code | Title | Retry | Setting | Source |
|---|---|---|---|---|
| `age_restricted` | Age Restricted | no |  | message |
| `disk` | Disk Error | no |  | message |
| `drm` | DRM Protected | no |  | message |
| `expired_url` | URL Expired | no |  | message |
| `extraction` | Extraction Error | yes | `retry_extraction` | message |
| `ffmpeg` | FFmpeg Error | no |  | message |
| `format` | Format Not Available | no |  | message |
| `fragment` | Fragment Error | yes | `retry_fragments` | message |
| `host_not_found` | Site Not Found | yes | `retry_network` | message |
| `http` | HTTP Error | by status | `retry_http` | message |
| `login` | Login Required | no |  | message |
| `network` | Network Error | yes | `retry_network` | message |
| `postprocessing` | Post-processing Error | yes | `retry_postprocessing` | message |
| `proxy` | Proxy Problem | yes | `retry_network` | message |
| `rate_limit` | Rate Limited | yes | `retry_http` | message |
| `region` | Region Restricted | no |  | message |
| `stalled` | Download Stalled | yes | `retry_stalled` | message |
| `timeout` | Timeout | yes | `retry_timeout` | message |
| `unavailable` | Video Unavailable | no |  | message |
| `unsupported` | Unsupported URL | no |  | message |
| `verification` | Verification Failed | no |  | app |
| `virus` | Virus Found | no |  | app |
| `unknown` | Unknown Error | no |  | fallback |
