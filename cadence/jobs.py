"""Job lifecycle, thread-safe state and progress context for download engines."""

from __future__ import annotations

import copy
import hmac
import os
import secrets
import shutil
import tempfile
import threading
import time
import traceback
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .config import ConfigStore
from .downloader import peek_inspect_cache, run_job, seed_from_inspect
from .errors import AppError, DownloadCancelled, classify_exception
from .utils import (
    AUDIO_FORMATS,
    VIDEO_QUALITIES,
    format_count,
    is_spotify_url,
    normalize_url,
    now_iso,
    spotify_link_info,
    truncate,
)

_UNSET = object()
_MAX_JOBS_IN_MEMORY = 25
_MAX_LOGS = 400
_ACTIVE_STATUSES = ("queued", "running")
MAX_ACTIVE_JOBS = 5
MAX_BATCH_ITEMS = 5


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _safe_download_name(value: str, fallback: str) -> str:
    cleaned_chars = []
    for ch in str(value or ""):
        if ch in '\\/:*?"<>|' or ord(ch) < 32 or ord(ch) == 127:
            cleaned_chars.append("_")
        else:
            cleaned_chars.append(ch)
    cleaned = " ".join("".join(cleaned_chars).split()).strip(" .")
    if not cleaned:
        cleaned = fallback
    return cleaned[:140]


def _unique_archive_name(name: str, used: set[str]) -> str:
    candidate = name
    if candidate in used:
        base, dot, suffix = name.rpartition(".")
        if not dot or not base:
            base, suffix = name, ""
        index = 2
        while True:
            candidate = f"{base} ({index}){'.' + suffix if suffix else ''}"
            if candidate not in used:
                break
            index += 1
    used.add(candidate)
    return candidate


def _prepare_output_dir(raw: str | None, fallback: str) -> Path:
    candidate = (raw if isinstance(raw, str) and raw.strip() else fallback).strip()
    if not candidate:
        raise AppError(
            "INVALID_OUTPUT_DIR",
            "Choose a destination folder",
            "The destination folder is empty.",
            "Pick a folder such as Downloads or Music, then try again.",
        )
    path = Path(candidate).expanduser()
    try:
        path.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        payload = classify_exception(exc, context="download")
        raise AppError(
            "OUTPUT_UNAVAILABLE",
            "Can't use that destination folder",
            "Ninaman Downloader couldn't create or open the folder you chose.",
            "Pick an existing folder such as Downloads or Music. If it's on a removable drive, make sure the drive is connected.",
            detail=payload.get("detail") or str(exc),
            status=400,
        ) from exc
    if not path.is_dir():
        raise AppError(
            "OUTPUT_NOT_A_FOLDER",
            "That destination isn't a folder",
            "Ninaman Downloader needs a folder to save downloads into, but that path is a file.",
            "Choose a folder such as Downloads or Music.",
            status=400,
        )
    try:
        with tempfile.NamedTemporaryFile(prefix=".cadence-write-check-", dir=str(path), delete=True) as probe:
            probe.write(b"ok")
    except Exception as exc:
        payload = classify_exception(exc, context="download")
        raise AppError(
            "OUTPUT_NOT_WRITABLE",
            "Ninaman Downloader can't save to that folder",
            "Windows didn't let Ninaman Downloader create files in the destination folder.",
            "Choose a folder inside your Downloads or Music library, or check the folder's permissions.",
            detail=payload.get("detail") or str(exc),
            status=400,
        ) from exc
    try:
        return path.resolve()
    except OSError:
        return path.absolute()


