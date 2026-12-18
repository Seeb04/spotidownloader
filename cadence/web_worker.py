"""Standalone HTTP worker for the Ninaman Downloader website."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Mapping
from pathlib import Path

from .config import ConfigStore
from .jobs import JobManager
from .server import WebConfig, create_server

DEFAULT_ALLOWED_ORIGINS = ("http://127.0.0.1:3000", "http://localhost:3000")
LOGGER = logging.getLogger("cadence.web_worker")


def _positive_int(value: str | None, default: int, name: str) -> int:
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if parsed <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return parsed


def load_web_config(environ: Mapping[str, str]) -> WebConfig:
    raw_origins = environ.get("ALLOWED_ORIGINS")
    if raw_origins is None:
        origins = DEFAULT_ALLOWED_ORIGINS
    else:
        origins = tuple(item.strip() for item in raw_origins.split(",") if item.strip())
    job_root = Path(environ.get("JOB_ROOT") or "/tmp/ninaman-web").expanduser()
    return WebConfig(
        allowed_origins=origins,
        job_root=job_root,
        job_ttl_seconds=_positive_int(environ.get("JOB_TTL_SECONDS"), 1800, "JOB_TTL_SECONDS"),
        max_active_per_client=_positive_int(environ.get("MAX_ACTIVE_PER_CLIENT"), 2, "MAX_ACTIVE_PER_CLIENT"),
        inspect_rate_limit=_positive_int(environ.get("INSPECT_RATE_LIMIT"), 30, "INSPECT_RATE_LIMIT"),
        jobs_rate_limit=_positive_int(environ.get("JOBS_RATE_LIMIT"), 10, "JOBS_RATE_LIMIT"),
        thumbnail_rate_limit=_positive_int(environ.get("THUMBNAIL_RATE_LIMIT"), 120, "THUMBNAIL_RATE_LIMIT"),
        max_stored_bytes=_positive_int(environ.get("MAX_STORED_BYTES"), 2 * 1024**3, "MAX_STORED_BYTES"),
    )


def _cleanup_loop(manager: JobManager, interval: float, max_stored_bytes: int) -> None:
    while True:
        time.sleep(interval)
        try:
            manager.cleanup_expired()
            manager.enforce_storage_limit(max_stored_bytes)
        except Exception:
            LOGGER.exception("Web worker cleanup failed")


def main() -> int:
    config = load_web_config(os.environ)
    port = _positive_int(os.environ.get("PORT"), 8000, "PORT")
    host = os.environ.get("HOST") or "0.0.0.0"
    config.job_root.mkdir(parents=True, exist_ok=True)
    store = ConfigStore(config.job_root / "config.json")
    store.set_output_dir(str(config.job_root / "jobs"))
    manager = JobManager(
        store,
        job_output_root=config.job_root / "jobs",
        job_ttl_seconds=config.job_ttl_seconds,
        max_active_per_client=config.max_active_per_client,
    )
    removed = manager.cleanup_orphan_job_dirs()
    if removed:
        LOGGER.info("Removed %s orphaned job directories on startup", removed)
    server = create_server(port, host, store=store, manager=manager, web_config=config)
    interval = min(60.0, max(5.0, config.job_ttl_seconds / 2))
    threading.Thread(
        target=_cleanup_loop,
        args=(manager, interval, config.max_stored_bytes),
        daemon=True,
        name="cadence-web-cleanup",
    ).start()
    logging.basicConfig(level=logging.INFO)
    bound_host, bound_port = server.server_address[:2]
    print(f"Ninaman web worker listening on http://{bound_host}:{bound_port}", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        manager.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
