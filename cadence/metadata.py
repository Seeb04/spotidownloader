"""Metadata enrichment and cover-art embedding for downloaded media.

Spotify's embed pages give us titles, artists and durations, but for playlists
they do not include each track's album name or album art. We look those up in
the public iTunes Search API (which also gives us the artwork image) and embed
the artwork ourselves with mutagen, because Spotify's image CDN is not
reachable from every network.
"""

from __future__ import annotations

import base64
import difflib
import json
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

_ITUNES_TTL = 3600.0
_COVER_TTL = 3600.0
_FAILED_TTL = 600.0
_MAX_IMAGE_BYTES = 6_000_000
_itunes_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
_cover_cache: dict[str, tuple[float, tuple[bytes, str] | None]] = {}
_cache_lock = threading.RLock()


def _norm_words(text: Any) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def _http_get(url: str, timeout: float) -> tuple[bytes, str]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        data = response.read(_MAX_IMAGE_BYTES + 1)
    if len(data) > _MAX_IMAGE_BYTES:
        raise ValueError("response too large")
    return data, content_type


def _image_mime(data: bytes, declared: str) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if declared in ("image/jpeg", "image/jpg"):
        return "image/jpeg"
    if declared == "image/png":
        return "image/png"
    return None


def _score_itunes_result(title: str, artist: str, result: dict[str, Any]) -> tuple[float, float, float]:
    want_title = _norm_words(title)
    got_title = _norm_words(result.get("trackName"))
    if not want_title or not got_title:
        return 0.0
    title_score = difflib.SequenceMatcher(None, want_title, got_title).ratio()

    want_artist = _norm_words(artist).split(",")[0].strip() if artist else ""
    got_artist = _norm_words(result.get("artistName"))
    if want_artist and got_artist:
        if want_artist in got_artist or got_artist in want_artist:
            artist_score = 1.0
        else:
            artist_score = difflib.SequenceMatcher(None, want_artist, got_artist).ratio()
    else:
        artist_score = 0.5
    return 0.7 * title_score + 0.3 * artist_score, title_score, artist_score


def lookup_itunes_track(title: str, artist: str = "") -> dict[str, Any] | None:
    """Find album, year, genre, numbering and artwork for a track.

    Returns ``None`` when no confident match is found or the service is
    unreachable. Results (including misses) are cached per track.
    """

    key = f"{_norm_words(title)}|{_norm_words(artist)}"
    now = time.time()
    with _cache_lock:
        cached = _itunes_cache.get(key)
        if cached and now - cached[0] < (_ITUNES_TTL if cached[1] is not None else _FAILED_TTL):
            return dict(cached[1]) if cached[1] else None

    query = f"{artist} {title}".strip()
    url = "https://itunes.apple.com/search?" + urllib.parse.urlencode({"term": query, "entity": "song", "limit": 5})
    found: dict[str, Any] | None = None
    try:
        raw, _ = _http_get(url, timeout=6.0)
        payload = json.loads(raw.decode("utf-8", errors="replace"))
        best: tuple[float, dict[str, Any]] | None = None
        for result in payload.get("results") or []:
            if not isinstance(result, dict):
                continue
            score, title_score, artist_score = _score_itunes_result(title, artist, result)
            if title_score < 0.55 or (artist and artist_score < 0.35):
                continue
            if best is None or score > best[0]:
                best = (score, result)
        if best is not None:
            chosen = best[1]
            artwork = str(chosen.get("artworkUrl100") or "")
            if artwork:
                artwork = artwork.replace("100x100bb", "600x600bb")
            release = str(chosen.get("releaseDate") or "")
            date = release.split("T", 1)[0] if "T" in release else release
            year = int(date[:4]) if len(date) >= 4 and date[:4].isdigit() else None
            found = {
                "album": str(chosen.get("collectionName") or "").strip(),
                "date": date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) else (f"{year}-01-01" if year else ""),
                "year": year,
                "track_number": chosen.get("trackNumber") if isinstance(chosen.get("trackNumber"), int) else None,
                "track_count": chosen.get("trackCount") if isinstance(chosen.get("trackCount"), int) else None,
                "disc_number": chosen.get("discNumber") if isinstance(chosen.get("discNumber"), int) else None,
                "disc_count": chosen.get("discCount") if isinstance(chosen.get("discCount"), int) else None,
                "genre": str(chosen.get("primaryGenreName") or "").strip(),
                "artwork_url": artwork or None,
            }
    except Exception:
        found = None

    with _cache_lock:
        _itunes_cache[key] = (time.time(), dict(found) if found else None)
    return dict(found) if found else None


