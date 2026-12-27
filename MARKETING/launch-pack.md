# Launch pack

Post only after the release is public: the package on PyPI, the repository visible and the site deployed.
Replace every `[bracketed placeholder]` with your own words, or delete it.

## Product Hunt

**Tagline:** Record webhooks once, replay and diff them locally

**Description:**
hookreel is a small local reverse proxy for webhook development. It records every delivery to a SQLite file,
replays any of them to your app, and shows which JSON fields were added, removed or changed type. Open source,
Python standard library only.

**First comment:**

> Hi, I'm the maker of hookreel.
>
> [why you built it: your own experience here]
>
> The problem it addresses: while you work on a webhook handler, you need the same event again after every change,
> and when a sender changes a field's name or type, you want to see exactly what moved.
>
> hookreel sits between your tunnel and your app. It forwards each request, stores it, and lets you send it again
> with the recorded bytes and headers. `diff` compares the structure of two payloads, not their values, so ids and
> timestamps do not drown out the change that matters.
>
> Some choices I made: no account or cloud storage, no runtime dependencies, and nothing that edits payloads or
> generates signatures. It does not include a tunnel; use ngrok or cloudflared for that. Replayed signatures stop
> verifying if your check enforces a timestamp tolerance.
>
> I would like to hear which senders and workflows it does not handle well.

**Gallery captions:**

1. Record: every webhook is forwarded to your app and saved locally.
2. List: see what arrived, with status and timing.
3. Replay: send delivery 1 again without opening a provider dashboard.
4. Diff: added, removed and type-changed fields, by path.

## Hacker News

**Title:** Show HN: Hookreel - a local proxy to record, replay and diff webhooks

**First comment:**

> hookreel is a reverse proxy you put between your tunnel and your app:
> `uvx hookreel listen --to http://localhost:8000`, then `ngrok http 4040`.
>
> Implementation: Python standard library only (http.server, http.client, sqlite3). Request bodies are stored as
> exact bytes, and headers as ordered name/value pairs, so a replay sends what was received, apart from
> hop-by-hop headers, Host, Content-Length and X-Forwarded-*. That keeps signatures valid unless your verifier
> checks timestamp age.
>
> `diff` builds a shape for each body: the types seen at each path, with all elements of an array merged. So array
> length and order are not differences. The trade-off is that a key missing from only some elements is not
> reported. Exit code 1 on differences makes it usable in CI.
>
> Alternatives exist and may suit you better: hosted request inspectors and webhook gateways, provider CLIs such
> as the Stripe CLI, and the inspector built into the ngrok agent, which can also replay requests. hookreel is for
> when you want the history in a local file that outlives the tunnel session, without an account, plus a
> structural diff.
>
> Limits: no tunnel, JSON only for diff, 10 MB body limit, HTTP on the listening side.

## Reddit

Read each subreddit's rules on self-promotion before posting, and do not post all three on the same day.

### r/Python

Check the subreddit's self-promotion rules and its required showcase format first.

**Title:** hookreel: record, replay and diff webhooks with a stdlib-only reverse proxy

> **What it does:** hookreel forwards webhooks to your local app and records each one in SQLite. `replay 14` sends
> delivery 14 again; `diff 14 19` lists JSON fields that were added, removed or changed type.
>
> **Target audience:** developers writing or maintaining webhook handlers, in any language. It is a development
> tool, not a production gateway.
>
> **Comparison:** hosted inspectors keep your requests on their servers and provider CLIs cover one provider.
> hookreel works with any sender and keeps the data in a local file.
>
> **Implementation notes:** `ThreadingHTTPServer`, one SQLite connection per request in WAL mode, mypy strict, no
> runtime dependencies.
>
> Source: https://github.com/UjwalAKrishna/hookreel

### r/webdev

Check the subreddit's self-promotion rules first; project posts may be limited to a particular day.

**Title:** How I check what changed in a webhook payload, without reading two JSON blobs side by side

> When a webhook handler breaks, the cause is often a field that changed type: a number that became a string, or
> an id that became an object. Comparing raw payloads is noisy because ids and timestamps always differ.
>
> Comparing shapes is quieter. For the sample payloads in my project it prints:
>
> ```
> ! data.payment.amount          number -> string
> ! data.payment.customer        string -> object
> ! data.payment.discount        null -> object
> ```
>
> The tool that does this is hookreel, which I wrote. It is a local proxy that records deliveries and can replay
> them. It is open source: https://github.com/UjwalAKrishna/hookreel
>
> [what you use it for, in your own words]

### r/django

Check the subreddit's self-promotion rules first.

**Title:** Testing a Django webhook view repeatedly without re-triggering the event

> While changing a webhook view you usually want the same request again. You can run a proxy in front of
> `runserver` that records it once and resends it:
>
> ```
> uvx hookreel listen --to http://localhost:8000
> hookreel replay 1
> ```
>
> The body bytes and headers are sent as recorded, so signature verification still runs as written, unless it
> rejects old timestamps. Your tunnel's host name arrives in `X-Forwarded-Host`, and `Host` is set to the local
> target.
>
> I wrote the tool; it is open source: https://github.com/UjwalAKrishna/hookreel

## X

1. Working on a webhook handler? Record the event once and replay it as often as you need.
   hookreel is a small local proxy for that. Open source. #webhooks #devtools
2. Start it in front of your app: `uvx hookreel listen --to http://localhost:8000`
   Point your tunnel at port 4040. Every request and response is saved to a SQLite file. #Python
3. `hookreel replay 14` sends delivery 14 again, with the recorded bytes and headers. No dashboard clicking.
4. `hookreel diff 14 19` shows which JSON fields were added, removed or changed type. Array length and order are
   ignored. #API
5. What it is not: a tunnel, a cloud service or a signature generator. No account. Python standard library only.
6. Demo and source:
   https://hookreel.pages.dev
   https://github.com/UjwalAKrishna/hookreel
   #opensource #webdev

## LinkedIn

> Webhook handlers are awkward to develop locally: the input comes from someone else's system, on their schedule.
>
> I built hookreel to make that input repeatable. It is a local reverse proxy that records each delivery, replays
> it on demand and compares the JSON structure of two deliveries, so a renamed field or a changed type is visible
> at once.
>
> The design is deliberately small: Python standard library only, one SQLite file on your machine, no account. It
> does not replace your tunnel, and it does not generate signatures.
>
> [a short note on your own motivation]
>
> Source and demo: https://github.com/UjwalAKrishna/hookreel
>
> #opensource #webhooks #developertools #python

## Free directories

Verify before submitting: that the site is still active, accepts this kind of project and is free to list on.

| Directory | Note |
| :-- | :-- |
| AlternativeTo | verify before submitting |
| SaaSHub | verify before submitting |
| LibHunt | verify before submitting |
| DevHunt | verify before submitting |
| Uneed | verify before submitting |
| Peerlist Launchpad | verify before submitting |
| StackShare | verify before submitting |
| Open Hub | verify before submitting |
| Console.dev (newsletter that reviews developer tools) | verify before submitting |
| PyCoder's Weekly (newsletter with link submissions) | verify before submitting |

## Awesome lists

Read each list's contribution guide first. Some require a minimum project age or popularity.

| Repository | Section | Note |
| :-- | :-- | :-- |
| `realadeel/awesome-webhooks` | Development Tools | verify before submitting |
| `TheJambo/awesome-testing` | API Testing | verify before submitting |
| `toolleeo/awesome-cli-apps-in-a-csv` | Web development | verify before submitting; entries go in the CSV data |
| `vinta/awesome-python` | Debugging Tools | verify before submitting; selective, so wait until the project has users |
