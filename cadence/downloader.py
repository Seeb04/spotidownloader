"""Download engines, link inspection and tool checks.

Two engines sit behind one job interface:

* yt-dlp handles YouTube and the thousands of sites it supports. Its progress
  and postprocessor hooks give byte-accurate download stats and tell us when
  FFmpeg starts merging, decoding or tagging.
* spotDL handles Spotify. BoingBoing Downloader reads the track list from Spotify's embed
  page, finds a YouTube match for each track with yt-dlp's fast flat search,
  and hands that match to spotDL so it can fetch, convert and tag the audio.
  This avoids spotDL's slow, retry-prone Spotify API client and lets progress
  callbacks report real percentages for every track.
"""

from __future__ import annotations

import asyncio
import copy
import difflib
import importlib.metadata
import importlib.util
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from .errors import AppError, DownloadCancelled, classify_exception
from .metadata import embed_cover_art, embed_wav_metadata, fetch_cover, lookup_itunes_track
from .spotify import build_spotdl_song, resolve_spotify
from .utils import (
    is_spotify_url,
    normalize_url,
    source_key,
    source_label,
    spotify_link_info,
    truncate,
)

# Prefix placed at the start of every downloaded media file.
FILENAME_PREFIX = "BoingBoingInititated"

# ── Stage plans ──────────────────────────────────────────────────────────────

YTDLP_SINGLE_STAGES = [
    {"key": "fetching", "label": "Fetch"},
    {"key": "downloading", "label": "Download"},
    {"key": "decoding", "label": "Decode"},
    {"key": "finishing", "label": "Finish"},
]
YTDLP_COLLECTION_STAGES = [
    {"key": "fetching", "label": "Fetch"},
    {"key": "downloading", "label": "Download"},
    {"key": "finishing", "label": "Finish"},
]
SPOTIFY_SINGLE_STAGES = [
    {"key": "fetching", "label": "Fetch"},
    {"key": "matching", "label": "Match"},
    {"key": "downloading", "label": "Download"},
    {"key": "decoding", "label": "Decode"},
    {"key": "finishing", "label": "Finish"},
]
SPOTIFY_COLLECTION_STAGES = [
    {"key": "fetching", "label": "Fetch"},
    {"key": "matching", "label": "Match"},
    {"key": "downloading", "label": "Download"},
    {"key": "finishing", "label": "Finish"},
]


def stages_for(source: str, collection: bool) -> list[dict[str, str]]:
    if source == "spotify":
        return copy.deepcopy(SPOTIFY_COLLECTION_STAGES if collection else SPOTIFY_SINGLE_STAGES)
    return copy.deepcopy(YTDLP_COLLECTION_STAGES if collection else YTDLP_SINGLE_STAGES)


# ── Tool discovery ───────────────────────────────────────────────────────────

_version_cache: dict[str, str | None] = {}
_ffmpeg_cache: dict[str, Any] = {}


def _windows_no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _local_ffmpeg_candidates() -> list[Path]:
    """Return local FFmpeg locations, installed bundle first then source vendor."""

    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    roots: list[Path] = []
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
    else:
        roots.append(Path(__file__).resolve().parent.parent)
    candidates: list[Path] = []
    for root in roots:
        candidates.append(root / "ffmpeg" / "bin" / name)
        candidates.append(root / "vendor" / "ffmpeg" / "bin" / name)
    return candidates


