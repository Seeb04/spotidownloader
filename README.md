# Ninaman Downloader

A web music and video downloader for Spotify, YouTube, SoundCloud, Vimeo and the other sites yt-dlp supports. The interface is the same dark neutral/purple single-page app, served as a static website on Vercel and backed by a small Python worker container. Finished media downloads through the browser as a file or ZIP; there is no WebView2, pywebview, installer, folder picker or Windows runtime dependency.

## Architecture

- **Site (`cadence/web/`)** - plain HTML, CSS and JavaScript. `node scripts/build_web.mjs` copies it into `public/` and writes `config.js` with the worker URL. Vercel serves `public/`.
- **Worker (`cadence/web_worker.py`)** - one Python 3.11 HTTP process using the existing `JobManager`, yt-dlp, spotDL, FFmpeg/ffprobe and QuickJS. It handles inspection, single and batch jobs, cancel/retry, job polling, browser downloads, TTL cleanup, rate limits and the storage cap.
- **No server-side accounts or history** - each browser gets a random local client id for job ownership and resume. Recent downloads live in `localStorage`; logs are copied or saved locally with a browser download.
- **No WebView2/pywebview/installer** - the deployment uses only standard browser APIs and the worker API. The old desktop app source is preserved at git tag `desktop-v3.0.0`.

## How it works

1. Paste a link or click **Paste**, then click **Inspect** (or Enter). The **Supported sites** dropdown lists popular services; yt-dlp covers thousands more.
2. Choose Audio/Video, format and quality. Spotify links are audio only.
3. Click **Download**. The Download panel shows stages, percentage, speed, time left, track state, errors and logs.
4. When the job completes, click **Download** to save the file through the browser. Playlists and other multi-file jobs download as one ZIP. The worker keeps finished files for 30 minutes, so a link used after expiry shows a plain "no longer available" message.
5. **Copy log** copies the formatted log; **Save to file** downloads `NinamanDownloader-log-<jobid>.log`. Recent downloads and format/quality preferences stay in the browser; **Clear** removes local history.

Batch mode works as before: use the **+** menu and **Batch download** to add up to five link slots, inspect each link, then **Download all**. Batch cards each get their own progress, log, **Download**, **Cancel download**, **Try again** and **Dismiss** actions.

### Limits

- Up to 2 active single jobs per browser client, or one batch of up to 5 links when idle; 5 active jobs globally.
- 30-minute job/file expiry, cleaned up by the worker (orphan folders from a restart are removed at startup).
- 30 inspections, 10 job/batch starts and 120 thumbnail loads per client IP per minute by default; excess requests show a plain "Slow down for a moment and try again." error.
- 2 GB default stored-file cap; the oldest finished jobs are evicted first.
- Thumbnails only load from known media CDN hosts; other preview images fall back to the title monogram.

## Local development

Install Python 3.11+ and Node.js. FFmpeg/ffprobe and QuickJS must be on `PATH` (the container installs them), or use the Docker image below.

```powershell
python -m pip install -r requirements-web.txt
# optional browser tests: python -m pip install playwright && python -m playwright install chromium

# terminal 1: optionally set a local job folder, then start the worker on http://127.0.0.1:8000
$env:JOB_ROOT = "$env:TEMP\ninaman-web"
python -m cadence.web_worker

# terminal 2: build and serve the static site
node scripts/build_web.mjs
python -m http.server 3000 --directory public
```

Open `http://127.0.0.1:3000`. The default worker origin is `http://127.0.0.1:8000`; the default allowed browser origin is `http://127.0.0.1:3000` and `http://localhost:3000`. Set `NINAMAN_API_URL` before `node scripts/build_web.mjs` to point the built site at a different worker.

## Deployment (Vercel + Render, no Docker)

### 1. Worker on Render

Push this repo to GitHub, then in the Render Dashboard create a **New → Web Service** from the repo (or **New → Blueprint** to apply the included `render.yaml`).

- Runtime/Language: **Python 3**
- Build Command: `python scripts/render_build.py && pip install -r requirements-web.txt`
- Start Command: `python -m cadence.web_worker`
- Health check path: `/api/health`
- Python version: `3.11.9` (`PYTHON_VERSION` env var; also pinned by `.python-version`)
- Environment variables:
  - `JOB_ROOT=/tmp/ninaman-web`
  - `JOB_TTL_SECONDS=1800`
  - `MAX_ACTIVE_PER_CLIENT=2`
  - `ALLOWED_ORIGINS=https://*.vercel.app` (or your exact Vercel URL plus preview pattern)
  - Optional limits: `INSPECT_RATE_LIMIT=30`, `JOBS_RATE_LIMIT=10`, `THUMBNAIL_RATE_LIMIT=120`, `MAX_STORED_BYTES=2147483648`

`scripts/render_build.py` downloads the pinned Linux `ffmpeg`/`ffprobe` (BtbN GPL 9.1 build) and QuickJS-NG `v0.18.0` into `vendor/`, verifying both SHA-256 hashes, so no Docker or `apt` step is needed. Render runs the worker on `python -m cadence.web_worker`, binding to the provided `PORT` on `0.0.0.0`. Copy the deployed service URL, e.g. `https://<service>.onrender.com`.

