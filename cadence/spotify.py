"""Read Spotify track, album, playlist and artist pages without an API key.

Spotify's public embed pages carry the metadata BoingBoing Downloader needs (titles, artists,
durations and the track list) inside their server-rendered state. Reading that
page takes a fraction of a second, unlike booting spotDL's Spotify client,
which retries a blocked anonymous-token endpoint and can stall for a minute.

The cover-art URLs are normalised to the classic ``i.scdn.co`` host. If that
host is unreachable, the interface falls back to its own generated artwork and
spotDL is told to skip album-art embedding so the download still completes.
"""

from __future__ import annotations

import copy
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .errors import AppError, classify_exception
from .utils import spotify_link_info, truncate

_EMBED_TEMPLATE = "https://open.spotify.com/embed/{kind}/{item_id}"
_NEXT_DATA_RE = re.compile(
    r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>',
    flags=re.DOTALL,
)
_CACHE_TTL = 300.0
_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_cache_lock = threading.Lock()

_KIND_NAMES = {
    "track": "Track",
    "album": "Album",
    "playlist": "Playlist",
    "artist": "Artist top tracks",
}


def _request_headers() -> dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }


def _cover_url(entity: dict[str, Any]) -> str | None:
    images = ((entity.get("visualIdentity") or {}).get("image")) or []
    best: tuple[int, str] | None = None
    for image in images:
        url = image.get("url") if isinstance(image, dict) else None
        if not isinstance(url, str) or not url.startswith("http"):
            continue
        width = int(image.get("maxWidth") or image.get("maxHeight") or 0)
        if best is None or width >= best[0]:
            best = (width, url)
    if not best:
        return None
    url = best[1]
    # The newer image-cdn-ak host is not reachable everywhere. The classic
    # i.scdn.co host serves the same image IDs and is far more reliable.
    if "spotifycdn.com/image/" in url:
        url = "https://i.scdn.co/image/" + url.rsplit("/image/", 1)[-1]
    return url


def _clean_artist_text(text: str | None) -> str:
    if not text:
        return ""
    return " ".join(text.replace("\xa0", " ").split())


def _release_year(entity: dict[str, Any], entries: list[dict[str, Any]] | None = None) -> int | None:
    candidates: list[Any] = [entity.get("releaseDate")]
    for entry in entries or []:
        if entry.get("releaseDate"):
            candidates.append(entry.get("releaseDate"))
            break
    for value in candidates:
        if isinstance(value, dict):
            iso = value.get("isoString") or ""
            if len(iso) >= 4 and iso[:4].isdigit():
                return int(iso[:4])
        elif isinstance(value, str) and len(value) >= 4 and value[:4].isdigit():
            return int(value[:4])
    return None


def _entry_track_id(entry: dict[str, Any]) -> str:
    uri = str(entry.get("uri") or "")
    if uri.startswith("spotify:track:"):
        return uri.rsplit(":", 1)[-1]
    match = re.search(r"/track/([A-Za-z0-9]+)", str(entry.get("url") or ""))
    if match:
        return match.group(1)
    # A single-track entity carries its ID in ``id`` rather than ``uri``.
    if entry.get("type") == "track" or (not uri and entry.get("id") and entry.get("artists") is not None):
        return str(entry.get("id") or "")
    return ""


def _track_item(entry: dict[str, Any], *, index: int) -> dict[str, Any]:
    title = entry.get("title") or entry.get("name") or "Unknown track"
    subtitle = _clean_artist_text(entry.get("subtitle"))
    if not subtitle and isinstance(entry.get("artists"), list):
        subtitle = ", ".join(
            _clean_artist_text(a.get("name") if isinstance(a, dict) else str(a))
            for a in entry["artists"]
            if a
        )
    duration_ms = entry.get("duration") or 0
    track_id = _entry_track_id(entry)
    return {
        "index": index,
        "title": title,
        "subtitle": subtitle,
        "duration": round(duration_ms / 1000) if duration_ms else None,
        "track_id": track_id,
        "url": f"https://open.spotify.com/track/{track_id}" if track_id else "",
        "explicit": bool(entry.get("isExplicit")),
        "is_playable": entry.get("isPlayable", True) is not False,
    }