def find_ffmpeg() -> str | None:
    for candidate in _local_ffmpeg_candidates():
        if candidate.is_file():
            return str(candidate)
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        from spotdl.utils.ffmpeg import get_ffmpeg_path  # type: ignore

        path = get_ffmpeg_path()
        if path and Path(path).is_file():
            return str(path)
    except Exception:
        pass
    candidates = [
        Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
        Path(r"C:\Program Files\ffmpeg\bin\ffmpeg.exe"),
        Path.home() / "ffmpeg" / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"),
        Path.home() / "scoop" / "shims" / "ffmpeg.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def find_ffprobe(ffmpeg_exe: str | None = None) -> str | None:
    resolved_ffmpeg = ffmpeg_exe or find_ffmpeg()
    if resolved_ffmpeg:
        sibling = Path(resolved_ffmpeg).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
        if sibling.is_file():
            return str(sibling)
    exe = shutil.which("ffprobe")
    if exe:
        return exe
    return None


def _local_js_runtime_candidates() -> list[Path]:
    """Return local QuickJS locations, installed bundle first then source vendor."""

    name = "qjs.exe" if os.name == "nt" else "qjs"
    roots: list[Path] = []
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
    else:
        roots.append(Path(__file__).resolve().parent.parent)
    candidates: list[Path] = []
    for root in roots:
        candidates.append(root / "js" / name)
        candidates.append(root / "vendor" / "quickjs" / name)
    return candidates


def find_js_runtime() -> str | None:
    """Return a QuickJS executable for yt-dlp, if one is bundled or on PATH."""

    for candidate in _local_js_runtime_candidates():
        if candidate.is_file():
            return str(candidate)
    return shutil.which("qjs")


def _distribution_version(dist_name: str) -> str | None:
    if dist_name in _version_cache:
        return _version_cache[dist_name]
    version: str | None = None
    try:
        version = importlib.metadata.version(dist_name)
    except Exception:
        # Frozen builds can lack package metadata; fall back to module attrs.
        try:
            if dist_name == "yt-dlp":
                import yt_dlp.version  # type: ignore

                version = getattr(yt_dlp.version, "__version__", None)
            elif dist_name == "spotdl":
                import spotdl  # type: ignore

                version = getattr(spotdl, "__version__", None)
        except Exception:
            version = None
    _version_cache[dist_name] = version
    return version


def _ffmpeg_version(ffmpeg_exe: str | None) -> str | None:
    if not ffmpeg_exe:
        return None
    if "version" in _ffmpeg_cache and _ffmpeg_cache.get("path") == ffmpeg_exe:
        return _ffmpeg_cache["version"]
    version: str | None = None
    try:
        result = subprocess.run(
            [ffmpeg_exe, "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=_windows_no_window(),
        )
        first_line = (result.stdout or result.stderr or "").splitlines()[0]
        match = re.search(r"ffmpeg version (\S+)", first_line, flags=re.IGNORECASE)
        version = match.group(1) if match else first_line[:60]
    except Exception:
        version = None
    _ffmpeg_cache.update({"path": ffmpeg_exe, "version": version})
    return version


def get_health() -> dict[str, Any]:
    yt_dlp_available = importlib.util.find_spec("yt_dlp") is not None
    spotdl_available = importlib.util.find_spec("spotdl") is not None
    ffmpeg_exe = find_ffmpeg()
    ffprobe_exe = find_ffprobe(ffmpeg_exe)
    tools = {
        "yt_dlp": {
            "available": yt_dlp_available,
            "version": _distribution_version("yt-dlp") if yt_dlp_available else None,
        },
        "spotdl": {
            "available": spotdl_available,
            "version": _distribution_version("spotdl") if spotdl_available else None,
        },
        "ffmpeg": {
            "available": bool(ffmpeg_exe),
            "version": _ffmpeg_version(ffmpeg_exe),
            "path": ffmpeg_exe,
        },
        "ffprobe": {
            "available": bool(ffprobe_exe),
            "path": ffprobe_exe,
        },
    }
    return {"tools": tools, "all_ready": all(tools[name]["available"] for name in ("yt_dlp", "spotdl", "ffmpeg"))}


def _require_ytdlp() -> Any:
    try:
        import yt_dlp  # type: ignore

        return yt_dlp
    except Exception as exc:
        raise AppError(
            "YTDLP_MISSING",
            "yt-dlp isn't installed",
            "BoingBoing Downloader uses yt-dlp to read links and download media, but it isn't available in this Python environment.",
            "Run: python -m pip install yt-dlp: then restart BoingBoing Downloader.",
            detail=str(exc),
            status=503,
        ) from exc


def _require_ffmpeg() -> str:
    ffmpeg_exe = find_ffmpeg()
    if not ffmpeg_exe:
        raise AppError(
            "FFMPEG_MISSING",
            "FFmpeg is missing",
            "BoingBoing Downloader needs FFmpeg to convert, merge and finish downloads, but couldn't find it.",
            "Install FFmpeg and ffprobe on the server PATH, or rebuild the worker container so its bundled FFmpeg is restored.",
            status=503,
        )
    return ffmpeg_exe


# ── Inspection cache ─────────────────────────────────────────────────────────

_INSPECT_TTL = 600.0
_inspect_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_inspect_lock = threading.Lock()


def _remember_inspect(keys: list[str], info: dict[str, Any]) -> None:
    now = time.time()
    with _inspect_lock:
        for key in keys:
            if key:
                _inspect_cache[key] = (now, copy.deepcopy(info))


def clear_inspect_cache() -> None:
    with _inspect_lock:
        _inspect_cache.clear()


def peek_inspect_cache(url: str) -> dict[str, Any] | None:
    """Return a recent inspection for ``url`` if one exists (for job seeding)."""

    try:
        norm = normalize_url(url)
    except AppError:
        return None
    candidates = [norm]
    if is_spotify_url(norm):
        try:
            candidates.append(spotify_link_info(norm)[2])
        except AppError:
            pass
    now = time.time()
    with _inspect_lock:
        for key in candidates:
            cached = _inspect_cache.get(key)
            if cached and now - cached[0] < _INSPECT_TTL:
                return copy.deepcopy(cached[1])
    return None


def inspect_link(url: str) -> dict[str, Any]:
    """Read metadata for a link without downloading it."""

    norm = normalize_url(url)
    if is_spotify_url(norm):
        kind, item_id, canonical = spotify_link_info(norm)
        info = resolve_spotify(canonical)
        _remember_inspect([canonical, norm], info)
        return info
    info = _inspect_ytdlp(norm)
    _remember_inspect([norm], info)
    return info


class _SilentYdlLogger:
    """Swallow yt-dlp's console output when we classify errors ourselves."""

    def debug(self, message: str) -> None:
        return None

    def info(self, message: str) -> None:
        return None

    def warning(self, message: str) -> None:
        return None

    def error(self, message: str) -> None:
        return None


def _inspect_ytdlp(url: str) -> dict[str, Any]:
    yt_dlp = _require_ytdlp()
    label = source_label(url)
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "playlistend": 10,
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 2,
        "extractor_retries": 1,
        "nocolor": True,
        "logger": _SilentYdlLogger(),
    }
    js_runtime = find_js_runtime()
    if js_runtime:
        opts["js_runtimes"] = {"quickjs": {"path": js_runtime}}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        payload = classify_exception(exc, context="inspect")
        status = 502 if payload["code"] in ("NETWORK_ERROR", "RATE_LIMITED") else 422
        raise AppError(payload["code"], payload["title"], payload["message"], payload.get("hint"), payload.get("detail"), status=status) from exc

    if not isinstance(info, dict):
        raise AppError(
            "INSPECT_FAILED",
            "Couldn't read that link",
            "The site returned an empty response.",
            "Check the link in your browser, then paste it again.",
            status=422,
        )

    raw_entries = info.get("entries")
    entries = [entry for entry in raw_entries if isinstance(entry, dict)] if raw_entries else []
    is_playlist = info.get("_type") in ("playlist", "multi_video") and bool(entries)

    if is_playlist:
        kind = "playlist"
        title = str(info.get("playlist_title") or info.get("title") or "Playlist").strip()
        creator = str(info.get("uploader") or info.get("channel") or info.get("playlist_uploader") or label).strip()
        item_count = int(info.get("playlist_count") or info.get("n_entries") or len(entries))
        known = [entry.get("duration") for entry in entries if isinstance(entry.get("duration"), (int, float))]
        duration = int(sum(known)) if known and len(known) == len(entries) else None
    else:
        kind = "video"
        title = str(info.get("title") or "Untitled").strip()
        creator = str(info.get("uploader") or info.get("channel") or label).strip()
        item_count = 1
        duration = int(info["duration"]) if isinstance(info.get("duration"), (int, float)) else None

    thumbnail = info.get("thumbnail")
    if not thumbnail:
        thumbs = info.get("thumbnails") or []
        thumbnail = next((t.get("url") for t in reversed(thumbs) if isinstance(t, dict) and t.get("url")), None)
    if not thumbnail:
        for entry in entries:
            thumbs = entry.get("thumbnails") or []
            candidate = next((t.get("url") for t in reversed(thumbs) if isinstance(t, dict) and t.get("url")), None)
            if candidate:
                thumbnail = candidate
                break
            if entry.get("id") and source_key(url) == "youtube":
                thumbnail = f"https://i.ytimg.com/vi/{entry['id']}/hqdefault.jpg"
                break

    items: list[dict[str, Any]] = []
    if is_playlist:
        for index, entry in enumerate(entries):
            entry_title = str(entry.get("title") or f"Track {index + 1}")
            items.append(
                {
                    "index": index,
                    "title": entry_title,
                    "subtitle": str(entry.get("uploader") or entry.get("channel") or ""),
                    "duration": int(entry["duration"]) if isinstance(entry.get("duration"), (int, float)) else None,
                    "url": entry.get("url") or entry.get("webpage_url") or "",
                }
            )
    else:
        items.append({"index": 0, "title": title, "subtitle": creator, "duration": duration, "url": info.get("webpage_url") or url})

    return {
        "url": url,
        "requested_url": url,
        "source": source_key(url) or "web",
        "source_label": label,
        "kind": kind,
        "kind_label": "Playlist" if is_playlist else "Video",
        "title": title,
        "creator": creator,
        "thumbnail_url": thumbnail,
        "duration": duration,
        "item_count": item_count,
        "items": items,
        "release_year": int(info["release_year"]) if isinstance(info.get("release_year"), int) else None,
        "collection_id": info.get("id"),
        "explicit": False,
    }


# ── Image proxy for thumbnails ───────────────────────────────────────────────

_MAX_IMAGE_BYTES = 6_000_000


def fetch_image(url: str, *, timeout: float = 7.0) -> tuple[bytes, str]:
    """Fetch a remote thumbnail for the local interface."""

    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise AppError("BAD_IMAGE_URL", "Invalid image address", "The thumbnail address isn't a web URL.", status=400)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            data = response.read(_MAX_IMAGE_BYTES + 1)
    except Exception as exc:
        raise AppError("IMAGE_UNAVAILABLE", "Thumbnail unavailable", "The thumbnail couldn't be loaded.", status=502, detail=str(exc)) from exc
    if len(data) > _MAX_IMAGE_BYTES:
        raise AppError("IMAGE_TOO_LARGE", "Thumbnail too large", "The image exceeded the size limit.", status=502)
    if not content_type.startswith("image/"):
        # Some CDNs omit or mislabel the type; sniff the first bytes.
        if data[:3] == b"\xff\xd8\xff":
            content_type = "image/jpeg"
        elif data[:8] == b"\x89PNG\r\n\x1a\n":
            content_type = "image/png"
        elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            content_type = "image/webp"
        else:
            raise AppError("IMAGE_INVALID", "Thumbnail unavailable", "The server didn't return an image.", status=502)
    return data, content_type


# ── yt-dlp engine ────────────────────────────────────────────────────────────

_PP_LABELS = {
    # yt-dlp uses short keys for some postprocessors and full class names for
    # others depending on how they were configured. Cover both spellings.
    "Merger": "Merging video and audio",
    "ExtractAudio": "Decoding audio",
    "FFmpegExtractAudio": "Decoding audio",
    "VideoConvertor": "Converting video",
    "FFmpegVideoConvertor": "Converting video",
    "VideoRemuxer": "Remuxing video",
    "FFmpegVideoRemuxer": "Remuxing video",
    "Metadata": "Writing metadata",
    "FFmpegMetadata": "Writing metadata",
    "EmbedThumbnail": "Embedding cover art",
    "ThumbnailsConvertor": "Preparing cover art",
    "MoveFiles": "Saving file",
    "SponsorBlock": "Removing sponsor segments",
    "ModifyChapters": "Trimming chapters",
    "SplitChapters": "Splitting chapters",
    "EmbedSubtitle": "Embedding subtitles",
    "SubtitlesConvertor": "Converting subtitles",
}


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _human_bytes(value: float | int | None) -> str:
    if value is None:
        return ""
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def _human_eta(seconds: float | int | None) -> str:
    if seconds is None:
        return ""
    total = max(0, int(seconds))
    if total < 60:
        return f"{total}s"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _clean_tool_message(message: str) -> str:
    return _ANSI_RE.sub("", str(message or "")).replace("\x1b", "").strip()


class _YdlLogger:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    def debug(self, message: str) -> None:
        return None

    def info(self, message: str) -> None:
        return None

    @staticmethod
    def _is_noise(text: str) -> bool:
        lowered = text.lower()
        return any(
            token in lowered
            for token in (
                "nsig extraction failed",
                "challenge solving failed",
                "error solving n challenge",
                "n challenge request",
                "supported javascript runtime",
                "some formats may be missing",
                "jsc]",
            )
        )

    def warning(self, message: str) -> None:
        text = _clean_tool_message(message)
        if text and not self._is_noise(text):
            self.ctx.log("warn", truncate(text, 220))

    def error(self, message: str) -> None:
        text = _clean_tool_message(message)
        if text:
            self.ctx.log("error", truncate(text, 260))


class _YtDlpJob:
    def __init__(self, ctx: Any, opts: dict[str, Any]) -> None:
        self.ctx = ctx
        self.opts = opts
        self.mode = opts["mode"]
        self.fmt = opts["format"]
        self.quality = opts.get("quality") or "Best"
        self.expected_per_item = 2 if self.mode == "video" else 1
        self.total_items = max(1, int(opts.get("item_count") or 1))
        self.collection = bool(opts.get("kind") == "playlist" or self.total_items > 1)
        self.done_keys: set[str] = set()
        self.piece_keys: set[str] = set()
        self.last_idx = 0
        self.current_pct = 0.0
        self.current_idx: int | None = None
        self.started_items: set[int] = set()
        self.pp_started: set[tuple[int, str]] = set()
        self.saved_logged: set[int] = set()
        self.files_added: set[str] = set()
        self.finished = False
        self.fields_set = False
        self.touched_paths: set[str] = set()
        # A private filename for yt-dlp's playlist-level cover image. Without
        # this, a playlist job sharing a folder with other batch jobs could not
        # tell its own cover residue apart from another job's item thumbnail.
        self.playlist_cover_token = uuid.uuid4().hex[:12]
        try:
            self.preexisting_names = {entry.name for entry in Path(opts["output_dir"]).iterdir()}
        except OSError:
            self.preexisting_names = set()
        self.ctx.configure_stages(stages_for("ytdlp", self.collection))

    def cleanup_partials(self) -> list[str]:
        """Remove leftover .part/.ytdl files and freshly generated thumbnails.

        Only files touched by this job's hooks are considered, and thumbnails
        are removed only when they did not exist before the job started.
        """

        removed: list[str] = []
        seen: set[str] = set()
        for raw in self.touched_paths:
            path = Path(raw)
            candidates: list[Path] = [
                path.with_name(path.name + ".part"),
                path.with_name(path.name + ".ytdl"),
                path.with_name(path.name + ".temp"),
            ]
            for pattern in (path.name + ".part*", path.name + ".ytdl*"):
                try:
                    candidates.extend(path.parent.glob(pattern))
                except OSError:
                    pass
            for extension in (".webp", ".jpg", ".jpeg", ".png"):
                try:
                    thumbnail = path.with_suffix(extension)
                except ValueError:
                    continue
                if thumbnail.name not in self.preexisting_names:
                    candidates.append(thumbnail)
            for candidate in candidates:
                key = str(candidate)
                if key in seen or key in self.files_added:
                    continue
                seen.add(key)
                try:
                    if candidate.is_file():
                        candidate.unlink()
                        removed.append(key)
                except OSError:
                    pass
        # yt-dlp's writethumbnail option can also drop a playlist-level cover
        # image next to the downloads. It uses this job's private template, so
        # cleaning only that token's files never touches another concurrent
        # job's item thumbnail in the same batch folder.
        pattern = f".boingboing-playlist-cover-{self.playlist_cover_token}.*"
        try:
            for entry in Path(self.opts["output_dir"]).glob(pattern):
                key = str(entry)
                if key in seen or key in self.files_added or not entry.is_file():
                    continue
                seen.add(key)
                try:
                    entry.unlink()
                    removed.append(key)
                except OSError:
                    pass
        except OSError:
            pass
        return removed

    def _promote_to_collection(self, total: int | None = None, idx: int = 0) -> None:
        if total:
            self.total_items = max(self.total_items, total)
        self.total_items = max(self.total_items, idx + 1)
        if not self.collection:
            self.collection = True
            self.ctx.configure_stages(stages_for("ytdlp", True))

    def _index_from_info(self, info: dict[str, Any]) -> int:
        raw = info.get("playlist_index")
        if isinstance(raw, (int, float)) and raw >= 1:
            return int(raw) - 1
        return self.last_idx if self.collection else 0

    def _done_pieces(self, idx: int) -> int:
        prefix = f"{idx}:"
        return sum(1 for key in self.done_keys if key.startswith(prefix))

    def _item_dl_fraction(self, idx: int, current_pct: float = 0.0) -> float:
        done = self._done_pieces(idx)
        return _clamp((done + (current_pct if self.current_idx == idx else 0.0)) / self.expected_per_item)

    def _key_for(self, idx: int, filename: str, format_id: str) -> str:
        return f"{idx}:{os.path.basename(filename or '')}:{format_id}"

    def _tag_wav_file(self, path: Path, info: dict[str, Any]) -> None:
        """yt-dlp/FFmpeg don't write tags into WAV; add ID3 tags ourselves."""

        title = str(info.get("title") or "").strip()
        artist = str(info.get("artist") or info.get("creator") or info.get("uploader") or info.get("channel") or "").strip()
        album = str(info.get("album") or "").strip()
        date = str(info.get("release_date") or info.get("upload_date") or "").strip()
        if len(date) == 8 and date.isdigit():
            date = f"{date[:4]}-{date[4:6]}-{date[6:]}"
        genre = info.get("genre") or ""
        if isinstance(genre, list):
            genre = genre[0] if genre else ""
        track = info.get("track_number")
        ok = embed_wav_metadata(
            str(path),
            title=title,
            artist=artist,
            album=album,
            date=date,
            genre=str(genre or ""),
            track_number=track if isinstance(track, int) else None,
        )
        if not ok:
            self.ctx.log("warn", f"Could not write tags for {truncate(title or path.name, 54)}")

    def _enter_downloading(self, title: str) -> None:
        self.ctx.set_stage(
            "downloading",
            8,
            "Downloading video" if self.mode == "video" else "Downloading audio",
            f"{truncate(title, 46)}" if not self.collection else f"Track 1 of {self.total_items} · {truncate(title, 38)}",
            indeterminate=False,
        )

    def progress_hook(self, d: dict[str, Any]) -> None:
        self.ctx.check_cancelled()
        info = d.get("info_dict") or {}
        status = d.get("status")

        raw_total = info.get("n_entries") if isinstance(info.get("n_entries"), (int, float)) else None
        if not raw_total:
            raw_total = info.get("playlist_count") if isinstance(info.get("playlist_count"), (int, float)) else None
        candidate_total = int(raw_total) if raw_total and raw_total > 1 else None
        idx = self._index_from_info(info)
        if candidate_total or idx > 0:
            self._promote_to_collection(candidate_total, idx)

        total = self.total_items
        self.ctx.set_context(current_item=idx, total_items=total)
        title = str(info.get("title") or f"Track {idx + 1}").strip()
        uploader = str(info.get("uploader") or info.get("channel") or "").strip()
        duration = info.get("duration") if isinstance(info.get("duration"), (int, float)) else None

        if not self.fields_set:
            self.fields_set = True
            if self.collection:
                playlist_title = info.get("playlist_title") or info.get("playlist")
                if isinstance(playlist_title, str) and playlist_title.strip():
                    self.ctx.set_fields(title=playlist_title.strip())
                playlist_creator = info.get("playlist_uploader") or info.get("playlist_channel") or uploader
                if playlist_creator:
                    self.ctx.set_fields(creator=str(playlist_creator).strip())
            else:
                self.ctx.set_fields(title=title, creator=uploader)

        filename = str(d.get("filename") or info.get("filename") or "")
        if filename:
            self.touched_paths.add(filename)
        tmpfilename = d.get("tmpfilename")
        if tmpfilename:
            self.touched_paths.add(str(tmpfilename))
        format_id = str(info.get("format_id") or "")
        key = self._key_for(idx, filename, format_id)
        if key not in self.piece_keys:
            self.piece_keys.add(key)
            if not self.started_items:
                # Let the details show immediately even before bytes arrive.
                pass

        if idx not in self.started_items:
            self.started_items.add(idx)
            self.ctx.update_item(
                idx,
                title=title,
                subtitle=uploader,
                duration=duration,
                status="downloading",
                status_label="Downloading",
                progress=1.0,
            )
            suffix = f" ({idx + 1} of {total})" if self.collection else ""
            self.ctx.log("info", f"Downloading {truncate(title, 58)}{suffix}")
            if not self.collection:
                self._enter_downloading(title)

        if status == "downloading":
            downloaded = _num(d.get("downloaded_bytes")) or 0.0
            total_bytes = _num(d.get("total_bytes")) or _num(d.get("total_bytes_estimate"))
            speed = _num(d.get("speed"))
            eta = _num(d.get("eta"))
            pct = _clamp(downloaded / total_bytes) if total_bytes else 0.0
            self.current_idx = idx
            self.current_pct = pct
            item_frac = self._item_dl_fraction(idx, pct)
            item_progress = round(item_frac * 80, 1)
            self.ctx.update_item(
                idx,
                title=title,
                subtitle=uploader,
                duration=duration,
                status="downloading",
                status_label="Downloading",
                progress=item_progress,
            )
            if self.collection:
                overall = 8 + ((idx + item_frac) / total) * 86
                detail = f"Track {idx + 1} of {total} · {truncate(title, 36)}"
            else:
                overall = 8 + item_frac * 64
                detail = f"{truncate(title, 48)}"
            self.ctx.set_transfer(downloaded, total_bytes, speed, eta)
            self.ctx.set_stage(
                "downloading",
                overall,
                "Downloading video" if self.mode == "video" else "Downloading audio",
                detail,
                indeterminate=total_bytes is None,
            )

        elif status == "finished":
            if key not in self.piece_keys:
                prefix = f"{idx}:"
                base = os.path.basename(filename or "")
                matches = [
                    seen
                    for seen in self.piece_keys
                    if seen.startswith(prefix) and base and base in seen and seen not in self.done_keys
                ]
                if matches:
                    key = matches[-1]
                else:
                    self.piece_keys.add(key)
            if key not in self.done_keys:
                self.done_keys.add(key)
            if self.current_idx == idx:
                self.current_pct = 0.0
            self.ctx.set_transfer(None, None, None, None)

    def pp_hook(self, d: dict[str, Any]) -> None:
        self.ctx.check_cancelled()
        status = d.get("status")
        if status not in ("started", "processing", "finished"):
            return
        pp_name = str(d.get("postprocessor") or "Postprocessor")
        friendly = _PP_LABELS.get(pp_name, "Processing media")
        info = d.get("info_dict") or {}
        idx = self._index_from_info(info)
        total = self.total_items
        title = str(info.get("title") or f"Track {idx + 1}").strip()
        is_move = pp_name == "MoveFiles"

        if status == "started":
            if not is_move and (idx, pp_name) not in self.pp_started:
                suffix = f" ({idx + 1} of {total})" if self.collection else ""
                self.ctx.log("info", f"{friendly}: {truncate(title, 52)}{suffix}")
            self.pp_started.add((idx, pp_name))

            if is_move:
                self.ctx.update_item(idx, status="finishing", status_label="Saving file", progress=97.0)
                if self.collection:
                    if idx + 1 >= total:
                        self.ctx.set_stage("finishing", 96, "Finishing up", "All tracks are in. Wrapping up…", indeterminate=False)
                    else:
                        overall = 8 + ((idx + 0.985) / total) * 86
                        self.ctx.set_stage(
                            "downloading",
                            overall,
                            "Downloading video" if self.mode == "video" else "Downloading audio",
                            f"Track {idx + 1} of {total} · saving {truncate(title, 32)}",
                            indeterminate=False,
                        )
                else:
                    self.ctx.set_stage("finishing", 96, "Finishing up", f"Saving {truncate(title, 44)}", indeterminate=False)
                self.ctx.set_transfer(None, None, None, None)
                return

            self.ctx.update_item(idx, status="decoding", status_label=friendly, progress=82.0)
            if self.collection:
                overall = 8 + ((idx + 0.90) / total) * 86
                self.ctx.set_stage(
                    "downloading",
                    min(94.0, overall),
                    friendly,
                    f"Track {idx + 1} of {total} · {truncate(title, 34)}",
                    indeterminate=True,
                )
            else:
                self.ctx.set_stage("decoding", 76, friendly, f"{truncate(title, 46)}", indeterminate=True)
            self.ctx.set_transfer(None, None, None, None)

        elif status == "finished":
            if is_move:
                filepath = info.get("filepath") or info.get("_filename")
                saved = False
                if filepath:
                    path_obj = Path(str(filepath))
                    if path_obj.exists():
                        self.ctx.add_file(str(path_obj))
                        self.files_added.add(str(path_obj))
                        if path_obj.suffix.lower() == ".wav":
                            self._tag_wav_file(path_obj, info)
                        saved = True
                self.ctx.update_item(idx, status="done", status_label="Saved", progress=100.0)
                if idx not in self.saved_logged:
                    self.saved_logged.add(idx)
                    suffix = f" ({idx + 1} of {total})" if self.collection else ""
                    self.ctx.log("success", f"Saved {truncate(title, 55)}{suffix}")
                if self.collection:
                    if idx + 1 >= total:
                        self.ctx.set_stage("finishing", 97, "Finishing up", "All tracks are in. Wrapping up…", indeterminate=False)
                    else:
                        overall = 8 + ((idx + 1) / total) * 86
                        self.ctx.set_stage(
                            "downloading",
                            min(94.0, overall),
                            "Downloading video" if self.mode == "video" else "Downloading audio",
                            f"Track {idx + 1} of {total} complete",
                            indeterminate=False,
                        )
                else:
                    self.ctx.set_stage("finishing", 98, "Finishing up", f"{truncate(title, 46)} is saved", indeterminate=False)
            else:
                self.ctx.update_item(idx, progress=90.0)
                if self.collection:
                    overall = 8 + ((idx + 0.94) / total) * 86
                    self.ctx.set_stage(
                        "downloading",
                        min(94.0, overall),
                        friendly,
                        f"Track {idx + 1} of {total} · {truncate(title, 34)}",
                        indeterminate=True,
                    )
                else:
                    self.ctx.set_stage("decoding", 88, friendly, f"{truncate(title, 46)}", indeterminate=True)

        elif status == "processing":
            # The animated indicator is already on from the "started" event;
            # keep things quiet while FFmpeg works.
            return


def _build_ytdlp_options(job: _YtDlpJob, yt_dlp: Any, ffmpeg_exe: str) -> dict[str, Any]:
    ffmpeg_dir = str(Path(ffmpeg_exe).parent)
    ffprobe_exe = find_ffprobe(ffmpeg_exe)
    out_dir = Path(job.opts["output_dir"])

    options: dict[str, Any] = {
        "outtmpl": {
            "default": str(out_dir / f"{FILENAME_PREFIX} - %(title)s.%(ext)s"),
            "pl_thumbnail": str(out_dir / f".boingboing-playlist-cover-{job.playlist_cover_token}.%(ext)s"),
        },
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "nocolor": True,
        "color": "no_color",
        "noplaylist": True,
        "ignoreerrors": False,
        "windowsfilenames": True,
        "overwrites": True,
        "continuedl": True,
        "retries": 5,
        "fragment_retries": 5,
        "file_access_retries": 3,
        "extractor_retries": 2,
        "socket_timeout": 30,
        "concurrent_fragment_downloads": 4,
        "trim_file_name": 160,
        "ffmpeg_location": ffmpeg_dir,
        "logger": _YdlLogger(job.ctx),
        "progress_hooks": [job.progress_hook],
        "postprocessor_hooks": [job.pp_hook],
    }
    js_runtime = find_js_runtime()
    if js_runtime:
        options["js_runtimes"] = {"quickjs": {"path": js_runtime}}

    if job.mode == "audio":
        fmt = job.fmt
        lossy = fmt in ("mp3", "m4a", "opus", "ogg")
        # yt-dlp's extractor codec table calls Ogg Vorbis "vorbis"; passing
        # "ogg" raises KeyError('ogg'). The resulting file extension is still .ogg.
        codec = "vorbis" if fmt == "ogg" else fmt
        postprocessors: list[dict[str, Any]] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": codec,
                "preferredquality": "320" if lossy else "0",
            }
        ]
        postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})
        # yt-dlp can embed thumbnails in mp3, m4a, flac, ogg and opus. WAV
        # does not support embedded artwork, but still receives FFmpeg tags.
        if fmt in ("mp3", "m4a", "flac", "ogg", "opus") and ffprobe_exe:
            options["writethumbnail"] = True
            postprocessors.append({"key": "EmbedThumbnail"})
        options["format"] = "bestaudio/best"
        options["postprocessors"] = postprocessors
    else:
        quality = job.quality or "Best"
        if quality == "Best":
            options["format"] = "bestvideo+bestaudio/best"
        else:
            height = int(quality[:-1]) if quality.endswith("p") and quality[:-1].isdigit() else 1080
            options["format"] = f"bestvideo[height<={height}]+bestaudio/best[height<={height}]"
        options["merge_output_format"] = "mp4"
        video_postprocessors: list[dict[str, Any]] = [{"key": "FFmpegMetadata", "add_metadata": True}]
        if ffprobe_exe:
            options["writethumbnail"] = True
            video_postprocessors.append({"key": "EmbedThumbnail"})
        options["postprocessors"] = video_postprocessors
    return options