def fetch_cover(url: str | None) -> tuple[bytes, str] | None:
    """Download cover-art bytes, returning ``(data, mime)`` or ``None``."""

    if not url or not str(url).startswith(("http://", "https://")):
        return None
    now = time.time()
    with _cache_lock:
        cached = _cover_cache.get(url)
        if cached and now - cached[0] < (_COVER_TTL if cached[1] is not None else _FAILED_TTL):
            return cached[1]
    result: tuple[bytes, str] | None = None
    try:
        data, content_type = _http_get(url, timeout=6.0)
        mime = _image_mime(data, content_type)
        if mime:
            result = (data, mime)
    except Exception:
        result = None
    with _cache_lock:
        _cover_cache[url] = (time.time(), result)
    return result


def embed_cover_art(file_path: str, data: bytes, mime: str) -> bool:
    """Attach cover art to an audio file using mutagen.

    Supports MP3, M4A/MP4, FLAC, OGG, Opus and WAV. Returns ``False`` when the
    container is unsupported or the file cannot be updated.
    """

    if not data:
        return False
    mime = mime if mime in ("image/jpeg", "image/png") else "image/jpeg"
    path = Path(file_path)
    if not path.is_file():
        return False
    suffix = path.suffix.lower()
    try:
        if suffix == ".mp3":
            from mutagen.id3 import APIC, ID3, ID3NoHeaderError

            try:
                tags = ID3(str(path))
            except ID3NoHeaderError:
                tags = ID3()
            tags.delall("APIC")
            tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))
            tags.save(str(path), v2_version=3)
            return True

        if suffix in (".m4a", ".mp4", ".m4b"):
            from mutagen.mp4 import MP4, MP4Cover

            audio = MP4(str(path))
            image_format = MP4Cover.FORMAT_JPEG if mime == "image/jpeg" else MP4Cover.FORMAT_PNG
            audio["covr"] = [MP4Cover(data, imageformat=image_format)]
            audio.save()
            return True

        if suffix == ".flac":
            from mutagen.flac import FLAC, Picture

            audio = FLAC(str(path))
            picture = Picture()
            picture.type = 3
            picture.mime = mime
            picture.desc = "Cover"
            picture.data = data
            audio.clear_pictures()
            audio.add_picture(picture)
            audio.save()
            return True

        if suffix == ".ogg":
            from mutagen.flac import Picture
            from mutagen.oggvorbis import OggVorbis

            picture = Picture()
            picture.type = 3
            picture.mime = mime
            picture.desc = "Cover"
            picture.data = data
            encoded = base64.b64encode(picture.write()).decode("ascii")
            audio = OggVorbis(str(path))
            if audio.tags is None:
                audio.add_tags()
            audio["metadata_block_picture"] = [encoded]
            audio.save()
            return True

        if suffix == ".opus":
            from mutagen.flac import Picture
            from mutagen.oggopus import OggOpus

            picture = Picture()
            picture.type = 3
            picture.mime = mime
            picture.desc = "Cover"
            picture.data = data
            encoded = base64.b64encode(picture.write()).decode("ascii")
            audio = OggOpus(str(path))
            if audio.tags is None:
                audio.add_tags()
            audio["metadata_block_picture"] = [encoded]
            audio.save()
            return True

        if suffix == ".wav":
            from mutagen.id3 import APIC
            from mutagen.wave import WAVE

            audio = WAVE(str(path))
            if audio.tags is None:
                audio.add_tags()
            audio.tags.delall("APIC")
            audio.tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))
            audio.save()
            return True
    except Exception:
        return False
    return False


def embed_wav_metadata(
    file_path: str,
    *,
    title: str = "",
    artist: str = "",
    album: str = "",
    date: str = "",
    genre: str = "",
    track_number: int | None = None,
    comment: str = "",
) -> bool:
    """Write text tags into a WAV file's ID3 chunk (FFmpeg doesn't tag WAV)."""

    path = Path(file_path)
    if not path.is_file() or not any((title, artist, album, date, genre, track_number, comment)):
        return False
    try:
        from mutagen.id3 import COMM, TALB, TCON, TDRC, TIT2, TPE1, TRCK
        from mutagen.wave import WAVE

        audio = WAVE(str(path))
        if audio.tags is None:
            audio.add_tags()
        tags = audio.tags

        def put(frame_id: str, frame: Any) -> None:
            tags.delall(frame_id)
            tags.add(frame)

        if title:
            put("TIT2", TIT2(encoding=3, text=[title]))
        if artist:
            put("TPE1", TPE1(encoding=3, text=[artist]))
        if album:
            put("TALB", TALB(encoding=3, text=[album]))
        if date:
            put("TDRC", TDRC(encoding=3, text=[date]))
        if genre:
            put("TCON", TCON(encoding=3, text=[genre]))
        if track_number:
            put("TRCK", TRCK(encoding=3, text=[str(track_number)]))
        if comment:
            put("COMM::XXX", COMM(encoding=3, lang="XXX", desc="", text=[comment]))
        audio.save()
        return True
    except Exception:
        return False


def clear_metadata_cache() -> None:
    with _cache_lock:
        _itunes_cache.clear()
        _cover_cache.clear()