def resolve_spotify(url: str, *, timeout: float = 12.0) -> dict[str, Any]:
    """Return a normalised description of a Spotify link.

    Raises AppError for invalid, private, empty or unreachable links.
    """

    kind, item_id, canonical = spotify_link_info(url)

    with _cache_lock:
        cached = _cache.get(canonical)
        if cached and time.time() - cached[0] < _CACHE_TTL:
            return copy.deepcopy(cached[1])

    embed_url = _EMBED_TEMPLATE.format(kind=kind, item_id=item_id)
    request = urllib.request.Request(embed_url, headers=_request_headers())
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            html = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = f"Spotify embed returned HTTP {exc.code}"
        if exc.code in (400, 404, 410):
            raise AppError(
                "UNAVAILABLE",
                "That Spotify link isn't available",
                "Spotify couldn't find this item. It may be private, region-locked or removed.",
                "Open the link in Spotify to check it still works, then copy the share link again.",
                detail=detail,
                status=404,
            ) from exc
        if exc.code == 429:
            raise AppError(
                "RATE_LIMITED",
                "Spotify asked us to slow down",
                "Too many requests were sent in a short time.",
                "Wait a minute or two, then try again.",
                detail=detail,
                status=429,
            ) from exc
        if exc.code in (401, 403):
            raise AppError(
                "PRIVATE_CONTENT",
                "That Spotify item is private",
                "Spotify won't share this item with a signed-out app.",
                "Only public tracks, albums and playlists can be downloaded.",
                detail=detail,
                status=403,
            ) from exc
        info = classify_exception(exc, context="inspect")
        raise AppError(info["code"], info["title"], info["message"], info.get("hint"), info.get("detail"), status=502) from exc
    except Exception as exc:  # network, timeout, TLS
        info = classify_exception(exc, context="inspect")
        raise AppError(
            info["code"],
            info["title"],
            "Spotify didn't respond, so the link couldn't be read.",
            info.get("hint") or "Check your internet connection and try again.",
            info.get("detail"),
            status=502,
        ) from exc

    match = _NEXT_DATA_RE.search(html)
    entity: dict[str, Any] | None = None
    if match:
        try:
            data = json.loads(match.group(1))
            entity = data["props"]["pageProps"]["state"]["data"]["entity"]
        except (ValueError, KeyError, TypeError):
            entity = None
    if not isinstance(entity, dict):
        raise AppError(
            "SPOTIFY_UNREADABLE",
            "Spotify's page couldn't be read",
            "The link opened, but Spotify didn't include the track details BoingBoing Downloader needs.",
            "Copy a fresh share link from Spotify and try again.",
            status=502,
        )

    entity_type = str(entity.get("type") or kind).lower()
    if entity_type not in _KIND_NAMES:
        entity_type = kind
    raw_entries = entity.get("trackList")
    entries = [e for e in raw_entries if isinstance(e, dict)] if isinstance(raw_entries, list) else []

    if entity_type == "track":
        entries = [entity]
    if not entries:
        raise AppError(
            "EMPTY_COLLECTION",
            "There are no tracks to download",
            "Spotify returned an empty playlist, album or artist page.",
            "Open it in Spotify and check that it has at least one playable track.",
            status=422,
        )

    items = [_track_item(entry, index=i) for i, entry in enumerate(entries)]
    title = str(entity.get("name") or entity.get("title") or "").strip()
    if not title:
        title = "Spotify " + entity_type

    if entity_type == "track":
        creator = ", ".join(
            _clean_artist_text(a.get("name") if isinstance(a, dict) else str(a))
            for a in (entity.get("artists") or [])
            if a
        )
        item_count = 1
        total_duration = items[0]["duration"] or None
    else:
        subtitle = _clean_artist_text(entity.get("subtitle"))
        if entity_type == "artist":
            creator = "Top tracks"
        elif entity_type == "album":
            creator = subtitle or "Album"
        else:
            creator = subtitle or "Spotify playlist"
        item_count = len(items)
        known = [item["duration"] for item in items if item["duration"]]
        total_duration = sum(known) if known and len(known) == len(items) else None

    explicit = any(item.get("explicit") for item in items)
    result: dict[str, Any] = {
        "url": canonical,
        "requested_url": url,
        "source": "spotify",
        "source_label": "Spotify",
        "kind": entity_type,
        "kind_label": _KIND_NAMES[entity_type],
        "title": title,
        "creator": creator,
        "thumbnail_url": _cover_url(entity),
        "duration": total_duration,
        "item_count": item_count,
        "items": items,
        "release_year": _release_year(entity, entries if entity_type != "track" else None),
        "collection_id": entity.get("id") or item_id,
        "explicit": explicit,
    }
    with _cache_lock:
        _cache[canonical] = (time.time(), copy.deepcopy(result))
    return result