def _run_ytdlp_job(ctx: Any, opts: dict[str, Any]) -> dict[str, Any] | None:
    yt_dlp = _require_ytdlp()
    ffmpeg_exe = _require_ffmpeg()
    job = _YtDlpJob(ctx, opts)
    out_dir = Path(opts["output_dir"])

    ctx.set_stage("fetching", 2, "Reading link details", f"Checking {source_label(opts['url'])} for available formats", indeterminate=True)
    ctx.log("info", f"Reading link details from {source_label(opts['url'])}")
    ctx.check_cancelled()

    options = _build_ytdlp_options(job, yt_dlp, ffmpeg_exe)
    ctx.log("info", "Starting download" + (" as audio" if job.mode == "audio" else " with video"))
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.download([opts["url"]])
    except DownloadCancelled:
        removed = job.cleanup_partials()
        if removed:
            ctx.log("info", f"Removed {len(removed)} unfinished temporary file{'s' if len(removed) != 1 else ''}.")
        raise
    except Exception as exc:
        removed = job.cleanup_partials()
        if removed:
            ctx.log("info", f"Cleaned up {len(removed)} unfinished temporary file{'s' if len(removed) != 1 else ''}.")
        if ctx.cancelled:
            raise DownloadCancelled() from exc
        # If a hook already saved a file before a later failure, keep it but
        # still report the failure honestly.
        info = classify_exception(exc, context="download")
        raise AppError(info["code"], info["title"], info["message"], info.get("hint"), info.get("detail"), status=502) from exc

    # Remove cover-image residue (e.g. a playlist-level thumbnail) before
    # reporting success. This only touches images that did not exist before.
    job.cleanup_partials()
    if ctx.cancelled:
        raise DownloadCancelled()
    if not job.files_added:
        # yt-dlp succeeded but no MoveFiles hook gave us a path. Look for the
        # files in the destination before giving up.
        raise AppError(
            "NO_FILE_SAVED",
            "The download finished without a file",
            "The site reported success, but no saved file could be found.",
            "Check that the destination folder is writable and try again.",
            status=500,
        )
    if not job.collection:
        ctx.update_item(0, status="done", status_label="Saved", progress=100.0)
    ctx.set_transfer(None, None, None, None)
    ctx.set_stage("finishing", 99, "Finishing up", "Almost there…", indeterminate=False)
    return None


