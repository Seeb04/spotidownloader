# Ninaman Downloader Website (Vercel) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the desktop-only Ninaman Downloader into the same dark neutral/purple single-page website, deployed on Vercel, with browser downloads and no WebView2, pywebview, installer, or local-folder dependency.

**Architecture:** Vercel serves a static build of the existing HTML/CSS/JS from `public/` and injects the worker URL through a generated `config.js`. A single portable Python container runs the existing `JobManager` plus yt-dlp, spotDL, FFmpeg and QuickJS behind a small web-mode HTTP API. The worker owns per-client jobs, stores finished files under a temporary job directory, delivers them through tokenized browser downloads (single file or ZIP), and deletes them after 30 minutes or the storage cap. Recent history stays in browser `localStorage`; logs save as browser downloads. Vercel Functions do **not** run the downloader because long-running yt-dlp/spotDL/FFmpeg jobs, writable temp files and native binaries do not fit serverless functions.

**Tech Stack:** Static HTML/CSS/JS, Python 3.11 `ThreadingHTTPServer` with yt-dlp/spotDL/FFmpeg/QuickJS, Docker, Vercel static build (`node scripts/build_web.mjs`), Playwright.

**Spec:** User request (2026-12-17): completely revamp the app into a website that looks the same, deploys on Vercel, and removes the platform dependency.

## Global Constraints

- Keep the current dark neutral/purple palette, plain copy, layout, preview panel, batch mode, download cards, progress, logs, recent history and cover-art behavior. No marketing copy.
- Downloaded files still start with `NinamanInititated` and keep embedded metadata/cover art.
- The deployed site must not include WebView2, pywebview, pythonnet, installers, local folder pickers, or server filesystem paths.
- Vercel hosts only the static frontend. The download worker is one Linux container deployable to any container host (Fly.io/Railway/Render/VPS) using the same repo and Dockerfile.
- Browser-facing job behavior: per-browser client id, owner-scoped job access, max 2 active jobs per client, existing global limit 5, existing batch limit 5, job/file TTL 30 minutes, browser-delivered file or ZIP downloads.
- Web v1 uses in-memory worker jobs and temporary `/tmp` files; no database, object storage, accounts, or multiple worker replicas.
- All destructive or temporary file operations stay inside the configured `JOB_ROOT`; never trust client-supplied `output_dir` or file paths in web mode.
- `NINAMAN_API_URL` is the only frontend build-time API setting; worker secrets and limits live in worker environment variables only.
- No sign-ins, accounts, or access codes: the site is open to everyone. A random browser-local `X-Client-Id` is generated automatically only to isolate/resume that browser's own jobs, never as a login. Automatic backend limits (concurrency, TTL, storage/rate caps) are invisible until hit and show plain error copy.
- Do not create or touch accounts on Vercel/Fly/Railway during implementation without the user's login or approval.

## Review Focus

- A second browser/client must never read, cancel, or download another client's job, even when it guesses a job id.
- Unicode, spaces, `#`, `%` and apostrophes in titles/files must produce valid `Content-Disposition` and ZIP filenames without path traversal.
- A completed download clicked after TTL/storage eviction must fail with a plain "no longer available" message, not crash or hang the page.
- A long playlist/multi-file job must produce one valid ZIP with all files; a failed archive must not corrupt the original files.
- When the worker is unreachable or restarts, the page must show plain network/job-unavailable errors, clear stale state, and not leak orphan files past TTL.

---

### Task 1: Web worker mode, per-client isolation, and temporary job storage

**Files:**
- Modify: `cadence/jobs.py`
- Modify: `cadence/server.py`
- Create: `cadence/web_worker.py`
- Modify: `tests/test_jobs.py`
- Create: `tests/test_web_api.py`

