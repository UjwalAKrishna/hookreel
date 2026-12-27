# hookreel — product specification

## 1. Problem and scope
Testing webhook handlers locally (Stripe, GitHub, Twilio, Razorpay) means changing one line, then clicking around a
provider dashboard to re-trigger the event. And when a provider quietly adds or renames a JSON field, the handler
breaks silently. `hookreel` is a tiny local reverse proxy that records every webhook it forwards, replays any of
them on demand, and diffs the JSON shape of two deliveries.

One sharp problem: **record once, replay locally forever, and see exactly what changed between two payloads.**

Out of scope: tunnelling (use ngrok or cloudflared in front), signature generation, a web dashboard, cloud sync,
auth, multi-user, payload editing, mock servers.

## 2. Stack
- Python `>=3.10`, **standard library only** (`http.server`, `sqlite3`, `urllib`, `argparse`, `json`). No runtime dependencies.
- Packaging: `pyproject.toml` with `hatchling`; `src/` layout; console script `hookreel`.
- Dev extras (`pip install -e ".[dev]"`): `ruff`, `mypy`, `pytest`, `build`.
- Commands: `ruff check .`, `ruff format --check .`, `mypy src` (strict), `pytest`, `python -m build`.

## 3. User flow
```
uvx hookreel listen --to http://localhost:8000     # proxy on :4040, records everything
ngrok http 4040                                    # point the provider at the tunnel
hookreel list                                      # see what arrived
hookreel replay 14                                 # resend delivery 14 to the local app
hookreel diff 14 19                                # JSON key and type changes between two deliveries
```

## 4. CLI contract
Global flags: `--db <path>` (default `.hookreel/hookreel.db`, env `HOOKREEL_DB`), `--no-color`, `--version`.

| Command | Meaning |
| :-- | :-- |
| `listen --to <url> [--port 4040] [--host 127.0.0.1]` | Start the recording proxy. |
| `list [--limit 20] [--json]` | Recent deliveries, newest first. |
| `show <id> [--json]` | Full request and response of one delivery. |
| `replay <id> [--to <url>] [--json]` | Resend the recorded request. Target defaults to the original `--to`. |
| `diff <a> <b> [--values] [--json]` | Structural JSON diff of two request bodies. |
| `clear [--yes]` | Delete all recorded deliveries (asks for confirmation unless `--yes`). |

Exit codes: `0` success; `1` replay got a non-2xx response, or `diff` found differences; `2` usage or runtime
error (unknown id, bad URL, body is not JSON for `diff`, database error, or a replay that got no response).

### Proxy behaviour
- Accepts any method and path. Reads the full body (limit 10 MB, else respond 413 and record nothing).
- Forwards method, path, query string, body bytes and headers to `--to` (drop hop-by-hop headers and `Host`;
  set `Host` for the target; add `X-Forwarded-For` and `X-Forwarded-Host`).
- Returns the upstream status, headers and body to the caller unchanged. Redirects are not followed.
- Upstream unreachable or timeout (30 s): still record the delivery with status `null` and an `error` string,
  respond 502 with a short JSON body.
- Records after the response is known. One log line per delivery: `#14 POST /webhooks/stripe -> 200 (38 ms)`.
- `ThreadingHTTPServer`; one SQLite connection per request; WAL mode. Clean shutdown on Ctrl+C.
- Binds `127.0.0.1` by default. `--host 0.0.0.0` is for containers and prints a one-line warning.

### Storage (SQLite, schema version in `PRAGMA user_version`)
Table `deliveries`: `id INTEGER PRIMARY KEY AUTOINCREMENT`, `received_at` (UTC ISO 8601), `method`, `path`
(with query string), `request_headers` (JSON array of `[name, value]` pairs, order and duplicates preserved),
`request_body` (BLOB, exact bytes), `target_url`, `response_status` (nullable), `response_headers` (JSON),
`response_body` (BLOB), `duration_ms`, `error` (nullable), `replay_of` (nullable id).
The database directory is created on first use. When it is new or empty, and is not the working directory, a
`.gitignore` containing `*` is written inside it, because recorded headers can contain secrets.

### Replay
Sends the exact recorded bytes and headers (same header filtering as the proxy), so provider signatures still
verify unless the provider enforces a timestamp tolerance; say so in the output of `--help` and in the README.
The replay is itself recorded as a new delivery with `replay_of` set. Prints the new id, status and duration.

### Diff
Both bodies must parse as JSON. Walk both documents and report, by path:
- `added` (in b only), `removed` (in a only), `type-changed` (for example `string -> number`, `null -> object`),
  and with `--values`, `value-changed` for scalars, only for paths that have exactly one value on each side.