# ── Spotify engine ───────────────────────────────────────────────────────────

_PENALTY_WORDS = (
    "cover", "karaoke", "instrumental", "reaction", "lyrics", "tutorial", "slowed",
    "nightcore", "8d", "mashup", "parody", "sped up", "speed up", "remix",
)
_BONUS_WORDS = ("official audio", "official video", "official", "topic", "vevo", "audio")


def _norm_words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _find_audio_match(title: str, artists: str, duration: int | None) -> str | None:
    """Search YouTube (fast, flat) and score the candidates against the track."""

    yt_dlp = _require_ytdlp()
    query = f"{artists} - {title}".strip(" -") or title
    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
        "noplaylist": True,
        "socket_timeout": 15,
        "retries": 2,
        "extractor_retries": 1,
        "nocolor": True,
        "logger": _SilentYdlLogger(),
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(f"ytsearch6:{query}", download=False)
    except Exception as exc:
        payload = classify_exception(exc, context="inspect")
        raise AppError(
            payload["code"],
            payload["title"],
            f"Searching for {truncate(title, 48)} failed.",
            payload.get("hint") or "Check your internet connection and try again.",
            payload.get("detail"),
            status=502,
        ) from exc

    entries = [entry for entry in (info or {}).get("entries", []) if isinstance(entry, dict) and entry.get("id")]
    if not entries:
        return None

    want = _norm_words(f"{artists} {title}")
    want_words = set(want.split())
    target = float(duration or 0)
    artist_parts = [_norm_words(part) for part in str(artists).split(",") if len(_norm_words(part)) >= 2]

    def score(entry: dict[str, Any], position: int) -> float:
        candidate = _norm_words(str(entry.get("title") or ""))
        channel = _norm_words(f"{entry.get('uploader') or ''} {entry.get('channel') or ''}")
        similarity = difflib.SequenceMatcher(None, candidate, want).ratio()
        duration_score = 0.55
        entry_duration = entry.get("duration")
        if target > 0 and isinstance(entry_duration, (int, float)) and entry_duration > 0:
            duration_score = max(0.0, 1.0 - abs(float(entry_duration) - target) / max(target * 0.2, 20.0))
        value = 0.72 * similarity + 0.28 * duration_score

        # Prefer official uploads over re-uploads. A channel named after the
        # artist, or an auto-generated "Artist - Topic" channel, is the best
        # signal; official-video wording and view count break ties.
        if any(part in channel for part in artist_parts):
            value += 0.24
        if "topic" in channel or "vevo" in channel:
            value += 0.08
        if any(word in candidate for word in _BONUS_WORDS):
            value += 0.06

        # Penalise karaoke/cover/lyric re-uploads unless the user's own title
        # asks for that kind of version. Check the channel too, because many
        # re-uploads only reveal themselves there (e.g. "Amazing Lyrics").
        haystack = f"{candidate} {channel}"
        for word in _PENALTY_WORDS:
            if word in haystack and word not in want_words:
                value -= 0.22

        views = entry.get("view_count")
        if isinstance(views, (int, float)) and views > 0:
            value += 0.05 * min(1.0, math.log10(float(views) + 1.0) / 9.0)
        value -= position * 0.006
        return value

    best = max(entries, key=lambda entry: score(entry, entries.index(entry)))
    video_id = str(best.get("id"))
    return f"https://www.youtube.com/watch?v={video_id}"