**Interfaces:**
- `WebConfig` dataclass in `cadence/server.py`: `allowed_origins: tuple[str, ...]`, `job_root: Path`, `job_ttl_seconds: int = 1800`, `max_active_per_client: int = 2`; method `origin_allowed(origin: str) -> bool` supports exact origins and `https://*.vercel.app` wildcard.
- `create_server(port=0, host="127.0.0.1", *, web_dir=None, store=None, manager=None, verbose=False, web_config: WebConfig | None = None)` keeps existing desktop behavior when `web_config` is `None`.
- `JobManager(store, runner=None, *, job_output_root: Path | None = None, job_ttl_seconds: int | None = None, max_active_per_client: int | None = None)`.
- `JobManager` updates: `create_job(..., output_dir=None, client_id=None)`, `create_batch_jobs(..., output_dir=None, client_id=None)`, `get_job(job_id, after=0, client_id=None)`, `cancel_job(job_id, client_id=None)`, `active_job_ids_for(client_id: str) -> list[str]`, `cleanup_expired(now: float | None = None) -> int`.
- `cadence/web_worker.py`: `load_web_config(environ: Mapping[str, str]) -> WebConfig`, `main() -> int`; env `PORT=8000`, `ALLOWED_ORIGINS` comma-separated, `JOB_ROOT=/tmp/ninaman-web`, `JOB_TTL_SECONDS=1800`, `MAX_ACTIVE_PER_CLIENT=2`.
- Web mode API behavior: require `X-Client-Id` matching `^[A-Za-z0-9_-]{8,64}$` on all `/api/*` except `/api/health` and `/api/thumbnail`; CORS allow headers `Content-Type, X-Client-Id` and methods `GET, POST, OPTIONS`; `OPTIONS` returns 204. Keep desktop routes `/api/pick-folder`, `/api/reveal`, `/api/settings` POST/reset, `/api/clear-history`, `/api/jobs/<id>/log` at 404 in web mode. `GET /api/settings` in web mode returns settings shaped like existing payload with client-scoped `active_job_ids`, `recent: []`, `output_dir: ""`, `destination_choice: "ask"`.
- In web mode every job gets `<job_output_root>/<job_id>`, ignores request `output_dir`, skips server recent persistence, and never puts the server path in job `detail` (single file -> filename, multiple -> `N files ready`). Per-client limit raises `AppError("CLIENT_LIMIT", ..., status=429)`; existing 5-job global/batch limits remain.

- [ ] **Step 1: Write failing tests** in `tests/test_web_api.py` and `tests/test_jobs.py`: `test_web_mode_isolates_jobs_by_client` (client A sees own job; client B gets 404 for job/cancel and empty active ids), `test_web_mode_disables_desktop_routes`, `test_web_mode_cors_preflight` (allowed origin headers and disallowed origin no ACAO), `test_web_mode_per_client_limit_and_global_limit` (`CLIENT_LIMIT` at third active job for A, B still allowed), `test_web_jobs_use_temp_dirs_and_cleanup_expired` (ignored `output_dir`, unique dirs, `cleanup_expired` removes finished dir/memory, active stays, detail has no root path).
- [ ] **Step 2: Run tests and confirm failure** with `.venv\Scripts\python.exe -m unittest tests.test_web_api tests.test_jobs`.
- [ ] **Step 3: Implement** internal owner/finished-time maps in `JobManager`, per-job dir allocation, client filtering, cleanup + prune directory deletion, web-mode checks/CORS/preflight/headers and client header parsing in `server.py`, and env-driven worker startup + background cleanup thread in `web_worker.py`.
- [ ] **Step 4: Run tests** and verify PASS; run existing API/job tests too.
- [ ] **Step 5: Commit** `git add cadence/jobs.py cadence/server.py cadence/web_worker.py tests/test_jobs.py tests/test_web_api.py` and commit.

---

### Task 2: Tokenized browser file and ZIP downloads

**Files:**
- Modify: `cadence/jobs.py`
- Modify: `cadence/server.py`
- Modify: `tests/test_jobs.py`
- Modify: `tests/test_web_api.py`

**Interfaces:**
- `JobManager.download_payload(job_id: str, client_id: str | None) -> dict[str, Any] | None`: for an owned completed job with existing files returns `{"filename": str, "kind": "file" | "zip", "count": int, "token": str}`; token is random per job stored internally.
- `JobManager.prepare_download(job_id: str, token: str) -> tuple[Path, str, str] | None`: validates token and completed job, returns `(path, download_name, content_type)`; single file returns its path/name; multiple files lazily creates `<job_output_root>/<job_id>/NinamanDownloader.zip` containing basenames and returns `application/zip`; missing/expired/invalid returns `None`; resolved paths must stay inside the job dir.
- `CadenceHandler._web_snapshot(snapshot, client_id)` used by web GET job and POST job/batch responses: adds `download: {"url": "/api/jobs/<id>/download?token=<token>", "filename": ..., "kind": ..., "count": ...}` for completed owned jobs, removes `output_dir`, replaces `files` with basenames; returns no download metadata for other clients.
- `GET /api/jobs/<id>/download?token=...` (and HEAD) in web mode: token capability required instead of client header; streams chunked with `Content-Length`, safe RFC 5987 `Content-Disposition: attachment`, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`; invalid/expired returns 404 `AppError("DOWNLOAD_NOT_FOUND", "That download is no longer available", ..., status=404)`.

- [ ] **Step 1: Write failing tests**: `test_single_file_download_headers_and_body`, `test_unicode_and_special_filenames_download_safely` (spaces/apostrophe/`#`/non-ASCII), `test_multi_file_job_download_is_zip` (ZIP names and bytes match), `test_bad_token_and_expired_download_return_404`, `test_web_snapshot_hides_paths_and_only_owner_gets_download_url`, and `test_head_download_has_no_body`.
- [ ] **Step 2: Run tests and confirm failure.**
- [ ] **Step 3: Implement** download token generation/maps, `download_payload`, `prepare_download` with safe ZIP creation/caching, snapshot sanitization, streaming download route + HEAD handling, and error copy.
- [ ] **Step 4: Run tests** and verify PASS.
- [ ] **Step 5: Commit** Task 2 files.

