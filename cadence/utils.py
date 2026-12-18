"""Small shared helpers: links, formatting and time."""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from .errors import AppError

SPOTIFY_KINDS = {"track", "album", "playlist", "artist"}
AUDIO_FORMATS = ("mp3", "m4a", "flac", "wav", "opus", "ogg")
VIDEO_QUALITIES = ("Best", "2160p", "1440p", "1080p", "720p", "480p", "360p")

_SOURCE_LABELS = {
    "spotify.com": "Spotify",
    "youtube.com": "YouTube",
    "youtu.be": "YouTube",
    "soundcloud.com": "SoundCloud",
    "vimeo.com": "Vimeo",
    "bandcamp.com": "Bandcamp",
    "dailymotion.com": "Dailymotion",
    "twitch.tv": "Twitch",
    "twitter.com": "X",
    "x.com": "X",
    "instagram.com": "Instagram",
    "tiktok.com": "TikTok",
    "facebook.com": "Facebook",
    "fb.watch": "Facebook",
    "reddit.com": "Reddit",
    "redd.it": "Reddit",
    "pinterest.com": "Pinterest",
    "linkedin.com": "LinkedIn",
    "snapchat.com": "Snapchat",
    "music.apple.com": "Apple Music",
    "bilibili.com": "Bilibili",
    "nicovideo.jp": "Niconico",
    "mixcloud.com": "Mixcloud",
    "audiomack.com": "Audiomack",
    "archive.org": "Internet Archive",
    "ted.com": "TED",
    "streamable.com": "Streamable",
    "rumble.com": "Rumble",
    "kick.com": "Kick",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _spotify_parts_from_text(text: str) -> tuple[str, str] | None:
    match = re.search(
        r"(?:spotify:(track|album|playlist|artist):([A-Za-z0-9]+))|(?:/(?:intl-[a-z]{2}(?:-[a-z]{2})?/)?(?:embed/)?(track|album|playlist|artist)/([A-Za-z0-9]+))",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    if match.group(1):
        return match.group(1).lower(), match.group(2)
    return match.group(3).lower(), match.group(4)


def normalize_url(raw: str) -> str:
    """Validate a pasted link and return a clean http(s) URL.

    Links without a scheme get ``https://`` added. Spotify URIs are converted
    to their web form. Raises AppError with a friendly message on bad input.
    """

    if not isinstance(raw, str):
        raise AppError(
            "INVALID_URL",
            "Paste a link first",
            "There's no link to read yet.",
            "Copy a Spotify, YouTube or other media link and paste it here.",
        )
    text = raw.strip().strip("\"'<>")
    if not text:
        raise AppError(
            "INVALID_URL",
            "Paste a link first",
            "There's no link to read yet.",
            "Copy a Spotify, YouTube or other media link and paste it here.",
        )

    if text.lower().startswith("spotify:"):
        parts = _spotify_parts_from_text(text)
        if parts:
            return f"https://open.spotify.com/{parts[0]}/{parts[1]}"
        raise AppError(
            "INVALID_URL",
            "That Spotify link isn't complete",
            "The link is missing a track, album, playlist or artist ID.",
            "Open the item in Spotify, choose Share → Copy link, and paste it here.",
        )

    if "://" not in text:
        text = "https://" + text
    if any(ch.isspace() for ch in text):
        raise AppError(
            "INVALID_URL",
            "That doesn't look like a link",
            "A web address can't contain spaces.",
            "Paste the full address from your browser, or use Share → Copy link in the app.",
        )

    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower()
    except ValueError as exc:
        raise AppError(
            "INVALID_URL",
            "That doesn't look like a link",
            "The address couldn't be read.",
            "Paste the full address from your browser, or use Share → Copy link in the app.",
            detail=str(exc),
        ) from exc

    if parts.scheme.lower() not in ("http", "https") or not host or "." not in host or host.startswith(".") or host.endswith("."):
        raise AppError(
            "INVALID_URL",
            "That doesn't look like a link",
            "BoingBoing Downloader only understands full web links, like https://open.spotify.com/track/…",
            "Copy the address from your browser, or use Share → Copy link in the app.",
        )

    if any(ord(ch) < 32 for ch in host):
        raise AppError(
            "INVALID_URL",
            "That doesn't look like a link",
            "The address contains characters a web link can't use.",
            "Paste the full address from your browser.",
        )

    # Drop fragments; they never change which media is being downloaded.
    cleaned = urlunsplit((parts.scheme.lower(), parts.netloc, parts.path or "/", parts.query, ""))
    return cleaned


def _host_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def source_key(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    if _host_matches(host, "spotify.com"):
        return "spotify"
    if _host_matches(host, "youtube.com") or host == "youtu.be":
        return "youtube"
    return host


def source_label(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    for domain, label in _SOURCE_LABELS.items():
        if _host_matches(host, domain):
            return label
    cleaned = host[4:] if host.startswith("www.") else host
    return cleaned.split(".")[0].replace("-", " ").title() if cleaned else "Web"


def is_spotify_url(url: str) -> bool:
    try:
        return source_key(url) == "spotify"
    except ValueError:
        return False


def spotify_link_info(url: str) -> tuple[str, str, str]:
    """Return ``(kind, id, canonical_url)`` for a Spotify link.

    Accepts open.spotify.com / play.spotify.com / embed URLs as well as
    ``spotify:kind:id`` URIs.
    """

    parts = _spotify_parts_from_text(url)
    if not parts:
        raise AppError(
            "UNSUPPORTED_SPOTIFY_URL",
            "That Spotify link isn't supported",
            "BoingBoing Downloader can save Spotify tracks, albums, playlists and an artist's top tracks.",
            "Open the track, album or playlist in Spotify, choose Share → Copy link, and paste it here.",
        )
    kind, item_id = parts
    if kind not in SPOTIFY_KINDS or not re.fullmatch(r"[A-Za-z0-9]{8,}", item_id):
        raise AppError(
            "UNSUPPORTED_SPOTIFY_URL",
            "That Spotify link isn't complete",
            "The link is missing a valid track, album, playlist or artist ID.",
            "Open the item in Spotify, choose Share → Copy link, and paste it here.",
        )
    return kind, item_id, f"https://open.spotify.com/{kind}/{item_id}"


def format_duration(seconds: float | int | None) -> str:
    if seconds is None:
        return ""
    try:
        total = int(round(float(seconds)))
    except (TypeError, ValueError):
        return ""
    if total <= 0:
        return ""
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_count(n: int) -> str:
    return f"{n:,}"


def truncate(text: str, limit: int = 80) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def safe_filename(name: str, fallback: str = "cadence-download") -> str:
    cleaned = re.sub(r'[<>:"/\\|*\x00-\x1f]', "_", name).strip(" .")
    return cleaned[:80] or fallback


def relative_time(iso_value: str | None, *, now: float | None = None) -> str:
    """Human-friendly age for history items (used by the UI and JSON)."""

    if not iso_value:
        return ""
    try:
        then = datetime.fromisoformat(iso_value).timestamp()
    except (ValueError, TypeError):
        return ""
    current = time.time() if now is None else now
    delta = max(0, int(current - then))
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{delta // 60}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    if delta < 7 * 86400:
        return f"{delta // 86400}d ago"
    return datetime.fromtimestamp(then).strftime("%b %d")