def _spotdl_output_template(output_dir: Path) -> str:
    return str(output_dir / f"{FILENAME_PREFIX} - {{artists}} - {{title}}.{{output-ext}}")


def _create_spotdl_downloader(output_dir: Path, fmt: str, ffmpeg_exe: str) -> Any:
    """Create an isolated spotDL downloader for a single job.

    Each job needs its own event loop and progress callback. The high-level
    ``Spotdl`` facade calls ``SpotifyClient.init`` which is a one-time global,
    so concurrent jobs use the lower-level ``Downloader`` directly; this is
    safe because our engine supplies the download URL and metadata itself.
    """

    settings: dict[str, Any] = {
        "format": fmt,
        "bitrate": "320k",
        "output": _spotdl_output_template(output_dir),
        "log_level": "ERROR",
        "simple_tui": True,
        "threads": 1,
        "overwrite": "skip",
        "lyrics_providers": [],
        "skip_album_art": True,
        "ffmpeg": ffmpeg_exe,
    }
    js_runtime = find_js_runtime()
    if js_runtime:
        settings["yt_dlp_args"] = f'--js-runtimes "quickjs:{js_runtime}"'
    try:
        from spotdl.download.downloader import Downloader  # type: ignore

        spotdl_logger = logging.getLogger("spotdl")
        if not any(isinstance(handler, logging.NullHandler) for handler in spotdl_logger.handlers):
            spotdl_logger.addHandler(logging.NullHandler())
        downloader = Downloader(settings=settings)
        # web_ui=True makes spotDL's progress callbacks report real
        # byte-based percentages instead of a flat 70%.
        downloader.progress_handler.web_ui = True
        return downloader
    except Exception as exc:
        raise AppError(
            "SPOTDL_UNAVAILABLE",
            "spotDL couldn't start",
            "BoingBoing Downloader uses spotDL to convert and tag Spotify tracks, but its downloader couldn't be initialized.",
            "Reinstall spotDL (python -m pip install --upgrade spotdl), then restart BoingBoing Downloader.",
            detail=str(exc),
            status=503,
        ) from exc