---

### Task 3: Frontend web adaptation and Vercel static build

**Files:**
- Modify: `cadence/web/index.html`, `cadence/web/styles.css`, `cadence/web/app.js`
- Create: `scripts/build_web.mjs`, `vercel.json`
- Modify: `.gitignore`
- Modify: `tests/test_ui_contract.py`
- Create: `tests/test_web_build.py`

**Interfaces:**
- `scripts/build_web.mjs` (Node ESM, built-ins only): clears `public/` (or `NINAMAN_OUTPUT_DIR` for tests), copies `index.html` to `public/index.html`, copies `app.js`, `styles.css`, `favicon.svg` to `public/assets/`, writes `public/config.js` as `window.NINAMAN_CONFIG = {"apiBase": "<trimmed NINAMAN_API_URL or http://127.0.0.1:8000>"};`.
- `index.html` loads `<script src="/config.js"></script>` before `app.js`; remove Output folder bar, destination prompt, Save to/destination row, batch destination text, and folder-related icons/actions. Job actions use `id="download-file-btn"` with label **Download**; logs keep **Copy log** / **Save to file**. No sign-in or access-code UI is added.
- `vercel.json`: `buildCommand: "node scripts/build_web.mjs"`, `outputDirectory: "public"`, plus security headers CSP allowing self scripts/styles and `connect-src/img-src` HTTPS worker plus localhost dev; `.gitignore` adds `public/` and `.vercel/`.
- `app.js`: `apiBase` helper prefixes `/api/...` and thumbnail URLs; generate/persist `X-Client-Id` in `localStorage` key `ninaman.client.v1` (in-memory fallback), send header on every API request. Remove all destination/folder/pick-folder/reveal/settings/destination-prompt logic and output paths; requests send no `output_dir`. On completed job snapshot, `download` action opens `apiUrl(download.url)` through an anchor click (single file or ZIP). Save log creates a `Blob` with `NinamanDownloader-log-<jobid>.log` and triggers browser download; toast says `Log saved: <filename>`. Recent history is stored/cleared in `localStorage` key `ninaman.history.v1` from terminal job snapshots and rendered on load; no server recent/clear endpoints. Load initial active ids from `GET /api/settings` as today.
- `styles.css` keeps existing palette tokens and responsive layout; delete unused destination/output-bar/prompt styles and history action icon styling if removed; no new marketing copy.

- [ ] **Step 1: Write failing tests**: `tests/test_ui_contract.py` bans `pick-folder`, `/api/reveal`, `destination-prompt`, `output-folder-path`, `open-folder-btn`, `Choose a destination folder`, `Output folder:`, `/api/clear-history`, and requires `NINAMAN_CONFIG`, `apiBase`, `X-Client-Id`, `download-file-btn`, `download.url`, `Blob`, `NinamanDownloader-log-`, `ninaman.history.v1`, `NinamanInititated`; palette/plain-copy tests stay. `tests/test_web_build.py` runs `node scripts/build_web.mjs` with temp output and asserts `config.js` exact content, asset locations, and index script order (skip if node absent).
- [ ] **Step 2: Run targeted tests and confirm failure.**
- [ ] **Step 3: Implement** markup/CSS/JS cleanup, browser download + local history + local log saving, and the build/vercel files.
- [ ] **Step 4: Run tests** and `node --check cadence\web\app.js`; verify PASS.
- [ ] **Step 5: Commit** Task 3 files.

---

### Task 4: Playwright end-to-end web checks