`render.yaml` in the repo root contains these same settings for Render Blueprint deploys; after creation confirm `PYTHON_VERSION`, `ALLOWED_ORIGINS` and the instance plan in the Render Dashboard.

### 2. Vercel static site

Import the same GitHub repo into Vercel and use these project settings:

- Root directory: repository root
- Framework preset: **Other**
- Build command: `node scripts/build_web.mjs` (also in `vercel.json`)
- Output directory: `public`
- Environment variable: `NINAMAN_API_URL=https://<service>.onrender.com` (no trailing slash)

Deploy. Then update Render's `ALLOWED_ORIGINS` to include your Vercel production domain (for example `https://<site>.vercel.app,https://*.vercel.app`) and let the worker redeploy. No access code, login or account setup is required; the site is open to everyone. There is no `WEB_ACCESS_CODE` variable.

### Optional container deployment

`Dockerfile` and `fly.toml` remain in the repo for container hosts, but are not needed for Render. The Dockerfile uses the same pinned QuickJS/FFmpeg setup for Linux.

### Worker environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `PORT` | `8000` | Worker listen port (most hosts set this) |
| `HOST` | `0.0.0.0` | Worker bind address |
| `JOB_ROOT` | `/tmp/ninaman-web` | Temporary job files, config and cleanup root |
| `JOB_TTL_SECONDS` | `1800` | Finished job/file retention |
| `ALLOWED_ORIGINS` | `http://127.0.0.1:3000,http://localhost:3000` | Comma-separated browser origins; `https://*.vercel.app` wildcard supported |
| `MAX_ACTIVE_PER_CLIENT` | `2` | Concurrent active single jobs per browser client; one idle batch may fill up to 5 slots |
| `INSPECT_RATE_LIMIT` | `30` | Inspections per client IP per minute |
| `JOBS_RATE_LIMIT` | `10` | Job/batch starts per client IP per minute |
| `THUMBNAIL_RATE_LIMIT` | `120` | Thumbnail loads per client IP per minute |
| `MAX_STORED_BYTES` | `2147483648` | Stored job-file cap in bytes |

### Provider note

The worker downloads from a server/container IP. YouTube or Spotify may occasionally challenge or block datacenter IPs with bot checks; the job shows the plain error from the downloader. Cookies or a proxy for provider access are not part of this version.

## Tests

The offline suite uses only the standard library and needs no internet connection:

```powershell
python -m unittest discover -s tests -t .
.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

The 118 tests cover URL validation, error classification, Spotify embed parsing, job lifecycle/cancellation/concurrency, per-client isolation, browser downloads (single, Unicode names, ZIP including duplicate names and non-blocking archive creation), TTL/orphan cleanup, storage eviction, IP rate limits, thumbnail host/rate limits, batch rollback and 3-link batches, web worker config, Render build extraction, metadata/cover-art embedding, yt-dlp hooks (including QuickJS wiring for inspect and downloads), FFmpeg/QuickJS discovery, static build output and UI/palette/copy contracts. The 7 Playwright end-to-end browser tests run when Playwright is installed (as in the global Python environment) and are skipped otherwise.

Live checks performed against the worker on this machine: health reported `all_ready: true`; YouTube audio MP3 (19 s "Me at the zoo" with tags and cover art), YouTube video MP4 360p, Spotify MP3 ("Money For Nothing - Remastered 1996" with tags and cover art), a YouTube + Spotify batch, and short-TTL expiry/cleanup all passed. `scripts/render_build.py` downloaded and SHA-verified the pinned Linux FFmpeg/ffprobe and QuickJS binaries successfully. The Render service itself has not been deployed yet, so the Render Linux runtime and first cloud-IP download should be smoke-tested after deployment. Multi-file ZIP delivery and cancel/retry paths are covered by automated tests.

## Files

```text
cadence/
  web_worker.py            Worker entrypoint and cleanup loop
  server.py                HTTP API, CORS, per-client access, downloads, rate limits
  jobs.py                  Job lifecycle, temp dirs, ZIP downloads, TTL/storage cleanup
  downloader.py            yt-dlp/spotDL engines, inspection, FFmpeg/QuickJS discovery
  metadata.py              iTunes metadata enrichment and mutagen embedding
  spotify.py               Spotify embed reader and spotDL Song builder
  config.py                JSON config store for worker runtime
  errors.py                AppError and friendly error classification
  utils.py                 URL normalisation, source detection, formatting
  web/
    index.html             Page markup
    styles.css             Dark neutral/purple theme
    app.js                 Frontend state, polling, browser downloads, local history
    favicon.svg
scripts/build_web.mjs      Builds public/ and generated config.js
scripts/render_build.py    Fetches pinned Linux FFmpeg/ffprobe and QuickJS for Render
render.yaml                Render Blueprint for the native Python worker
.python-version            Pins Python 3.11.9 for Render
Dockerfile                 Optional Linux worker image
requirements-web.txt       Worker Python dependencies
fly.toml                   Optional single-machine Fly.io worker config
vercel.json                Vercel static build, output and security headers
tests/                     Offline unit tests and Playwright web tests
```

`public/` is generated by the build; `dist/`, `vendor/` and `.venv/` are local artifacts ignored by Git.