class _SpotdlState:
    def __init__(self, ctx: Any, info: dict[str, Any], total: int, fmt: str) -> None:
        self.ctx = ctx
        self.collection = total > 1 or info.get("kind") != "track"
        self.total = total
        self.fmt = fmt
        self.current = 0
        self.last_message = ""
        self.item_progress: dict[int, float] = defaultdict(float)

    def _item(self, idx: int) -> dict[str, Any]:
        getattr(self.ctx, "job", {})
        items = self.ctx.job.get("items", []) if hasattr(self.ctx, "job") else []
        return items[idx] if 0 <= idx < len(items) else {"title": "Unknown track"}

    def callback(self, tracker: Any, message: str) -> None:
        ctx = self.ctx
        if ctx.cancelled:
            raise DownloadCancelled()
        state_text = str(message or "").strip()
        if state_text == "Error":
            return

        idx = self.current
        total = self.total
        tracker_progress = _clamp(float(getattr(tracker, "progress", 0.0) or 0.0) / 100.0) * 100.0
        track_fraction = _clamp((tracker_progress - 40.0) / 60.0)
        item = self._item(idx)
        title = str(item.get("title") or "Unknown track")
        suffix = f" ({idx + 1} of {total})" if self.collection else ""
        phase = ""
        item_progress = self.item_progress.get(idx, 0.0)

        if state_text.startswith("Getting audio meta") or state_text.startswith("Downloading"):
            phase = "downloading"
            dl_fraction = _clamp((tracker_progress - 40.0) / 30.0)
            label = "Preparing audio" if state_text.startswith("Getting audio meta") else "Downloading"
            item_progress = round(dl_fraction * 50.0, 1)
            ctx.update_item(idx, status="downloading", status_label=label, progress=item_progress)

        elif state_text.startswith("Converting"):
            phase = "decoding"
            item_progress = round(50.0 + _clamp((tracker_progress - 70.0) / 25.0) * 45.0, 1)
            ctx.update_item(idx, status="decoding", status_label="Decoding & converting", progress=item_progress)
            if self.last_message != "Converting":
                ctx.log("info", f"Decoding & converting {truncate(title, 50)} to {self.fmt.upper()}{suffix}")

        elif state_text.startswith("Embedding metadata"):
            phase = "finishing"
            item_progress = 95.0
            ctx.update_item(idx, status="finishing", status_label="Tagging & embedding", progress=item_progress)

        elif state_text.startswith("Done"):
            phase = "done"
            item_progress = 100.0
            ctx.update_item(idx, status="done", status_label="Saved", progress=100.0)
            if self.last_message not in ("Done", "Skipped"):
                ctx.log("success", f"Saved {truncate(title, 52)}{suffix}")

        elif state_text.startswith("Skipped"):
            phase = "skipped"
            item_progress = 100.0
            ctx.update_item(idx, status="done", status_label="Already saved", progress=100.0)
            if self.last_message not in ("Done", "Skipped"):
                ctx.log("success", f"Already in your folder: {truncate(title, 48)}{suffix}")

        elif state_text.startswith("Searching"):
            # Should not normally happen because a download URL is supplied.
            phase = "matching"
            ctx.update_item(idx, status="matching", status_label="Finding source", progress=2.0)

        self.item_progress[idx] = item_progress
        self.last_message = state_text

        if not self.collection:
            if phase == "downloading":
                overall = 15 + _clamp((tracker_progress - 40.0) / 30.0) * 55
                ctx.set_stage("downloading", overall, "Downloading audio", f"{truncate(title, 48)}", indeterminate=False)
            elif phase == "decoding":
                overall = 70 + _clamp((tracker_progress - 70.0) / 25.0) * 22
                ctx.set_stage("decoding", overall, "Decoding & converting", f"{truncate(title, 46)} · {self.fmt.upper()}", indeterminate=True)
            elif phase == "finishing":
                ctx.set_stage("finishing", 95, "Tagging & embedding metadata", f"{truncate(title, 46)}", indeterminate=False)
            elif phase == "done":
                ctx.set_stage("finishing", 99, "Finishing up", "Almost there…", indeterminate=False)
            elif phase == "skipped":
                ctx.set_stage("finishing", 99, "Already in your folder", "Finishing up…", indeterminate=False)
            return

        if phase in ("done", "skipped"):
            # The loop moves on to the next track and sets its own message.
            overall = 15 + ((idx + 1) / total) * 79
            if idx + 1 >= total:
                ctx.set_stage("finishing", 97, "Finishing up", "All tracks are in. Wrapping up…", indeterminate=False)
            else:
                ctx.set_stage("downloading", min(94.0, overall), "Downloading audio", f"Track {idx + 1} of {total} complete", indeterminate=False)
            return

        overall = 15 + ((idx + track_fraction) / total) * 79
        if phase == "downloading":
            active_message = "Downloading audio"
        elif phase == "decoding":
            active_message = "Decoding & converting"
        elif phase == "finishing":
            active_message = "Tagging & embedding metadata"
        else:
            active_message = "Preparing track"
        ctx.set_stage(
            "downloading",
            min(94.0, overall),
            active_message,
            f"Track {idx + 1} of {total} · {truncate(title, 34)}",
            indeterminate=False,
        )