**Files:**
- Create: `tests/test_web_ui_e2e.py` (skipped unless Playwright is installed; test fixture starts the web worker with a fake inspect/runner and a static HTTP server for generated `public/`)
- Modify: none unless the checks reveal bugs.

**Interfaces:**
- Fixture generates `public/` with `NINAMAN_API_URL` pointing at the temporary web worker origin, serves `public/` from a separate origin, and drives Chromium; fake runner writes real bytes into per-job dirs. Tests use `expect_download()` for browser downloads.

- [ ] **Step 1: Write failing E2E tests** covering: single inspect -> complete -> **Download** yields a file whose bytes match and whose name starts `NinamanInititated`; **Save to file** log triggers `.log` download with expected text; **Copy log** works with clipboard permission; **Recent downloads** persists after reload and **Clear** empties it; batch two links -> both cards download; failed job hides Download and Try again retries; worker-unreachable page shows plain error; desktop/tablet/mobile screenshots/layout have no horizontal overflow, no JS errors, and no folder controls.
- [ ] **Step 2: Run E2E tests and confirm failure** on missing web behavior; fix implementation issues if any.
- [ ] **Step 3: Re-run E2E + unit suite** until all pass.
- [ ] **Step 4: Commit** `tests/test_web_ui_e2e.py` and any fixes.

---

### Task 5: Automatic rate limits and storage cap (no user accounts)

**Files:**
- Modify: `cadence/server.py`, `cadence/web_worker.py`, `cadence/jobs.py`
- Modify: `tests/test_web_api.py`, `tests/test_jobs.py`, `tests/test_web_ui_e2e.py`

**Interfaces:**
- `WebConfig` adds `inspect_rate_limit: int = 30`, `jobs_rate_limit: int = 10`, `rate_window_seconds: float = 60.0`, `max_stored_bytes: int = 2 * 1024**3`; env `INSPECT_RATE_LIMIT`, `JOBS_RATE_LIMIT`, `MAX_STORED_BYTES`. No access code, login, or auth UI exists.
- `CadenceServer.allow_action(client_id: str, bucket: str) -> bool` in-memory sliding-window limiter; `/api/inspect` and job/batch creation return 429 `RATE_LIMITED` with plain copy (**"Slow down for a moment and try again."**) when exceeded. Tests inject/mock `cadence.server.time.monotonic`.
- `JobManager.enforce_storage_limit(max_bytes: int) -> int` removes oldest finished non-active jobs/dirs until stored bytes fit; cleanup thread calls `cleanup_expired` then `enforce_storage_limit`.
- Existing toast/inline error surfaces display rate-limit and expired-download errors; the normal page never asks for an access code.

- [ ] **Step 1: Write failing tests**: `test_rate_limits_per_client_and_reset_after_window`, `test_storage_limit_evicts_oldest_finished_jobs_only`; E2E `test_rate_limit_error_is_plain_toast` and TTL-expired download error toast.
- [ ] **Step 2: Run tests and confirm failure.**
- [ ] **Step 3: Implement** limiter and storage enforcement in the cleanup thread; keep the UI free of sign-in or gate controls.
- [ ] **Step 4: Run unit + E2E suites** and verify PASS.
- [ ] **Step 5: Commit** Task 5 files.

---

### Task 6: Linux worker container and live provider smoke test

**Files:**
- Create: `requirements-web.txt`, `Dockerfile`, `.dockerignore`, `deploy/fly.toml`
- Modify: `scripts/fetch_quickjs.py` only if a Linux fetch path is added; otherwise install pinned QuickJS in the Docker builder stage.
- Modify: `README.md` worker/container section.

**Interfaces:**
- `requirements-web.txt` contains `yt-dlp>=2025.1.15`, `spotdl>=4.5.0,<5`, `mutagen>=1.47` (no pywebview/pythonnet).
- Multi-stage `Dockerfile`: builder compiles/installs QuickJS-NG `v0.18.0` to `/usr/local/bin/qjs` (license copied), runtime `python:3.11-slim` installs `ffmpeg`/`ffprobe` in PATH, pip-installs `requirements-web.txt`, copies `cadence/`, exposes port `8000`, runs `python -m cadence.web_worker`. Add healthcheck `GET /api/health`. `.dockerignore` excludes `.venv`, `.git`, `vendor`, `dist`, `build`, `public`, caches.
- `deploy/fly.toml`: single machine, internal port 8000, memory 2 GB, auto-stop disabled so jobs/TTL cleanup stay running; env placeholders for `ALLOWED_ORIGINS`, `JOB_ROOT=/tmp/ninaman-web`, `JOB_TTL_SECONDS=1800`.
- Worker uses `find_ffmpeg()`/`find_ffprobe()`/`find_quickjs()` from PATH; no Windows vendor paths required.

