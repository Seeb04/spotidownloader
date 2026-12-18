"""Local HTTP server: JSON API, thumbnail proxy and the web interface."""

from __future__ import annotations

import copy
import json
import logging
import mimetypes
import re
import threading
import time
import traceback
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from . import APP_NAME, __version__
from .config import DESTINATION_CHOICES, ConfigStore
from .downloader import fetch_image, get_health, inspect_link
from .errors import AppError
from .jobs import JobManager
from .system import pick_folder, reveal_in_folder

LOGGER = logging.getLogger("cadence.server")

_MAX_BODY_BYTES = 1_000_000
_CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; connect-src 'self'; font-src 'self'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
_ASSET_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".html": "text/html; charset=utf-8",
}
_CLIENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_WEB_CLIENT_EXEMPT_PATHS = ("/api/health", "/api/thumbnail")


def _content_disposition(filename: str) -> str:
    fallback = "".join(
        ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_"
        for ch in str(filename or "download")
    ).strip() or "download"
    encoded = quote(str(filename or "download"), safe="")
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"


@dataclass(frozen=True)
class WebConfig:
    allowed_origins: tuple[str, ...]
    job_root: Path
    job_ttl_seconds: int = 1800
    max_active_per_client: int = 2
    inspect_rate_limit: int = 30
    jobs_rate_limit: int = 10
    rate_window_seconds: float = 60.0
    max_stored_bytes: int = 2 * 1024**3

    def origin_allowed(self, origin: str) -> bool:
        if not origin:
            return False
        try:
            parsed = urlsplit(origin)
        except ValueError:
            return False
        if not parsed.scheme or not parsed.netloc:
            return False
        normalized = f"{parsed.scheme}://{parsed.netloc}"
        for raw_pattern in self.allowed_origins:
            pattern = str(raw_pattern or "").strip().rstrip("/")
            if not pattern:
                continue
            if pattern == normalized:
                return True
            if pattern.startswith("https://*."):
                suffix = pattern[len("https://*") :]
                if parsed.scheme == "https" and parsed.netloc.endswith(suffix) and len(parsed.netloc) > len(suffix):
                    return True
        return False


def default_web_dir() -> Path:
    return Path(__file__).resolve().parent / "web"


def format_job_log(snapshot: dict[str, Any]) -> str:
    job = snapshot.get("job") if isinstance(snapshot.get("job"), dict) else {}
    logs = snapshot.get("logs") if isinstance(snapshot.get("logs"), list) else []
    mode_line = f"{job.get('mode') or ''} / {job.get('format') or ''}"
    if job.get("mode") == "video" and job.get("quality"):
        mode_line += f" / {job.get('quality')}"
    lines = [
        "Ninaman Downloader log",
        f"Job: {job.get('title') or 'Untitled'}",
        f"URL: {job.get('url') or ''}",
        f"Source: {job.get('source_label') or ''}",
        f"Mode: {mode_line}",
        f"Status: {job.get('status') or ''}",
        f"Output folder: {job.get('output_dir') or ''}",
        f"Created: {job.get('created_at') or ''}",
        f"Started: {job.get('started_at') or ''}",
        f"Finished: {job.get('finished_at') or ''}",
    ]
    error = job.get("error") if isinstance(job.get("error"), dict) else None
    if error:
        lines.append(f"Error: {error.get('title') or ''}")
        if error.get("message"):
            lines.append(f"Message: {error['message']}")
        if error.get("hint"):
            lines.append(f"Hint: {error['hint']}")
        if error.get("detail"):
            lines.append(f"Detail: {error['detail']}")
    files = job.get("files") if isinstance(job.get("files"), list) else []
    if files:
        lines.append("Files:")
        lines.extend(f"  {path}" for path in files)
    lines.extend(["", "Log:"])
    for entry in logs:
        if not isinstance(entry, dict):
            continue
        lines.append(f"[{entry.get('time') or ''}] {str(entry.get('level') or 'info').upper()} {entry.get('message') or ''}")
    return "\n".join(lines) + "\n"


class CadenceServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        *,
        manager: JobManager,
        store: ConfigStore,
        web_dir: Path,
        verbose: bool = False,
        web_config: WebConfig | None = None,
    ) -> None:
        super().__init__(address, handler)
        self.manager = manager
        self.store = store
        self.web_dir = web_dir
        self.verbose = verbose
        self.web_config = web_config
        self._rate_lock = threading.Lock()
        self._rate_events: dict[tuple[str, str], list[float]] = {}

    def allow_action(self, client_id: str, bucket: str) -> bool:
        config = self.web_config
        if config is None:
            return True
        limit = config.inspect_rate_limit if bucket == "inspect" else config.jobs_rate_limit
        if limit <= 0:
            return True
        window = float(config.rate_window_seconds)
        now = time.monotonic()
        key = (client_id, bucket)
        with self._rate_lock:
            events = [stamp for stamp in self._rate_events.get(key, []) if stamp > now - window]
            if len(events) >= limit:
                self._rate_events[key] = events
                return False
            events.append(now)
            self._rate_events[key] = events
        return True


class CadenceHandler(BaseHTTPRequestHandler):
    server: CadenceServer
    server_version = f"{APP_NAME}/{__version__}"
    sys_version = ""

    # ── Plumbing ─────────────────────────────────────────────────────────────

    def log_message(self, fmt: str, *args: Any) -> None:
        if getattr(self.server, "verbose", False):
            LOGGER.info("%s - %s", self.address_string(), fmt % args)

    def _web_config(self) -> WebConfig | None:
        return getattr(self.server, "web_config", None)

    def _web_origin(self) -> str | None:
        config = self._web_config()
        if config is None:
            return None
        origin = self.headers.get("Origin") or ""
        return origin if origin and config.origin_allowed(origin) else None

    def _require_web_client_id(self) -> str:
        client_id = (self.headers.get("X-Client-Id") or "").strip()
        if not _CLIENT_ID_PATTERN.fullmatch(client_id):
            raise AppError(
                "CLIENT_ID_REQUIRED",
                "This browser can't start downloads",
                "The page didn't include a valid browser ID.",
                "Reload the page and try again.",
                status=400,
            )
        return client_id

    def _rate_limit_error(self) -> AppError:
        return AppError(
            "RATE_LIMITED",
            "Slow down for a moment and try again.",
            "Too many requests were sent in a short time.",
            "Wait a moment and try again.",
            status=429,
        )

    def _web_snapshot(self, snapshot: dict[str, Any], client_id: str | None) -> dict[str, Any]:
        copied = copy.deepcopy(snapshot)
        job = copied.get("job")
        if not isinstance(job, dict):
            return copied
        job.pop("output_dir", None)
        files = job.get("files")
        if isinstance(files, list):
            job["files"] = [Path(str(item)).name for item in files if isinstance(item, str)]
        job.pop("download", None)
        job_id = str(job.get("id") or "")
        payload = self.server.manager.download_payload(job_id, client_id) if job_id else None
        if payload is not None:
            job["download"] = {
                "url": f"/api/jobs/{job_id}/download?token={payload['token']}",
                "filename": payload["filename"],
                "kind": payload["kind"],
                "count": payload["count"],
            }
        return copied

    def _send_download(self, path: Path, download_name: str, content_type: str) -> None:
        try:
            size = path.stat().st_size
            handle = path.open("rb")
        except OSError as exc:
            raise AppError(
                "DOWNLOAD_NOT_FOUND",
                "That download is no longer available",
                "The file may have expired or been removed.",
                "Start a new download from the link above.",
                status=404,
            ) from exc
        with handle:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Disposition", _content_disposition(download_name))
            origin = self._web_origin()
            if origin is not None:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.end_headers()
            if self.command == "HEAD":
                return
            try:
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def _send_bytes(self, status: int, body: bytes, content_type: str, *, cache: str = "no-store", extra_headers: dict[str, str] | None = None) -> None:
        headers = dict(extra_headers or {})
        origin = self._web_origin()
        if origin is not None:
            headers.setdefault("Access-Control-Allow-Origin", origin)
            headers.setdefault("Vary", "Origin")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8", cache="no-store")

    def _send_error_payload(self, payload: dict[str, Any], status: int) -> None:
        self._send_json(status, {"ok": False, "error": payload})

    def _send_app_error(self, exc: AppError) -> None:
        self._send_error_payload(exc.to_dict(), exc.status)

    def _send_unexpected(self, exc: BaseException) -> None:
        LOGGER.error("Unhandled server error: %s\n%s", exc, traceback.format_exc())
        self._send_error_payload(
            {
                "code": "INTERNAL_ERROR",
                "title": "Something went wrong inside Ninaman Downloader",
                "message": "The app hit an unexpected problem while handling that request.",
                "hint": "Try that again. If it keeps happening, restart Ninaman Downloader.",
            },
            500,
        )

    def _read_json(self) -> dict[str, Any]:
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            return {}
        try:
            length = int(length_header)
        except ValueError as exc:
            raise AppError("BAD_REQUEST", "That request couldn't be read", "The request size was invalid.", "Reload the page and try again.", status=400) from exc
        if length < 0 or length > _MAX_BODY_BYTES:
            raise AppError("REQUEST_TOO_LARGE", "That request is too large", "Ninaman Downloader only accepts small requests from its own interface.", "Reload the page and try again.", status=413)
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise AppError("BAD_REQUEST", "That request couldn't be read", "The app sent data Ninaman Downloader didn't understand.", "Reload the page and try again.", status=400) from exc
        if not isinstance(data, dict):
            raise AppError("BAD_REQUEST", "That request couldn't be read", "The app sent data in an unexpected shape.", "Reload the page and try again.", status=400)
        return data

    # ── HTTP verbs ───────────────────────────────────────────────────────────

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._route_get()
        except AppError as exc:
            self._send_app_error(exc)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as exc:  # pragma: no cover - defensive
            self._send_unexpected(exc)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_OPTIONS(self) -> None:  # noqa: N802
        config = self._web_config()
        if config is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        origin = self.headers.get("Origin") or ""
        self.send_response(204)
        self.send_header("Content-Length", "0")
        if origin and config.origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Client-Id")
            self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._route_post()
        except AppError as exc:
            self._send_app_error(exc)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as exc:  # pragma: no cover - defensive
            self._send_unexpected(exc)

    # ── GET routes ───────────────────────────────────────────────────────────

    def _route_get(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        web_config = self._web_config()
        download_match = re.fullmatch(r"/api/jobs/([A-Za-z0-9_-]+)/download", path)
        client_id: str | None = None
        if (
            web_config is not None
            and path.startswith("/api/")
            and path not in _WEB_CLIENT_EXEMPT_PATHS
            and not download_match
        ):
            client_id = self._require_web_client_id()

        if path in ("/", "/index.html"):
            self._serve_static("index.html")
            return
        if path.startswith("/assets/"):
            name = path[len("/assets/") :]
            self._serve_static(name)
            return
        if path == "/favicon.ico":
            self._serve_static("favicon.svg")
            return

        if path == "/api/health":
            health = get_health()
            payload = {
                "ok": True,
                "app": APP_NAME,
                "version": __version__,
                **health,
            }
            if web_config is None:
                payload["output_dir"] = self.server.store.get_output_dir()
            self._send_json(200, payload)
            return

        if path == "/api/settings":
            if web_config is not None:
                payload = {
                    "ok": True,
                    "app": APP_NAME,
                    "output_dir": "",
                    "destination_choice": "ask",
                    "active_job_ids": self.server.manager.active_job_ids_for(client_id),
                    "recent": [],
                    "version": __version__,
                }
            else:
                payload = self.server.manager.settings_payload()
                payload.update({"ok": True, "app": APP_NAME})
            self._send_json(200, payload)
            return

        if path == "/api/thumbnail":
            values = query.get("url") or []
            image_url = values[0] if values else ""
            data, content_type = fetch_image(image_url)
            self._send_bytes(200, data, content_type, cache="private, max-age=600")
            return

        if download_match and web_config is not None:
            job_id = download_match.group(1)
            token_values = query.get("token") or []
            token = token_values[0] if token_values else ""
            target = self.server.manager.prepare_download(job_id, token)
            if target is None:
                raise AppError(
                    "DOWNLOAD_NOT_FOUND",
                    "That download is no longer available",
                    "The file may have expired or the link is no longer valid.",
                    "Start a new download from the link above.",
                    status=404,
                )
            self._send_download(*target)
            return

        match = re.fullmatch(r"/api/jobs/([A-Za-z0-9_-]+)", path)
        if match:
            job_id = match.group(1)
            after = 0
            if "after" in query:
                try:
                    after = max(0, int(query["after"][0]))
                except (TypeError, ValueError):
                    after = 0
            snapshot = self.server.manager.get_job(job_id, after=after, client_id=client_id)
            if snapshot is None:
                raise AppError(
                    "JOB_NOT_FOUND",
                    "That download is no longer available",
                    "Ninaman Downloader doesn't have a record of this job anymore.",
                    "Start a new download from the link above.",
                    status=404,
                )
            if web_config is not None:
                snapshot = self._web_snapshot(snapshot, client_id)
            self._send_json(200, {"ok": True, **snapshot})
            return

        if path.startswith("/api/"):
            raise AppError("NOT_FOUND", "That action doesn't exist", "The app asked for an address Ninaman Downloader doesn't provide.", "Reload the page and try again.", status=404)

        raise AppError("NOT_FOUND", "That page doesn't exist", "The address you opened isn't part of Ninaman Downloader.", "Go back to the main page and try again.", status=404)

    def _serve_static(self, name: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name or ""):
            raise AppError("NOT_FOUND", "That file doesn't exist", "The address isn't a valid Ninaman Downloader file.", status=404)
        web_dir = self.server.web_dir.resolve()
        target = (web_dir / name).resolve()
        if target.parent != web_dir or not target.is_file():
            raise AppError("NOT_FOUND", "That file doesn't exist", "The file you asked for isn't part of Ninaman Downloader.", status=404)
        content_type = _ASSET_TYPES.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        headers = {"Cross-Origin-Resource-Policy": "same-origin"}
        if target.name == "index.html":
            headers["Content-Security-Policy"] = _CSP
        try:
            body = target.read_bytes()
        except OSError as exc:
            raise AppError("ASSET_UNREADABLE", "The interface files couldn't be read", "Ninaman Downloader couldn't load its own interface files.", "Reinstall or restart Ninaman Downloader.", detail=str(exc), status=500) from exc
        self._send_bytes(200, body, content_type, cache="no-cache", extra_headers=headers)

    # ── POST routes ──────────────────────────────────────────────────────────

    def _route_post(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path
        web_config = self._web_config()
        client_id: str | None = None
        if web_config is not None and path.startswith("/api/"):
            client_id = self._require_web_client_id()

        if path == "/api/inspect":
            if web_config is not None and not self.server.allow_action(client_id or "", "inspect"):
                raise self._rate_limit_error()
            body = self._read_json()
            url = body.get("url")
            if not isinstance(url, str):
                raise AppError("INVALID_URL", "Paste a link first", "There's no link to read yet.", "Copy a Spotify, YouTube or other media link and paste it here.")
            info = inspect_link(url)
            self._send_json(200, {"ok": True, "info": info})
            return

        if path == "/api/jobs":
            if web_config is not None and not self.server.allow_action(client_id or "", "jobs"):
                raise self._rate_limit_error()
            body = self._read_json()
            url = body.get("url")
            if not isinstance(url, str):
                raise AppError("INVALID_URL", "Paste a link first", "There's no link to download yet.", "Inspect a link first, then choose Download.")
            if web_config is not None:
                job = self.server.manager.create_job(
                    url=url,
                    mode=str(body.get("mode") or "video"),
                    format=str(body.get("format") or "mp3"),
                    quality=str(body.get("quality") or "Best"),
                    client_id=client_id,
                )
            else:
                output_dir = body.get("output_dir")
                if output_dir is not None and not isinstance(output_dir, str):
                    raise AppError("INVALID_OUTPUT_DIR", "That destination isn't valid", "The destination folder must be a path as text.", "Choose a destination folder again.")
                job = self.server.manager.create_job(
                    url=url,
                    mode=str(body.get("mode") or "video"),
                    format=str(body.get("format") or "mp3"),
                    quality=str(body.get("quality") or "Best"),
                    output_dir=output_dir if isinstance(output_dir, str) and output_dir.strip() else None,
                )
            snapshot = self.server.manager.get_job(job["id"], after=0, client_id=client_id)
            if snapshot is None:
                snapshot = {"job": job, "logs": [], "next_after": 0}
            if web_config is not None:
                snapshot = self._web_snapshot(snapshot, client_id)
            self._send_json(202, {"ok": True, **snapshot})
            return

        if path == "/api/jobs/batch":
            if web_config is not None and not self.server.allow_action(client_id or "", "jobs"):
                raise self._rate_limit_error()
            body = self._read_json()
            items = body.get("items")
            if web_config is not None:
                jobs = self.server.manager.create_batch_jobs(items, client_id=client_id)
            else:
                output_dir = body.get("output_dir")
                if output_dir is not None and not isinstance(output_dir, str):
                    raise AppError("INVALID_OUTPUT_DIR", "That destination isn't valid", "The destination folder must be a path as text.", "Choose a destination folder again.")
                jobs = self.server.manager.create_batch_jobs(
                    items,
                    output_dir=output_dir if isinstance(output_dir, str) and output_dir.strip() else None,
                )
            snapshots = [self.server.manager.get_job(job["id"], after=0, client_id=client_id) for job in jobs]
            if web_config is not None:
                snapshots = [self._web_snapshot(snapshot, client_id) for snapshot in snapshots if snapshot is not None]
            self._send_json(202, {"ok": True, "jobs": [snapshot for snapshot in snapshots if snapshot is not None]})
            return

        match = re.fullmatch(r"/api/jobs/([A-Za-z0-9_-]+)/log", path)
        if web_config is None and match:
            self._read_json()
            job_id = match.group(1)
            snapshot = self.server.manager.get_job(job_id, after=None)
            if snapshot is None:
                raise AppError(
                    "JOB_NOT_FOUND",
                    "That download is no longer available",
                    "Ninaman Downloader doesn't have a record of this job anymore.",
                    "Start the download again, then save its log.",
                    status=404,
                )
            logs_dir = self.server.store.path.parent / "logs"
            log_path = logs_dir / f"NinamanDownloader-log-{job_id}.log"
            try:
                logs_dir.mkdir(parents=True, exist_ok=True)
                log_path.write_text(format_job_log(snapshot), encoding="utf-8")
            except OSError as exc:
                raise AppError(
                    "LOG_SAVE_FAILED",
                    "Couldn't save the log",
                    "Ninaman Downloader couldn't write the log file.",
                    "Check that your profile folder is writable, then try again.",
                    detail=str(exc),
                    status=500,
                ) from exc
            self._send_json(200, {"ok": True, "path": str(log_path)})
            return

        match = re.fullmatch(r"/api/jobs/([A-Za-z0-9_-]+)/cancel", path)
        if match:
            self._read_json()
            job_id = match.group(1)
            job = self.server.manager.cancel_job(job_id, client_id=client_id)
            if job is None:
                raise AppError(
                    "JOB_NOT_FOUND",
                    "That download is no longer available",
                    "Ninaman Downloader doesn't have a record of this job anymore.",
                    "Start a new download from the link above.",
                    status=404,
                )
            if web_config is not None:
                job = self._web_snapshot({"job": job}, client_id)["job"]
            self._send_json(200, {"ok": True, "job": job})
            return

        if path == "/api/settings/reset" and web_config is None:
            self._read_json()
            self.server.store.reset_settings()
            payload = self.server.manager.settings_payload()
            self._send_json(200, {"ok": True, "output_dir": payload["output_dir"], "destination_choice": payload["destination_choice"], "settings": payload})
            return

        if path == "/api/settings" and web_config is None:
            body = self._read_json()
            output_dir = body.get("output_dir")
            if not isinstance(output_dir, str):
                raise AppError("INVALID_OUTPUT_DIR", "Choose a destination folder", "The destination folder must be a path as text.", "Pick a folder such as Downloads or Music.")
            choice = body.get("destination_choice")
            if choice is not None:
                if not isinstance(choice, str) or choice.strip().lower() not in DESTINATION_CHOICES:
                    raise AppError("INVALID_DESTINATION_CHOICE", "That folder prompt choice isn't valid", "Choose whether chosen folders are used once or saved as the default.", "Reset the folder prompt and try again.")
                choice = choice.strip().lower()
            saved = self.server.manager.set_output_dir(output_dir)
            if choice is not None:
                self.server.store.set_destination_choice(choice)
            payload = self.server.manager.settings_payload()
            self._send_json(200, {"ok": True, "output_dir": saved, "destination_choice": payload["destination_choice"], "settings": payload})
            return

        if path == "/api/pick-folder" and web_config is None:
            body = self._read_json()
            initial = body.get("initial") if isinstance(body.get("initial"), str) else None
            selected = pick_folder(initial)
            self._send_json(200, {"ok": True, "cancelled": selected is None, "path": selected})
            return

        if path == "/api/reveal" and web_config is None:
            body = self._read_json()
            file_path = body.get("file_path") if isinstance(body.get("file_path"), str) else None
            folder = body.get("folder") if isinstance(body.get("folder"), str) else None
            reveal_in_folder(file_path, folder)
            self._send_json(200, {"ok": True})
            return

        if path == "/api/clear-history" and web_config is None:
            self._read_json()
            self.server.store.clear_recent()
            self._send_json(200, {"ok": True, "recent": []})
            return

        if path.startswith("/api/"):
            raise AppError("NOT_FOUND", "That action doesn't exist", "The app asked for an address Ninaman Downloader doesn't provide.", "Reload the window and try again.", status=404)

        raise AppError("NOT_FOUND", "That page doesn't exist", "The address you opened isn't part of Ninaman Downloader.", "Go back to the main page and try again.", status=404)


def create_server(
    port: int = 0,
    host: str = "127.0.0.1",
    *,
    store: ConfigStore | None = None,
    manager: JobManager | None = None,
    web_dir: Path | None = None,
    verbose: bool = False,
    runner: Any = None,
    web_config: WebConfig | None = None,
) -> CadenceServer:
    store = store or ConfigStore()
    manager = manager or JobManager(store, runner=runner)
    resolved_web_dir = (web_dir or default_web_dir()).resolve()
    if not (resolved_web_dir / "index.html").is_file():
        raise AppError(
            "WEB_ASSETS_MISSING",
            "The interface files are missing",
            "Ninaman Downloader couldn't find its web interface files next to the application.",
            "Reinstall the app, or run it from the project folder.",
            detail=str(resolved_web_dir),
            status=500,
        )
    return CadenceServer((host, int(port)), CadenceHandler, manager=manager, store=store, web_dir=resolved_web_dir, verbose=verbose, web_config=web_config)


__all__ = ["CadenceServer", "CadenceHandler", "WebConfig", "create_server", "default_web_dir"]