def _resolve_spotify_extras(item: dict[str, Any], info: dict[str, Any]) -> tuple[dict[str, Any], tuple[bytes, str] | None]:
    """Enrich one Spotify track with album/genre/artwork metadata.

    iTunes metadata is preferred for per-track album art (especially in
    playlists, where the Spotify embed only exposes the playlist cover). The
    Spotify embed cover is used as a fallback for single tracks and albums.
    """

    enrichment = lookup_itunes_track(item["title"], item.get("subtitle") or "") or {}
    cover: tuple[bytes, str] | None = None
    artwork_url = enrichment.get("artwork_url")
    if artwork_url:
        cover = fetch_cover(artwork_url)
    if cover is None and info.get("kind") in ("track", "album") and info.get("thumbnail_url"):
        cover = fetch_cover(info["thumbnail_url"])
    return enrichment, cover


def _match_spotify_items(
    ctx: Any,
    items: list[dict[str, Any]],
    info: dict[str, Any],
) -> tuple[dict[int, str], dict[int, dict[str, Any]]]:
    total = len(items)

    def search_one(item: dict[str, Any]) -> tuple[str | None, dict[str, Any], tuple[bytes, str] | None]:
        if ctx.cancelled:
            raise DownloadCancelled()
        url = _find_audio_match(item["title"], item.get("subtitle") or "", item.get("duration"))
        try:
            enrichment, cover = _resolve_spotify_extras(item, info)
        except Exception:
            enrichment, cover = {}, None
        return url, enrichment, cover

    matches: dict[int, str] = {}
    enrichments: dict[int, dict[str, Any]] = {}
    for item in items:
        ctx.update_item(item["index"], status="matching", status_label="Finding audio source", progress=0.0)
    ctx.set_stage("matching", 6, "Finding matches", "Choosing the best audio source" if total == 1 else f"0 of {total} tracks matched", indeterminate=True)

    executor = ThreadPoolExecutor(max_workers=min(5, max(1, total)), thread_name_prefix="cadence-match")
    futures = {executor.submit(search_one, item): item for item in items}
    try:
        completed = 0
        for future in as_completed(futures):
            item = futures[future]
            index = int(item["index"])
            if ctx.cancelled:
                raise DownloadCancelled()
            try:
                url, enrichment, cover = future.result()
            except DownloadCancelled:
                raise
            except AppError as exc:
                ctx.update_item(index, status="error", status_label="No match", progress=0.0)
                raise exc
            except Exception as exc:
                ctx.update_item(index, status="error", status_label="Search failed", progress=0.0)
                payload = classify_exception(exc, context="inspect")
                raise AppError(
                    payload["code"],
                    "Couldn't find a matching source",
                    f"Searching for {truncate(item['title'], 48)} failed.",
                    payload.get("hint") or "Check your internet connection and try again.",
                    payload.get("detail"),
                    status=502,
                ) from exc
            if not url:
                ctx.update_item(index, status="error", status_label="No match", progress=0.0)
                raise AppError(
                    "NO_MATCH",
                    "Couldn't find a matching source",
                    f"No downloadable audio was found for {truncate(item['title'], 52)}.",
                    "The track may be too rare or region-locked. Try another link, or download it directly from YouTube.",
                    detail=f"No YouTube results matched: {item.get('subtitle', '')} - {item['title']}".strip(),
                    status=422,
                )
            matches[index] = url
            enrichments[index] = {"itunes": enrichment, "cover": cover}
            completed += 1
            ctx.update_item(index, status="matched", status_label="Source found", progress=0.0)
            progress = 6 + (completed / total) * 9
            if total == 1:
                ctx.set_stage("matching", progress, "Source found", "Best audio match chosen", indeterminate=False)
            else:
                ctx.set_stage("matching", progress, "Finding matches", f"{completed} of {total} tracks matched", indeterminate=False)
        return matches, enrichments
    except BaseException:
        for future in futures:
            future.cancel()
        raise
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def _run_spotify_job(ctx: Any, opts: dict[str, Any]) -> dict[str, Any] | None:
    ffmpeg_exe = _require_ffmpeg()
    out_dir = Path(opts["output_dir"])
    fmt = opts["format"]

    ctx.set_stage("fetching", 2, "Fetching details", "Reading tracks from Spotify", indeterminate=True)
    ctx.log("info", "Reading Spotify link details")
    ctx.check_cancelled()
    info = resolve_spotify(opts["url"])
    items = info["items"]
    total = len(items)
    collection = total > 1 or info.get("kind") != "track"
    ctx.configure_stages(stages_for("spotify", collection))
    ctx.set_fields(
        title=info["title"],
        creator=info["creator"],
        thumbnail_url=info.get("thumbnail_url"),
        kind=info.get("kind"),
        source="spotify",
        source_label="Spotify",
    )
    initial_items = [
        {
            "index": index,
            "title": item["title"],
            "subtitle": item.get("subtitle") or "",
            "duration": item.get("duration"),
            "status": "pending",
            "status_label": "Waiting",
            "progress": 0.0,
        }
        for index, item in enumerate(items)
    ]
    collection_word = "tracks" if total != 1 else "track"
    ctx.set_items(initial_items, total_items=total, current_item=0)
    ctx.log("info", f"Found {total} {collection_word} in {truncate(info['title'], 56)}: {info.get('kind_label', 'Spotify')}")
    ctx.check_cancelled()

    # Match each track to an audio source and collect its album/art metadata.
    matches, enrichments = _match_spotify_items(ctx, initial_items, info)
    ctx.check_cancelled()
    ctx.set_stage(
        "matching",
        15,
        "Matches ready" if collection else "Source found",
        f"{total} of {total} {collection_word} matched",
        indeterminate=False,
    )

    # Prepare an isolated spotDL downloader and state for the conversion phase.
    state = _SpotdlState(ctx, info, total, fmt)
    downloader = _create_spotdl_downloader(out_dir, fmt, ffmpeg_exe)
    # Each downloader owns its own asyncio loop. Make that loop current on
    # this worker thread so asyncio.get_event_loop() calls inside spotDL work.
    try:
        asyncio.set_event_loop(downloader.loop)
    except Exception:
        pass
    progress_handler = downloader.progress_handler
    progress_handler.update_callback = state.callback

    ctx.set_stage(
        "downloading",
        15,
        "Downloading audio",
        f"Starting {truncate(items[0]['title'], 40)}" if not collection else f"Track 1 of {total} · {truncate(items[0]['title'], 34)}",
        indeterminate=False,
    )
    try:
        for index, item in enumerate(items):
            ctx.check_cancelled()
            state.current = index
            state.last_message = ""
            state.item_progress[index] = 0.0
            ctx.set_context(current_item=index, total_items=total)
            title = item["title"]
            suffix = f" ({index + 1} of {total})" if collection else ""
            ctx.log("info", f"Downloading {truncate(title, 56)}{suffix}")
            if collection:
                ctx.update_item(index, status="downloading", status_label="Preparing audio", progress=1.0)
            extra = enrichments.get(index) or {}
            enrichment = extra.get("itunes") or {}
            song = build_spotdl_song(item, info, index, enrichment=enrichment)
            song.download_url = matches[index]
            try:
                _result, path = downloader.download_song(song)
            except DownloadCancelled:
                raise
            except Exception as exc:
                if ctx.cancelled:
                    raise DownloadCancelled() from exc
                ctx.update_item(index, status="error", status_label="Failed", progress=state.item_progress.get(index, 0.0))
                payload = classify_exception(exc, context="download", item_name=title)
                raise AppError(payload["code"], payload["title"], payload["message"], payload.get("hint"), payload.get("detail"), status=502) from exc

            if ctx.cancelled:
                raise DownloadCancelled()
            if path is None:
                ctx.update_item(index, status="error", status_label="Failed", progress=state.item_progress.get(index, 0.0))
                errors = getattr(downloader, "errors", None) or []
                raw_detail = str(errors[-1]) if errors else "spotDL returned no output file."
                payload = classify_exception(raw_detail, context="download", item_name=title)
                if payload["code"] in ("DOWNLOAD_FAILED", "SPOTIFY_FAILED"):
                    payload = {
                        "code": "SPOTIFY_TRACK_FAILED",
                        "title": "Couldn't save this track",
                        "message": f"{truncate(title, 52)} couldn't be downloaded from its matched source.",
                        "hint": "Try again, or download this track directly from YouTube.",
                        "detail": raw_detail,
                    }
                raise AppError(payload["code"], payload["title"], payload["message"], payload.get("hint"), payload.get("detail"), status=502)

            cover = extra.get("cover")
            if cover and not embed_cover_art(str(path), cover[0], cover[1]):
                ctx.log("warn", f"Could not embed cover art for {truncate(title, 54)}{suffix}")

            path_text = str(path)
            ctx.add_file(path_text)
            ctx.update_item(index, status="done", status_label="Saved", progress=100.0)
            if state.last_message not in ("Done", "Skipped"):
                # Callbacks usually already logged this; this is a fallback.
                ctx.log("success", f"Saved {truncate(title, 54)}{suffix}")
    finally:
        progress_handler.update_callback = None

    ctx.check_cancelled()
    ctx.set_stage("finishing", 97, "Finishing up", "All tracks are in. Wrapping up…" if collection else "Tidying tags and saving…", indeterminate=False)
    ctx.set_transfer(None, None, None, None)
    return None