class JobContext:
    """The narrow interface download engines use to report progress."""

    def __init__(self, manager: "JobManager", job_id: str, cancel_event: threading.Event) -> None:
        self._manager = manager
        self.job_id = job_id
        self._cancel_event = cancel_event

    @property
    def job(self) -> dict[str, Any]:
        return self._manager._jobs[self.job_id]

    @property
    def cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.cancelled:
            raise DownloadCancelled()

    def log(self, level: str, message: str) -> None:
        self._manager._log(self.job_id, level, message)

    def configure_stages(self, stages: list[dict[str, str]]) -> None:
        self._manager._configure_stages(self.job_id, stages)

    def set_stage(self, stage: str, progress: float, message: str, detail: str = "", *, indeterminate: bool = False) -> None:
        self._manager._set_stage(self.job_id, stage, progress, message, detail, indeterminate)

    def set_fields(self, **fields: Any) -> None:
        self._manager._set_fields(self.job_id, **fields)

    def set_context(self, *, current_item: Any = _UNSET, total_items: Any = _UNSET) -> None:
        self._manager._set_context(self.job_id, current_item=current_item, total_items=total_items)

    def set_items(self, items: list[dict[str, Any]], *, total_items: Any = _UNSET, current_item: Any = _UNSET) -> None:
        self._manager._set_items(self.job_id, items, total_items=total_items, current_item=current_item)

    def update_item(self, index: int, **fields: Any) -> None:
        self._manager._update_item(self.job_id, index, **fields)

    def set_transfer(self, downloaded: float | None, total: float | None, speed: float | None, eta: float | None) -> None:
        self._manager._set_transfer(self.job_id, downloaded, total, speed, eta)

    def add_file(self, path: str) -> None:
        self._manager._add_file(self.job_id, path)