def build_spotdl_song(
    item: dict[str, Any],
    collection: dict[str, Any],
    index: int,
    enrichment: dict[str, Any] | None = None,
) -> Any:
    """Create a spotDL Song from embed plus enriched metadata.

    ``enrichment`` is optional metadata from :mod:`cadence.metadata` (album,
    release date, track/disc numbers, genre). Values already known from the
    Spotify page take precedence where they are authoritative.
    """

    from spotdl.types.song import Song

    extra = enrichment or {}
    title = str(item.get("title") or "Unknown track").strip()
    artists_text = _clean_artist_text(item.get("subtitle")) or str(collection.get("creator") or "Unknown artist")
    artists = [part.strip() for part in artists_text.split(",") if part.strip()] or ["Unknown artist"]
    artist = artists[0]
    track_id = item.get("track_id") or f"local{index}"
    duration = int(item.get("duration") or 0)
    kind = collection.get("kind")
    album_name = str(collection.get("title") or "") if kind == "album" else str(extra.get("album") or "")
    collection_year = int(collection.get("release_year") or 0)
    year = collection_year or int(extra.get("year") or 0)
    extra_date = str(extra.get("date") or "")
    if extra_date and (not collection_year or extra_date[:4] == str(collection_year)):
        date = extra_date
    else:
        date = f"{year}-01-01" if year else ""
    total = max(1, int(collection.get("item_count") or 1))
    track_number = extra.get("track_number") if isinstance(extra.get("track_number"), int) else index + 1
    tracks_count = extra.get("track_count") if isinstance(extra.get("track_count"), int) else total
    disc_number = extra.get("disc_number") if isinstance(extra.get("disc_number"), int) else 1
    disc_count = extra.get("disc_count") if isinstance(extra.get("disc_count"), int) else 1
    genres = [str(extra.get("genre"))] if extra.get("genre") else []

    return Song(
        name=truncate(title, 200),
        artists=artists,
        artist=artist,
        genres=genres,
        disc_number=max(1, disc_number),
        disc_count=max(1, disc_count),
        album_name=truncate(album_name, 200),
        album_artist=artist,
        duration=duration,
        year=year,
        date=date,
        track_number=max(1, track_number),
        tracks_count=max(1, tracks_count),
        song_id=track_id,
        explicit=bool(item.get("explicit")),
        publisher="",
        url=item.get("url") or f"https://open.spotify.com/track/{track_id}",
        # An empty string avoids spotDL's mutagen ISRC setter choking on None.
        isrc="",
        cover_url=None,
        copyright_text=None,
        album_id=collection.get("collection_id"),
        album_type="album" if kind == "album" else None,
        list_name=str(collection.get("title") or "") if kind in ("playlist", "artist") else None,
        list_url=collection.get("url") if kind in ("playlist", "artist") else None,
        list_position=index + 1 if kind in ("playlist", "artist") else None,
        list_length=total if kind in ("playlist", "artist") else None,
    )
