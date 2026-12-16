"""Tiny JSON-backed store for the destination folder and recent downloads."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

DEFAULT_RECENT_LIMIT = 12


def default_output_dir() -> Path:
    env = os.environ.get("CADENCE_OUTPUT_DIR")
    if env:
        return Path(env).expanduser()
    return Path.home() / "Downloads"


def config_dir() -> Path:
    override = os.environ.get("CADENCE_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "Cadence"
    return Path.home() / ".config" / "cadence"


class ConfigStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (config_dir() / "config.json")
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {
            "output_dir": str(default_output_dir()),
            "recent": [],
        }
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        output_dir = raw.get("output_dir")
        if isinstance(output_dir, str) and output_dir.strip():
            self._data["output_dir"] = output_dir
        recent = raw.get("recent")
        if isinstance(recent, list):
            self._data["recent"] = [entry for entry in recent if isinstance(entry, dict)][:DEFAULT_RECENT_LIMIT]

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            # A read-only profile folder should never break downloading.
            pass

    def get_output_dir(self) -> str:
        with self._lock:
            return str(self._data["output_dir"])

    def set_output_dir(self, value: str) -> str:
        cleaned = str(Path(value).expanduser())
        with self._lock:
            self._data["output_dir"] = cleaned
            self._save()
            return cleaned

    def recent(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._data.get("recent", [])]

    def add_recent(self, entry: dict[str, Any]) -> None:
        with self._lock:
            recent = [item for item in self._data.get("recent", []) if item.get("id") != entry.get("id")]
            recent.insert(0, dict(entry))
            self._data["recent"] = recent[:DEFAULT_RECENT_LIMIT]
            self._save()

    def clear_recent(self) -> None:
        with self._lock:
            self._data["recent"] = []
            self._save()