class JobManager:
    def __init__(
        self,
        store: ConfigStore,
        runner: Callable[[JobContext, dict[str, Any]], Any] | None = None,
        *,
        job_output_root: Path | None = None,
        job_ttl_seconds: int | None = None,
        max_active_per_client: int | None = None,
    ) -> None:
        self.store = store
        self._runner = runner or run_job
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._logs: dict[str, list[dict[str, Any]]] = {}
        self._log_seq: dict[str, int] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._active_ids: set[str] = set()
        self._owners: dict[str, str | None] = {}
        self._finished_at: dict[str, float] = {}
        self._download_tokens: dict[str, str] = {}
        self._downloads_in_progress: set[str] = set()
        self._job_output_root = job_output_root.resolve() if job_output_root is not None else None
        self._job_ttl_seconds = job_ttl_seconds
        self._max_active_per_client = max_active_per_client
        if self._job_output_root is not None:
            self._job_output_root.mkdir(parents=True, exist_ok=True)

    # ── Settings helpers ────────────────────────────────────────────────────

    def set_output_dir(self, raw: str) -> str:
        path = _prepare_output_dir(raw, self.store.get_output_dir())
        return self.store.set_output_dir(str(path))

    def active_job_ids(self) -> list[str]:
        with self._lock:
            return sorted(self._active_ids)

    def active_job_ids_for(self, client_id: str | None) -> list[str]:
        with self._lock:
            if client_id is None:
                return sorted(self._active_ids)
            return sorted(job_id for job_id in self._active_ids if self._owners.get(job_id) == client_id)

    def _job_owned_by(self, job_id: str, client_id: str | None) -> bool:
        if client_id is None:
            return True
        return self._owners.get(job_id) == client_id

    def settings_payload(self) -> dict[str, Any]:
        with self._lock:
            active = sorted(self._active_ids)
        return {
            "output_dir": self.store.get_output_dir(),
            "destination_choice": self.store.destination_choice(),
            "active_job_ids": active,
            "recent": self.store.recent(),
            "version": __version__,
        }

    # ── Queries ──────────────────────────────────────────────────────────────

    def snapshot(self, job_id: str, after: int | None = None) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            copied_job = copy.deepcopy(job)
            log_list = self._logs.get(job_id, [])
            if after is None:
                logs = copy.deepcopy(log_list)
                next_after = logs[-1]["seq"] if logs else 0
            else:
                logs = [copy.deepcopy(entry) for entry in log_list if entry["seq"] > after]
                next_after = logs[-1]["seq"] if logs else after
            return {"job": copied_job, "logs": logs, "next_after": next_after}

    def get_job(self, job_id: str, after: int | None = 0, client_id: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            if not self._job_owned_by(job_id, client_id):
                return None
        return self.snapshot(job_id, after=after)

    def get_logs(self, job_id: str) -> list[dict[str, Any]] | None:
        with self._lock:
            if job_id not in self._jobs:
                return None
            return copy.deepcopy(self._logs.get(job_id, []))

    # ── Creating and cancelling jobs ─────────────────────────────────────────

    def _normalize_job_request(self, *, url: Any, mode: Any, format: Any, quality: Any) -> dict[str, Any]:
        norm = normalize_url(url)
        spotify = is_spotify_url(norm)
        if spotify:
            # Validate the Spotify link shape before creating anything.
            spotify_link_info(norm)

        mode_value = str(mode or "video").lower()
        if mode_value not in ("audio", "video"):
            raise AppError("INVALID_OPTIONS", "That download mode isn't available", "Ninaman Downloader can save either audio or video.", "Choose Audio or Video and try again.")
        if spotify:
            mode_value = "audio"

        fmt_value = str(format or "mp3").lower()
        if mode_value == "audio":
            if fmt_value not in AUDIO_FORMATS:
                raise AppError(
                    "INVALID_FORMAT",
                    "That audio format isn't supported",
                    f"Ninaman Downloader can save audio as {', '.join(name.upper() for name in AUDIO_FORMATS)}.",
                    "Pick one of the listed formats and try again.",
                )
        else:
            fmt_value = "mp4"

        quality_value = str(quality or "Best")
        if mode_value == "video":
            if quality_value not in VIDEO_QUALITIES:
                raise AppError(
                    "INVALID_QUALITY",
                    "That video quality isn't available",
                    "Ninaman Downloader can save Best, 2160p, 1440p, 1080p, 720p, 480p or 360p video.",
                    "Pick one of the listed qualities and try again.",
                )
        else:
            quality_value = None

        return {"url": norm, "spotify": spotify, "mode": mode_value, "format": fmt_value, "quality": quality_value}

    def _capacity_error(self, needed: int = 1) -> AppError:
        active = len(self._active_ids)
        free = max(0, MAX_ACTIVE_JOBS - active)
        if needed <= 1 and free == 0:
            title = f"{MAX_ACTIVE_JOBS} downloads are already running"
            message = f"Ninaman Downloader can download up to {MAX_ACTIVE_JOBS} items at once."
        else:
            title = "Not enough download slots"
            slots_word = "slot" if free == 1 else "slots"
            verb = "remains" if free == 1 else "remain"
            message = f"{active} of {MAX_ACTIVE_JOBS} download slots are in use, so only {free} {slots_word} {verb}."
        hint = "Wait for a download to finish or cancel one, then try again."
        return AppError("BATCH_LIMIT", title, message, hint, status=409)

    def _client_capacity_error(self) -> AppError:
        limit = self._max_active_per_client
        return AppError(
            "CLIENT_LIMIT",
            "Too many downloads at once",
            f"This browser can run up to {limit} downloads at once.",
            "Wait for a download to finish or cancel one, then try again.",
            status=429,
        )

    def _check_client_capacity_locked(self, client_id: str | None, needed: int = 1) -> None:
        if client_id is None or self._max_active_per_client is None:
            return
        client_active = sum(1 for job_id in self._active_ids if self._owners.get(job_id) == client_id)
        # A batch is one client action: an idle client may start a full batch
        # up to the global/batch limit; the per-client cap still blocks extras.
        if needed > 1 and client_active == 0:
            return
        if client_active + needed > self._max_active_per_client:
            raise self._client_capacity_error()

    def _create_job_locked(self, request: dict[str, Any], out_path: Path | None) -> tuple[dict[str, Any], JobContext, dict[str, Any]]:
        norm = request["url"]
        mode_value = request["mode"]
        fmt_value = request["format"]
        quality_value = request["quality"]
        job_id = uuid.uuid4().hex[:12]
        if out_path is None and self._job_output_root is not None:
            out_path = _prepare_output_dir(str(self._job_output_root / job_id), str(self._job_output_root))
        if out_path is None:
            out_path = _prepare_output_dir(None, self.store.get_output_dir())
        inspect_info = peek_inspect_cache(norm)
        seeded = seed_from_inspect(inspect_info, norm, mode_value, fmt_value, quality_value or "Best", str(out_path))
        created = now_iso()
        stages = seeded["stages"]
        job: dict[str, Any] = {
            "id": job_id,
            "url": norm,
            "source": seeded["source"],
            "source_label": seeded["source_label"],
            "kind": seeded["kind"],
            "title": seeded["title"],
            "creator": seeded["creator"],
            "thumbnail_url": seeded["thumbnail_url"],
            "mode": mode_value,
            "format": fmt_value,
            "quality": quality_value,
            "output_dir": str(out_path),
            "status": "queued",
            "stage": stages[0]["key"] if stages else "fetching",
            "stages": copy.deepcopy(stages),
            "progress": 0.0,
            "indeterminate": False,
            "message": "Starting download",
            "detail": "Getting things ready…",
            "bytes_downloaded": None,
            "bytes_total": None,
            "speed": None,
            "eta": None,
            "current_item": 0,
            "total_items": int(seeded.get("total_items") or 1),
            "items": copy.deepcopy(seeded.get("items") or []),
            "files": [],
            "error": None,
            "cancel_requested": False,
            "created_at": created,
            "started_at": None,
            "finished_at": None,
        }
        self._jobs[job_id] = job
        self._logs[job_id] = []
        self._log_seq[job_id] = 0
        self._download_tokens[job_id] = secrets.token_urlsafe(24)
        cancel_event = threading.Event()
        self._cancel_events[job_id] = cancel_event
        self._active_ids.add(job_id)
        ctx = JobContext(self, job_id, cancel_event)
        engine_opts = {
            "url": norm,
            "source": job["source"],
            "mode": mode_value,
            "format": fmt_value,
            "quality": quality_value,
            "output_dir": str(out_path),
            "kind": job["kind"],
            "item_count": job["total_items"],
        }
        return job, ctx, engine_opts

    def _start_job_thread(self, job_id: str, ctx: JobContext, engine_opts: dict[str, Any]) -> None:
        thread = threading.Thread(target=self._run_job, args=(job_id, ctx, engine_opts), daemon=True, name=f"cadence-job-{job_id}")
        thread.start()

    def create_job(
        self,
        *,
        url: str,
        mode: str = "video",
        format: str = "mp3",
        quality: str = "Best",
        output_dir: str | None = None,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        request = self._normalize_job_request(url=url, mode=mode, format=format, quality=quality)
        out_path = None if self._job_output_root is not None else _prepare_output_dir(output_dir, self.store.get_output_dir())
        with self._lock:
            self._check_client_capacity_locked(client_id, 1)
            if len(self._active_ids) >= MAX_ACTIVE_JOBS:
                raise self._capacity_error(1)
            job, ctx, engine_opts = self._create_job_locked(request, out_path)
            self._owners[job["id"]] = client_id
            self._prune_locked(keep_id=job["id"])
            self._start_job_thread(job["id"], ctx, engine_opts)
            return copy.deepcopy(job)

    def create_batch_jobs(self, items: Any, output_dir: str | None = None, client_id: str | None = None) -> list[dict[str, Any]]:
        if not isinstance(items, list) or not (1 <= len(items) <= MAX_BATCH_ITEMS):
            raise AppError(
                "INVALID_BATCH",
                f"Add between 1 and {MAX_BATCH_ITEMS} links",
                f"A batch can contain up to {MAX_BATCH_ITEMS} links.",
                "Add at least one link and remove extras before trying again.",
            )
        requests: list[dict[str, Any]] = []
        seen: dict[str, int] = {}
        for index, item in enumerate(items, 1):
            if not isinstance(item, dict):
                raise AppError("INVALID_BATCH", "That batch item couldn't be read", f"Link {index} isn't a valid batch entry.", "Reload the app and try again.")
            try:
                request = self._normalize_job_request(
                    url=item.get("url", ""),
                    mode=item.get("mode") or "video",
                    format=item.get("format") or "mp3",
                    quality=item.get("quality") or "Best",
                )
            except AppError as exc:
                raise AppError(exc.code, f"Link {index}: {exc.title}", exc.message, exc.hint, exc.detail, status=exc.status) from exc
            canonical = spotify_link_info(request["url"])[2] if request["spotify"] else request["url"]
            if canonical in seen:
                raise AppError(
                    "DUPLICATE_URL",
                    "Duplicate link in batch",
                    f"Link {index} is the same as link {seen[canonical]}.",
                    "Remove or replace the duplicate link, then try again.",
                )
            seen[canonical] = index
            requests.append(request)
        out_path = None if self._job_output_root is not None else _prepare_output_dir(output_dir, self.store.get_output_dir())
        with self._lock:
            self._check_client_capacity_locked(client_id, len(requests))
            if len(requests) > MAX_ACTIVE_JOBS - len(self._active_ids):
                raise self._capacity_error(len(requests))
            prepared = []
            try:
                for request in requests:
                    job, ctx, engine_opts = self._create_job_locked(request, out_path)
                    self._owners[job["id"]] = client_id
                    prepared.append((job, ctx, engine_opts))
            except Exception:
                for job, _ctx, _opts in prepared:
                    self._active_ids.discard(job["id"])
                    self._remove_job_locked(job["id"])
                raise
            self._prune_locked()
            for job, ctx, engine_opts in prepared:
                self._start_job_thread(job["id"], ctx, engine_opts)
            return [copy.deepcopy(job) for job, _ctx, _opts in prepared]

    def cancel_job(self, job_id: str, client_id: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            if not self._job_owned_by(job_id, client_id):
                return None
            job = self._jobs.get(job_id)
            if job is None:
                return None
            event = self._cancel_events.get(job_id)
            if job["status"] in _ACTIVE_STATUSES and not job["cancel_requested"]:
                job["cancel_requested"] = True
                job["message"] = "Canceling…"
                job["detail"] = "Stopping the current task. This can take a moment."
                self._log_locked(job_id, "warn", "Cancel requested")
            snapshot = self.snapshot(job_id, after=None)
            if event is not None:
                event.set()
            return snapshot["job"] if snapshot else copy.deepcopy(job)

    def shutdown(self) -> None:
        """Ask any running job to stop (used when the app quits)."""

        with self._lock:
            ids = list(self._cancel_events)
        for job_id in ids:
            event = self._cancel_events.get(job_id)
            if event is not None:
                event.set()

    # ── Worker thread ─────────────────────────────────────────────────────────

    def _run_job(self, job_id: str, ctx: JobContext, opts: dict[str, Any]) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job["status"] = "running"
            job["started_at"] = now_iso()
            job["message"] = "Starting download"
            job["detail"] = "Getting things ready…"
        try:
            result = self._runner(ctx, opts)
            with self._lock:
                job = self._jobs[job_id]
                files = list(job.get("files") or [])
                if not files:
                    raise AppError(
                        "NO_FILE_SAVED",
                        "The download finished without a file",
                        "The downloader reported success, but no saved file was reported.",
                        "Check the destination folder. If nothing is there, try again.",
                        status=500,
                    )
                out_dir = job["output_dir"]
                if len(files) == 1:
                    detail = truncate(Path(files[0]).name, 54)
                    if self._job_output_root is None:
                        detail = f"{detail} · {out_dir}"
                elif self._job_output_root is not None:
                    detail = f"{format_count(len(files))} files ready"
                else:
                    detail = f"{format_count(len(files))} files saved to {out_dir}"
                job["status"] = "completed"
                job["progress"] = 100.0
                job["indeterminate"] = False
                job["message"] = "Download complete"
                job["detail"] = detail
                job["finished_at"] = now_iso()
                job["cancel_requested"] = False
                job["error"] = None
                job["bytes_downloaded"] = None
                job["bytes_total"] = None
                job["speed"] = None
                job["eta"] = None
                # Any unfinished preview rows should not linger as "Waiting".
                for item in job.get("items", []):
                    if item.get("status") not in ("done", "skipped"):
                        item["status"] = "done"
                        item["status_label"] = "Saved"
                        item["progress"] = 100.0
                self._log_locked(job_id, "success", f"Finished: {detail}")
                self._record_recent_locked(job)
        except DownloadCancelled:
            with self._lock:
                job = self._jobs[job_id]
                job["status"] = "canceled"
                job["indeterminate"] = False
                job["message"] = "Download canceled"
                already_saved = list(job.get("files") or [])
                if already_saved:
                    job["detail"] = (
                        "Stopped early. Partial files aren't available."
                        if self._job_output_root is not None
                        else "Stopped early. Files already finished are still in your folder."
                    )
                else:
                    job["detail"] = "Stopped before anything was saved."
                job["finished_at"] = now_iso()
                job["cancel_requested"] = False
                job["speed"] = None
                job["eta"] = None
                job["error"] = None
                job["bytes_downloaded"] = None
                job["bytes_total"] = None
                for item in job.get("items", []):
                    if item.get("status") in ("downloading", "decoding", "finishing", "matching", "matched"):
                        item["status"] = "canceled"
                        item["status_label"] = "Canceled"
                self._log_locked(job_id, "warn", "Download canceled")
        except AppError as exc:
            self._fail_job(job_id, exc.to_dict())
        except Exception as exc:  # unexpected bug: still give the person a clear message
            traceback.print_exc()
            self._fail_job(job_id, classify_exception(exc, context="download"))
        finally:
            with self._lock:
                self._active_ids.discard(job_id)
                self._finished_at[job_id] = time.time()

    def _fail_job(self, job_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job["status"] = "failed"
            job["indeterminate"] = False
            job["message"] = payload.get("title") or "The download didn't finish"
            job["detail"] = payload.get("message") or ""
            job["error"] = payload
            job["finished_at"] = now_iso()
            job["cancel_requested"] = False
            job["speed"] = None
            job["eta"] = None
            job["bytes_downloaded"] = None
            job["bytes_total"] = None
            for item in job.get("items", []):
                if item.get("status") in ("downloading", "decoding", "finishing", "matching"):
                    item["status"] = "error"
                    item["status_label"] = "Failed"
            self._log_locked(job_id, "error", f"{job['message']}: {job['detail']}".strip(" —"))
            if payload.get("detail"):
                self._log_locked(job_id, "warn", f"Technical detail: {payload['detail']}")
            self._record_recent_locked(job)

    def _record_recent_locked(self, job: dict[str, Any]) -> None:
        if self._job_output_root is not None:
            return
        summary_keys = (
            "id", "url", "source", "source_label", "kind", "title", "creator", "thumbnail_url",
            "mode", "format", "quality", "output_dir", "status", "progress", "files", "error",
            "created_at", "started_at", "finished_at", "total_items",
        )
        summary = {key: copy.deepcopy(job.get(key)) for key in summary_keys}
        summary["created_at"] = job.get("created_at")
        self.store.add_recent(summary)

    def _prune_locked(self, keep_id: str | None = None) -> None:
        if len(self._jobs) <= _MAX_JOBS_IN_MEMORY:
            return
        active = self._active_ids
        removable = [
            job_id
            for job_id, job in self._jobs.items()
            if job_id not in active
            and job_id not in self._downloads_in_progress
            and job_id != keep_id
            and job.get("status") not in _ACTIVE_STATUSES
        ]
        removable.sort(key=lambda job_id: self._jobs[job_id].get("created_at") or "")
        while len(self._jobs) > _MAX_JOBS_IN_MEMORY and removable:
            old = removable.pop(0)
            self._remove_job_locked(old)

    def _remove_job_locked(self, job_id: str) -> None:
        job = self._jobs.pop(job_id, None)
        self._logs.pop(job_id, None)
        self._log_seq.pop(job_id, None)
        self._cancel_events.pop(job_id, None)
        self._owners.pop(job_id, None)
        self._finished_at.pop(job_id, None)
        self._download_tokens.pop(job_id, None)
        if self._job_output_root is not None and job is not None:
            self._remove_job_dir(job.get("output_dir"))

    def _job_files_locked(self, job: dict[str, Any]) -> list[Path] | None:
        raw_files = job.get("files") if isinstance(job.get("files"), list) else []
        if not raw_files:
            return None
        try:
            job_dir = Path(str(job.get("output_dir") or "")).resolve()
        except OSError:
            return None
        if self._job_output_root is not None:
            root = self._job_output_root.resolve()
            if job_dir == root or root not in job_dir.parents:
                return None
        resolved: list[Path] = []
        for raw in raw_files:
            if not isinstance(raw, str) or not raw:
                return None
            try:
                candidate = Path(raw).resolve()
            except OSError:
                return None
            if job_dir not in candidate.parents or not candidate.is_file():
                return None
            resolved.append(candidate)
        return resolved

    def _zip_download_name_locked(self, job: dict[str, Any]) -> str:
        return f"{_safe_download_name(str(job.get('title') or 'Downloads'), 'Downloads')}.zip"

    def download_payload(self, job_id: str, client_id: str | None) -> dict[str, Any] | None:
        with self._lock:
            if not self._job_owned_by(job_id, client_id):
                return None
            job = self._jobs.get(job_id)
            if job is None or job.get("status") != "completed":
                return None
            files = self._job_files_locked(job)
            token = self._download_tokens.get(job_id)
            if not files or not token:
                return None
            if len(files) == 1:
                kind = "file"
                filename = _safe_download_name(files[0].name, "NinamanDownloader-file")
            else:
                kind = "zip"
                filename = self._zip_download_name_locked(job)
            return {"filename": filename, "kind": kind, "count": len(files), "token": token}

    def prepare_download(self, job_id: str, token: str) -> tuple[Path, str, str] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.get("status") != "completed":
                return None
            stored = self._download_tokens.get(job_id)
            if not stored or not isinstance(token, str) or not hmac.compare_digest(stored, token):
                return None
            files = self._job_files_locked(job)
            if not files:
                return None
            if len(files) == 1:
                return files[0], _safe_download_name(files[0].name, "NinamanDownloader-file"), "application/octet-stream"
            job_dir = Path(str(job.get("output_dir") or "")).resolve()
            zip_path = job_dir / "NinamanDownloader.zip"
            zip_name = self._zip_download_name_locked(job)
            if zip_path.is_file():
                return zip_path, zip_name, "application/zip"
            self._downloads_in_progress.add(job_id)
        temp = job_dir / f".NinamanDownloader-{uuid.uuid4().hex}.tmp"
        try:
            used: set[str] = set()
            with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                for path in files:
                    archive.write(path, arcname=_unique_archive_name(path.name, used))
            os.replace(temp, zip_path)
        except Exception:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            return None
        finally:
            with self._lock:
                self._downloads_in_progress.discard(job_id)
        return zip_path, zip_name, "application/zip"

    def _remove_job_dir(self, output_dir: Any) -> None:
        if not output_dir or self._job_output_root is None:
            return
        try:
            root = self._job_output_root.resolve()
            target = Path(str(output_dir)).resolve()
            if target != root and root in target.parents and target.exists():
                shutil.rmtree(target, ignore_errors=True)
        except OSError:
            pass

    def cleanup_orphan_job_dirs(self) -> int:
        if self._job_output_root is None:
            return 0
        removed = 0
        with self._lock:
            try:
                children = list(self._job_output_root.iterdir())
            except OSError:
                return 0
            for child in children:
                if child.name in self._jobs or child.is_symlink() or not child.is_dir():
                    continue
                try:
                    root = self._job_output_root.resolve()
                    target = child.resolve()
                    if target != root and root in target.parents and target.exists():
                        shutil.rmtree(target, ignore_errors=True)
                        removed += 1
                except OSError:
                    pass
        return removed

    def cleanup_expired(self, now: float | None = None) -> int:
        if self._job_output_root is None or self._job_ttl_seconds is None:
            return 0
        current = time.time() if now is None else float(now)
        removed = 0
        with self._lock:
            expired = [
                job_id
                for job_id in list(self._jobs)
                if job_id not in self._active_ids
                and job_id not in self._downloads_in_progress
                and job_id in self._finished_at
                and current - self._finished_at[job_id] >= self._job_ttl_seconds
            ]
            for job_id in expired:
                self._remove_job_locked(job_id)
                removed += 1
        return removed

    def _job_storage_bytes(self, job: dict[str, Any]) -> int:
        if self._job_output_root is None:
            return 0
        try:
            root = self._job_output_root.resolve()
            target = Path(str(job.get("output_dir") or "")).resolve()
        except OSError:
            return 0
        if target == root or root not in target.parents or not target.exists():
            return 0
        total = 0
        try:
            for path in target.rglob("*"):
                if path.is_file():
                    try:
                        total += path.stat().st_size
                    except OSError:
                        pass
        except OSError:
            return total
        return total

    def enforce_storage_limit(self, max_bytes: int) -> int:
        if self._job_output_root is None:
            return 0
        limit = max(0, int(max_bytes))
        removed = 0
        with self._lock:
            total = sum(self._job_storage_bytes(job) for job in self._jobs.values())
            if total <= limit:
                return 0
            candidates = [
                job_id
                for job_id, job in self._jobs.items()
                if job_id not in self._active_ids
                and job_id not in self._downloads_in_progress
                and job.get("status") not in _ACTIVE_STATUSES
            ]
            candidates.sort(
                key=lambda job_id: (
                    self._finished_at.get(job_id, 0.0),
                    str(self._jobs[job_id].get("created_at") or ""),
                    job_id,
                )
            )
            for job_id in candidates:
                if total <= limit:
                    break
                size = self._job_storage_bytes(self._jobs[job_id])
                self._remove_job_locked(job_id)
                total = max(0, total - size)
                removed += 1
        return removed

    # ── Context mutation methods (all called with or without the lock) ────────

    def _log(self, job_id: str, level: str, message: str) -> None:
        with self._lock:
            self._log_locked(job_id, level, message)

    def _log_locked(self, job_id: str, level: str, message: str) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return
        entries = self._logs.setdefault(job_id, [])
        seq = self._log_seq.get(job_id, 0) + 1
        self._log_seq[job_id] = seq
        text = str(message or "").strip()
        if not text:
            return
        if len(text) > 600:
            text = text[:597].rstrip() + "…"
        entries.append({"seq": seq, "time": now_iso(), "level": level if level in ("info", "success", "warn", "error") else "info", "message": text})
        if len(entries) > _MAX_LOGS:
            del entries[: len(entries) - _MAX_LOGS]

    def _configure_stages(self, job_id: str, stages: list[dict[str, str]]) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            cleaned = [{"key": str(stage.get("key")), "label": str(stage.get("label"))} for stage in stages if isinstance(stage, dict) and stage.get("key")]
            if not cleaned:
                return
            job["stages"] = cleaned
            keys = {stage["key"] for stage in cleaned}
            if job.get("stage") not in keys:
                job["stage"] = cleaned[0]["key"]

    def _set_stage(self, job_id: str, stage: str, progress: float, message: str, detail: str, indeterminate: bool) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            try:
                value = float(progress)
            except (TypeError, ValueError):
                value = float(job.get("progress") or 0.0)
            stages = job.get("stages") or []
            if stages and stage not in {item["key"] for item in stages}:
                # Never point at a stage that isn't in the current tracker.
                current_keys = [item["key"] for item in stages]
                if job.get("stage") in current_keys:
                    stage = job["stage"]
                else:
                    stage = current_keys[0]
            job["stage"] = stage
            value = _clamp(value, 0.0, 99.5)
            if job.get("status") == "running":
                value = max(float(job.get("progress") or 0.0), value)
            job["progress"] = round(value, 1)
            if not job.get("cancel_requested"):
                job["message"] = str(message or job.get("message") or "")
                job["detail"] = str(detail or "")
                job["indeterminate"] = bool(indeterminate)

    def _set_fields(self, job_id: str, **fields: Any) -> None:
        allowed = {"title", "creator", "thumbnail_url", "kind", "source", "source_label"}
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            for key, value in fields.items():
                if key in allowed and value is not None:
                    job[key] = value

    def _set_context(self, job_id: str, *, current_item: Any = _UNSET, total_items: Any = _UNSET) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            if current_item is not _UNSET and current_item is not None:
                job["current_item"] = max(0, int(current_item))
            if total_items is not _UNSET and total_items is not None:
                job["total_items"] = max(1, int(total_items))

    def _set_items(self, job_id: str, items: list[dict[str, Any]], *, total_items: Any = _UNSET, current_item: Any = _UNSET) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            cleaned: list[dict[str, Any]] = []
            for index, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                entry = {
                    "index": index,
                    "title": str(item.get("title") or f"Track {index + 1}"),
                    "subtitle": str(item.get("subtitle") or ""),
                    "duration": item.get("duration"),
                    "status": str(item.get("status") or "pending"),
                    "status_label": str(item.get("status_label") or "Waiting"),
                    "progress": _clamp(float(item.get("progress") or 0.0)),
                }
                cleaned.append(entry)
            job["items"] = cleaned
            if total_items is not _UNSET and total_items is not None:
                job["total_items"] = max(1, int(total_items), len(cleaned))
            if current_item is not _UNSET and current_item is not None:
                job["current_item"] = max(0, int(current_item))

    def _update_item(self, job_id: str, index: int, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            index = max(0, int(index))
            items: list[dict[str, Any]] = job.setdefault("items", [])
            while len(items) <= index:
                pos = len(items)
                items.append(
                    {
                        "index": pos,
                        "title": f"Track {pos + 1}",
                        "subtitle": "",
                        "duration": None,
                        "status": "pending",
                        "status_label": "Waiting",
                        "progress": 0.0,
                    }
                )
            item = items[index]
            for key, value in fields.items():
                if key == "progress" and value is not None:
                    try:
                        numeric = _clamp(float(value))
                    except (TypeError, ValueError):
                        continue
                    item["progress"] = round(max(float(item.get("progress") or 0.0), numeric), 1)
                elif key in ("title", "subtitle", "status", "status_label", "duration") and value is not None:
                    item[key] = value
            item["index"] = index
            if index >= int(job.get("total_items") or 1):
                job["total_items"] = index + 1

    def _set_transfer(self, job_id: str, downloaded: float | None, total: float | None, speed: float | None, eta: float | None) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job["bytes_downloaded"] = float(downloaded) if downloaded is not None else None
            job["bytes_total"] = float(total) if total is not None else None
            job["speed"] = float(speed) if speed is not None else None
            job["eta"] = float(eta) if eta is not None else None

    def _add_file(self, job_id: str, path: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            files = job.setdefault("files", [])
            text = str(path)
            if text and text not in files:
                files.append(text)