- [ ] **Step 1: Verify Linux runtime resolution** with image build: `docker build -t ninaman-web-worker .`; run container with test env; `GET /api/health` reports `all_ready: true` and all tools available.
- [ ] **Step 2: Run live worker checks** against container on local host: inspect + download YouTube audio MP3 and video MP4, Spotify track MP3/FLAC (or supported), batch two sources, single + multi-file ZIP download, cancel/retry, verify `NinamanInititated` names, metadata/cover art, CORS, and TTL cleanup with a short `JOB_TTL_SECONDS=5`; record image size/startup in README.
- [ ] **Step 3: Record provider-IP risk and fallback**: if cloud/container IP triggers YouTube/Spotify checks, document the plain error and note cookies/proxy as a separate follow-up rather than weakening tests.
- [ ] **Step 4: Commit** container/deploy files and README section.

---

### Task 7: Vercel deployment, cutover, and documentation

**Files:**
- Modify: `README.md`, `.gitignore` (verify `public/`, `.vercel/` ignored), `vercel.json` if header/CSP fixes are needed.
- Retire from the web branch after website verification (keep in git history/tag `desktop-v3.0.0`): desktop-only runtime/build files such as `app.py`, `cadence/desktop.py`, `cadence/cli.py`, `cadence/system.py`, `installer/`, `NinamanDownloader.spec`, desktop tests and setup/build scripts; remove desktop imports/routes from `server.py` if they are no longer needed.
- Create: none required beyond `README.md` deploy instructions; Vercel/Fly projects live in the user's accounts.

**Interfaces / deployment contract:**
- Vercel project: root = repo root, build command `node scripts/build_web.mjs`, output `public`, env `NINAMAN_API_URL=https://<worker-domain>` (no trailing slash); production + preview domains allowed in worker `ALLOWED_ORIGINS` (e.g. `https://<site>.vercel.app,https://*.vercel.app`).
- Worker env: `PORT`, `JOB_ROOT=/tmp/ninaman-web`, `JOB_TTL_SECONDS=1800`, `ALLOWED_ORIGINS`, optional rate/storage envs. No auth/access-code env exists.
- README covers local dev (`python -m cadence.web_worker` + `node scripts/build_web.mjs` + static server), Vercel/Fly deploy, env table, browser-download behavior, 30-minute expiry/local history, and explicitly notes no WebView2/pywebview/installer.
- Actual `vercel`/worker account login is needed from the user before production deployment; if CLI auth is available, run deploy/preview and verify on the real HTTPS URLs; otherwise leave exact commands and dashboard steps.

- [ ] **Step 1: Rewrite README** for the website architecture, local dev, worker container, Vercel setup, env vars, limits, and removed desktop dependency; update test count.
- [ ] **Step 2: Run full offline suite** (`python -m unittest discover -s tests -t .` both environments), `node --check cadence/web/app.js`, `node scripts/build_web.mjs`; verify PASS.
- [ ] **Step 3: Deploy preview** after user login/approval: set Vercel env, deploy worker container, add worker domain/CORS, deploy Vercel project; smoke test real HTTPS site (single YouTube/Spotify, batch, browser download, logs, recent clear, mobile layout, no console/CORS/CSP errors) with no sign-in or access-code prompt.
- [ ] **Step 4: Cut over**: tag current desktop release, remove retired desktop files/tests from web branch after approval, commit, push `main`, confirm production URL works; keep installer binaries only in release history, not in the website deployment.
- [ ] **Step 5: Final verification** against production URL and worker health; report URLs, test results, image/installer sizes, any provider/account caveats.

---

## Self-Review Notes

- All user-visible desktop dependencies are covered: folder picker/save-to/prompt/reset/reveal removed in Task 3; open-folder replaced by browser Download in Task 3; logs no longer write server files in Task 3.
- Vercel constraint is explicit: frontend static on Vercel, worker in Task 6 container; no serverless FFmpeg assumption.
- Cross-client isolation, Unicode downloads, TTL expiry, ZIP files, worker outages and storage growth are each pinned by tests in Tasks 1, 2, 4, 5.
- Execution still needs user approval on worker host (Fly.io/Railway) and Vercel/worker account login before the production deploy step.
