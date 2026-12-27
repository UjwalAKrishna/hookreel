# Demo media

These scripts record a real hookreel session and build the demo video, GIF and social card from it.

Requirements: Node 20 or later, `ffmpeg` and `ffprobe` on PATH, and hookreel installed in `.venv`
(`pip install -e .`). To use another interpreter, set `PYTHON` to its full path.

Set up once, from this folder:

```sh
npm install
npx playwright install chromium
```

To reuse an existing Playwright install, set `PLAYWRIGHT_DIR` to the folder that contains its `node_modules`.

## Regenerate

From this folder:

```sh
npm run capture
npm run record
npm run og
```

| Command | Writes |
| --- | --- |
| `capture` | `website/demo-data.json` |
| `record` | `assets/demo.mp4`, `assets/demo.gif` |
| `og` | `assets/og-preview.png` |

`capture` starts `examples/receiver.py` and `hookreel listen` on free ports with a temporary database, posts
the two example payloads through the proxy, then runs `list`, `replay 1` and `diff 1 2`. The output is saved as
printed, except that the port numbers are shown as the defaults, 4040 and 8000.

`record` runs in real time, so it takes a little longer than the video. It fails if the video is not 30-60 s
long, or if `demo.mp4` or `demo.gif` is over its size limit (10 MB and 5 MB).

Captions and timings are in `capture.mjs`. To check the planned length without recording, run
`npm run record -- --estimate`.

`terminal-player.js` and `terminal-player.css` are also in `website/`. Keep the copies identical.