- Paths use dots and `[]` for arrays (`data.object.lines[].amount`). Arrays are compared by the union of their
  element shapes, not by index, so a longer list is not a difference.
Human output is a coloured list grouped by change type with a one-line summary; identical shapes print
`No structural differences` and exit 0. Colour is used on a terminal; `--no-color` and `NO_COLOR` disable it and
`FORCE_COLOR` forces it.

### JSON output
`list --json` returns `{ "version": 1, "deliveries": [ { "id", "received_at", "method", "path",
"response_status", "duration_ms", "error", "replay_of", "request_bytes" } ] }`.
`show --json` returns `{ "version": 1, "delivery": { ... } }` with the same fields plus `target_url`,
`request` and `response` (`null` when there was no response), each holding `headers` and `body_text` when valid
UTF-8, else `body_base64`.
`replay --json` returns `{ "version": 1, "id", "replay_of", "target_url", "response_status", "duration_ms",
"error" }`.
`diff --json` returns `{ "version": 1, "a": 14, "b": 19, "changes": [ { "path", "change", "from", "to" } ] }`.

## 5. Folder structure
```
src/hookreel/__init__.py     version
src/hookreel/__main__.py     python -m hookreel
src/hookreel/cli.py          argparse, command dispatch, exit codes
src/hookreel/store.py        SQLite access, schema, migrations
src/hookreel/proxy.py        recording reverse proxy
src/hookreel/forward.py      shared HTTP forwarding (used by proxy and replay)
src/hookreel/jsondiff.py     structural diff (pure)
src/hookreel/render.py       table and diff rendering (pure)
tests/                       unit tests for jsondiff, store, render; integration tests that start the proxy
                             and a stub upstream on ephemeral ports and exercise listen, list, replay, diff
examples/                    two sample payloads that differ in shape, and a 20-line stub receiver
Dockerfile                   python:3.13-alpine, non-root, entrypoint hookreel
compose.yml                  minimal example
website/  scripts/demo/  assets/  MARKETING/
```

## 6. Integration points
- `uvx hookreel ...`, `pipx run hookreel ...`, or `pip install hookreel`.
- Docker: `docker run --rm -p 127.0.0.1:4040:4040 -v "$PWD/.hookreel:/data" ghcr.io/ujwalakrishna/hookreel listen --host 0.0.0.0 --to http://host.docker.internal:8000`
  (image sets `HOOKREEL_DB=/data/hookreel.db`).
- `--json` on every read command for scripting; `hookreel diff a b` as a CI check on recorded fixtures.

## 7. Release channels
| Channel | Install | Publish mechanism |
| :-- | :-- | :-- |
| PyPI | `uvx hookreel` / `pip install hookreel` | `release.yml` on `v*` tag, PyPI trusted publishing (OIDC) |
| GHCR | `docker run ghcr.io/ujwalakrishna/hookreel` | `release.yml` builds and pushes multi-arch image with `GITHUB_TOKEN` |
| GitHub Releases | changelog, sdist and wheel attached | `release.yml` |

Docker Hub is not used (it needs extra secrets; GHCR covers the single `docker run` case).
`pyproject.toml`: name `hookreel`, version `1.0.0`, description, classifiers, 12-15 keywords, project URLs
(Homepage `https://hookreel.pages.dev`, Repository, Issues, Changelog).

## 8. Website and hosting
- Target: **Cloudflare Pages**, project name `hookreel`, URL `https://hookreel.pages.dev`.
- `website/` is plain HTML, CSS and vanilla JS. No framework, no build step, no external fonts or scripts.
- `wrangler.toml` at repo root with `pages_build_output_dir = "website"`; `website/_headers` for cache and security headers.
- Deploy: `npx wrangler pages deploy website --project-name hookreel`.
- Interactive demo: an in-page terminal that replays real CLI output captured from a scripted session into
  `website/demo-data.json` (scenario picker: listen, replay, diff).

## 9. Demo media
`scripts/demo/` holds a capture script (runs the real CLI against the example stub receiver), a terminal player
page and a Playwright recorder. Outputs: `assets/demo.mp4` (1920x1080, H.264, 30-60 s, under 10 MB),
`assets/demo.gif` (under 5 MB), `assets/og-preview.png` (1280x640).

## 10. Definition of done
Ruff, mypy strict, pytest and `python -m build` pass locally and in CI (Python 3.10 to 3.13 on Linux, 3.13 on
Windows and macOS); a manual run of listen, a POST through the proxy, list, replay and diff works on this Windows
machine; every item in sections 4-9 exists.
