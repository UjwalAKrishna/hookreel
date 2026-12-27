<p>
  <img src="https://github.com/UjwalAKrishna/hookreel/raw/main/assets/logo.svg" alt="hookreel" width="348" height="64">
</p>

# hookreel

Record webhooks once, replay them to your local app, and see which JSON fields changed between two deliveries.

[![CI](https://github.com/UjwalAKrishna/hookreel/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/UjwalAKrishna/hookreel/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/hookreel)](https://pypi.org/project/hookreel/)
[![PyPI downloads](https://img.shields.io/pypi/dm/hookreel)](https://pypi.org/project/hookreel/)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](https://github.com/UjwalAKrishna/hookreel/blob/main/LICENSE)
[![Live demo](https://img.shields.io/badge/demo-hookreel.pages.dev-22d3ee)](https://hookreel.pages.dev)

```sh
uvx hookreel listen --to http://localhost:8000
```

[![hookreel recording two webhooks, replaying one and diffing them](https://github.com/UjwalAKrishna/hookreel/raw/main/assets/demo.gif)](https://github.com/UjwalAKrishna/hookreel/blob/main/assets/demo.mp4)

Social preview image: [assets/og-preview.png](assets/og-preview.png)

Website with an interactive terminal replay: <https://hookreel.pages.dev>

hookreel is a small reverse proxy that runs on your machine. It forwards each webhook to your app, returns your
app's response to the sender, and stores both in a SQLite file. It needs Python 3.10 or newer and nothing outside
the standard library.

## Quickstart

Install it with one of these. With `uvx` there is nothing to install; prefix each command below with `uvx`.

```sh
pip install hookreel
pipx install hookreel
```

The stub receiver and two sample payloads are in this repository:

```sh
git clone https://github.com/UjwalAKrishna/hookreel
cd hookreel
```

Terminal 1, a stand-in for your app on port 8000:

```sh
python examples/receiver.py
```

Terminal 2, the proxy on port 4040:

```sh
hookreel listen --to http://localhost:8000
```

Terminal 3, two webhooks with different shapes (in Windows PowerShell, use `curl.exe` and put each command on
one line):

```sh
curl -X POST http://localhost:4040/webhooks/payments \
  -H "Content-Type: application/json" --data-binary @examples/payment-v1.json
curl -X POST http://localhost:4040/webhooks/payments \
  -H "Content-Type: application/json" --data-binary @examples/payment-v2.json
```

The proxy logs one line per delivery:

```text
#1 POST /webhooks/payments -> 200 (12 ms)
#2 POST /webhooks/payments -> 200 (2 ms)
```

Then list, replay and compare them, from the same directory (the default database path is relative):

```text
$ hookreel list
ID  RECEIVED (UTC)       METHOD  PATH                STATUS   TIME   SIZE  REPLAY OF
 2  2026-12-27 10:58:16  POST    /webhooks/payments  200      2 ms  483 B
 1  2026-12-27 10:58:15  POST    /webhooks/payments  200     12 ms  434 B

$ hookreel replay 1
#3 POST /webhooks/payments -> 200 (12 ms), replay of #1

$ hookreel diff 1 2
Delivery #1 -> #2

Added
  + data.payment.lines[].tax_rate  number
  + data.payment.method            object

Removed
  - data.payment.card_last4  string

Type changed
  ! data.payment.amount          number -> string
  ! data.payment.customer        string -> object
  ! data.payment.discount        null -> object
  ! data.payment.lines[].amount  number -> string

7 differences: 2 added, 1 removed, 4 type changed
```

To receive real webhooks, run a tunnel in front of the proxy and give its public URL to the sender (for example
the webhook settings of Stripe, GitHub, Twilio or Razorpay):

```sh
ngrok http 4040
# or
cloudflared tunnel --url http://localhost:4040
```

Start hookreel before ngrok. The ngrok agent's own inspection page also prefers port 4040; if ngrok is already
running, choose another port with `hookreel listen --port 4041 ...` and point the tunnel at it.

## Commands

Global options go before the command: `hookreel --db other.db list`.

| Global option | Meaning |
| :-- | :-- |
| `--db PATH` | Database file. Default: `$HOOKREEL_DB`, or `.hookreel/hookreel.db`. |
| `--no-color` | Disable coloured output. |
| `--version` | Print the version. |

| Command | Meaning |
| :-- | :-- |
| `listen --to URL [--port 4040] [--host 127.0.0.1]` | Start the recording proxy. Stop it with Ctrl+C. |
| `list [--limit 20] [--json]` | Recent deliveries, newest first. |
| `show ID [--json]` | Request and response of one delivery, including secret headers. |
| `replay ID [--to URL] [--json]` | Send a recorded request again. The default target is the original `--to`. |
| `diff A B [--values] [--json]` | Compare the JSON structure of two request bodies. |
| `clear [--yes]` | Delete all recorded deliveries. Asks for confirmation unless `--yes`. |

`python -m hookreel` works as well as `hookreel`.

### Exit codes

| Code | Meaning |
| :-- | :-- |
| `0` | Success. |
| `1` | `replay` got a non-2xx response, or `diff` found differences. |
| `2` | Usage or runtime error: unknown id, bad URL, body that is not JSON for `diff`, database error, or a replay that got no response. |

### Proxy behaviour

- Any method and path is accepted. The path and query string are appended to the path of `--to`.
- Hop-by-hop headers are dropped, `Host` is set for the target, and `X-Forwarded-For` and `X-Forwarded-Host` are
  added.
- The app's status, headers and body are returned to the sender. Redirects are not followed.
- If the app cannot be reached or does not answer within 30 seconds, the delivery is still recorded, with no status
  and an error message, and the sender gets a 502.
- Request bodies over 10 MB get a 413 and are not recorded.

### Replay

A replay sends the recorded method, path, body bytes and headers, filtered the same way as by the proxy, so
provider signatures still verify unless the provider's check enforces a timestamp tolerance and the delivery is
older than that. Each replay is recorded as a new delivery that points to the original.

### How diff compares shapes

- It reports `added` (only in the second body), `removed` (only in the first) and `type-changed`, by path, for
  example `data.payment.lines[].amount`. The root is `$`, and keys containing dots, brackets, quotes or spaces are
  written as `["a.b"]`.
- The elements of an array are merged into one shape, so length and order do not matter. An array of numbers and
  strings has the type `number | string`.
- An empty array matches any array.
- Because elements are merged, a key that is present in only some elements of an array counts as present.
- `--values` adds `value-changed` for scalars, only where each body has exactly one value at the path. Arrays with
  several elements are not compared by value.
- Both bodies must be JSON. Form-encoded and other bodies are recorded and replayed but cannot be diffed.

Colour is used when the output is a terminal. `--no-color` or `NO_COLOR` turns it off; `FORCE_COLOR` turns it on
for pipes.

## JSON output

`list --json`:

```json
{
  "version": 1,
  "deliveries": [
    {
      "id": 1,
      "received_at": "2026-12-27T10:58:15.991Z",
      "method": "POST",
      "path": "/webhooks/payments",
      "response_status": 200,
      "duration_ms": 12,
      "error": null,
      "replay_of": null,
      "request_bytes": 434
    }
  ]
}
```

`show ID --json` has the same fields under `delivery`, plus `target_url`, `request` and `response`. Headers are
`[name, value]` pairs. A body is `body_text` when it is valid UTF-8 and `body_base64` otherwise. `response` is
`null` when the app did not answer.

```json
{
  "version": 1,
  "delivery": {
    "id": 1,
    "target_url": "http://localhost:8000",
    "request": { "headers": [["Content-Type", "application/json"]], "body_text": "..." },
    "response": { "headers": [["Content-Type", "application/json"]], "body_text": "..." }
  }
}
```

`replay ID --json`:

```json
{
  "version": 1,
  "id": 4,
  "replay_of": 1,
  "target_url": "http://localhost:8000",
  "response_status": 200,
  "duration_ms": 14,
  "error": null
}
```

`diff A B --json` (shortened). `from` is `null` for added paths and `to` is `null` for removed ones:

```json
{
  "version": 1,
  "a": 1,
  "b": 2,
  "changes": [
    { "path": "data.payment.amount", "change": "type-changed", "from": "number", "to": "string" },
    { "path": "data.payment.card_last4", "change": "removed", "from": "string", "to": null }
  ]
}
```

## Shape check in CI

`diff` compares recorded deliveries, so post the two files through the proxy first. No app is needed: the proxy
answers 502 and still records both requests. Use a new database each run.

```sh
hookreel --db ci-shapes/run.db listen --to http://127.0.0.1:9 &
trap "kill $!" EXIT
sleep 2
for file in fixtures/expected.json fixtures/latest.json; do
  curl -s -o /dev/null -H "Content-Type: application/json" \
    --data-binary "@$file" http://127.0.0.1:4040/
done
hookreel --db ci-shapes/run.db diff 1 2
```

The job passes when the shapes match (`0`) and fails when they differ (`1`) or something went wrong (`2`).

## Docker

The image is `ghcr.io/ujwalakrishna/hookreel`. It stores the database in `/data`.

```sh
mkdir -p .hookreel
docker run --rm -p 127.0.0.1:4040:4040 \
  --user "$(id -u):$(id -g)" \
  --add-host host.docker.internal:host-gateway \
  -v "$PWD/.hookreel:/data" \
  ghcr.io/ujwalakrishna/hookreel \
  listen --host 0.0.0.0 --to http://host.docker.internal:8000
```

- On Linux, create `.hookreel` before the bind mount. The container runs as a non-root user and cannot write to a
  directory that Docker creates as root. `--user` makes the files belong to you.
- On Linux, your app must listen on an address the container can reach, not only `127.0.0.1`.
- `--host 0.0.0.0` is needed inside the container; hookreel prints a warning about it. The `-p 127.0.0.1:...`
  mapping keeps the port closed to other machines.

With Compose, use [compose.yml](https://github.com/UjwalAKrishna/hookreel/blob/main/compose.yml), which keeps the
database in a named volume:

```sh
docker compose up
docker compose exec hookreel hookreel list
```

## Security

- The database holds request and response headers and bodies, unencrypted. Headers often contain secrets such as
  tokens, signatures and cookies, and `show` prints them.
- When hookreel creates the database directory, or finds it empty, it writes a `.gitignore` containing `*` there.
  It does not do this for a directory that already has files, or for the current directory. If you choose your own
  `--db` path, keep it out of version control yourself.
- `clear` deletes all deliveries and compacts the file.
- The proxy binds to `127.0.0.1` by default and has no authentication. Through a tunnel, anyone who has the public
  URL can send requests to your app and add deliveries to the database. Stop the tunnel when you are done.

To report a vulnerability, see [SECURITY.md](https://github.com/UjwalAKrishna/hookreel/blob/main/SECURITY.md).

## Deploy the site

The website in `website/` is static and needs no build. It is set up for Cloudflare Pages:

```sh
npx wrangler login
npx wrangler pages project create hookreel --production-branch main --force
npx wrangler pages deploy website --project-name hookreel --branch main
```

[![Deploy to Cloudflare Pages](https://img.shields.io/badge/Deploy_to-Cloudflare_Pages-f38020?logo=cloudflare&logoColor=white)](https://dash.cloudflare.com/?to=/:account/workers-and-pages)

The button opens the Cloudflare dashboard. Create a Pages project, connect your fork, leave the build command
empty and set the output directory to `website`. Cloudflare's one-click "Deploy to Cloudflare" button supports
Workers only, not Pages.

## Tech stack

Python standard library (`http.server`, `http.client`, `sqlite3`, `argparse`, `json`), packaged with hatchling.
Checked with ruff, mypy in strict mode and pytest. The website is plain HTML, CSS and JavaScript.

## Limitations

- No tunnel. Use ngrok, cloudflared or similar for webhooks from the internet.
- No signature generation and no payload editing. A replay is what was received.
- Replays fail signature checks that enforce a timestamp tolerance once the delivery is older than it.
- `diff` compares two recorded request bodies, JSON only, not files or responses.
- Bodies are read fully into memory, so streaming responses are only passed on once complete.
- HTTP only on the listening side; the tunnel provides HTTPS. No WebSocket support.
- The database grows until you run `clear`. There is no retention limit.

## Roadmap

Ideas under consideration, not commitments:

- Filter `list` by method, path or status.
- Diff a recorded delivery against a JSON file.
- Optionally mask secret headers in `show`.

## Contributing

Issues and pull requests are welcome. See
[CONTRIBUTING.md](https://github.com/UjwalAKrishna/hookreel/blob/main/CONTRIBUTING.md) and the
[code of conduct](https://github.com/UjwalAKrishna/hookreel/blob/main/CODE_OF_CONDUCT.md).

## Licence

[MIT](https://github.com/UjwalAKrishna/hookreel/blob/main/LICENSE)