# ── Public engine entry point ────────────────────────────────────────────────


def run_job(ctx: Any, opts: dict[str, Any]) -> dict[str, Any] | None:
    source = opts.get("source") or ("spotify" if is_spotify_url(opts["url"]) else "web")
    if source == "spotify":
        return _run_spotify_job(ctx, opts)
    return _run_ytdlp_job(ctx, opts)


def seed_from_inspect(info: dict[str, Any] | None, url: str, mode: str, fmt: str, quality: str, output_dir: str) -> dict[str, Any]:
    """Build the initial job fields from an inspection result, if available."""

    if info:
        source = info.get("source") or ("spotify" if is_spotify_url(url) else "web")
        kind = info.get("kind") or "video"
        item_count = int(info.get("item_count") or 1)
        collection = item_count > 1 or kind == "playlist" or (source == "spotify" and kind != "track")
        items = [
            {
                "index": index,
                "title": item.get("title") or f"Track {index + 1}",
                "subtitle": item.get("subtitle") or "",
                "duration": item.get("duration"),
                "status": "pending",
                "status_label": "Waiting",
                "progress": 0.0,
            }
            for index, item in enumerate(info.get("items") or [])
        ]
        return {
            "source": source,
            "source_label": info.get("source_label") or source_label(url),
            "kind": kind,
            "title": info.get("title") or "Preparing download",
            "creator": info.get("creator") or "",
            "thumbnail_url": info.get("thumbnail_url"),
            "item_count": item_count,
            "items": items,
            "total_items": item_count,
            "stages": stages_for(source, collection),
        }

    source = "spotify" if is_spotify_url(url) else (source_key(url) or "web")
    total_items = 1
    return {
        "source": source,
        "source_label": source_label(url),
        "kind": "video",
        "title": "Preparing download",
        "creator": "",
        "thumbnail_url": None,
        "item_count": total_items,
        "items": [],
        "total_items": total_items,
        "stages": stages_for(source, False),
    }


# Keep help text for size formatting available to other modules/tests.
__all__ = [
    "FILENAME_PREFIX",
    "find_ffmpeg",
    "find_ffprobe",
    "get_health",
    "inspect_link",
    "peek_inspect_cache",
    "clear_inspect_cache",
    "fetch_image",
    "run_job",
    "seed_from_inspect",
    "stages_for",
    "truncate",
    "_human_bytes",
    "_human_eta",
]
