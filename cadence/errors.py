"""User-facing errors and exception classification.

Every failure that reaches the interface should explain what happened and,
where possible, what the person can do about it. Raw library errors still
travel in ``detail`` (and in the activity log), but they are never the only
thing shown.
"""

from __future__ import annotations

import errno
import re
import socket
from typing import Any


class AppError(Exception):
    """An error that is safe and useful to show directly in the interface."""

    def __init__(
        self,
        code: str,
        title: str,
        message: str,
        hint: str | None = None,
        detail: str | None = None,
        status: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.title = title
        self.message = message
        self.hint = hint
        self.detail = detail
        self.status = status

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "code": self.code,
            "title": self.title,
            "message": self.message,
        }
        if self.hint:
            data["hint"] = self.hint
        if self.detail:
            data["detail"] = self.detail
        return data


class DownloadCancelled(Exception):
    """Raised inside download callbacks when the person cancels a job."""


def _error(code: str, title: str, message: str, hint: str | None = None, detail: str | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {"code": code, "title": title, "message": message}
    if hint:
        data["hint"] = hint
    if detail:
        data["detail"] = detail
    return data


def _clean_detail(exc: BaseException | str | None) -> str:
    if exc is None:
        return ""
    text = str(exc) if not isinstance(exc, str) else exc
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    text = text.replace("ERROR: ", "").strip()
    if len(text) > 700:
        text = text[:697].rstrip() + "…"
    return text


def classify_exception(
    exc: BaseException | str | None,
    *,
    context: str = "download",
    item_name: str | None = None,
) -> dict[str, Any]:
    """Turn an exception (or raw tool error string) into a friendly payload."""

    raw = _clean_detail(exc)
    lowered = raw.lower()
    prefix = f"Couldn't save {item_name}. " if item_name and context == "download" else ""

    # Our own errors pass straight through.
    if isinstance(exc, AppError):
        return exc.to_dict()

    # Cancellation is handled by the job manager, but guard here too.
    if isinstance(exc, DownloadCancelled):
        return _error("CANCELLED", "Download canceled", "The download was stopped.")

    # Disk and filesystem problems.
    if isinstance(exc, OSError) and getattr(exc, "errno", None) == errno.ENOSPC or any(
        token in lowered for token in ("no space left on device", "not enough space", "disk full")
    ):
        return _error(
            "DISK_FULL",
            "The drive is out of space",
            prefix + "There isn't enough free space to finish saving this file.",
            "Free up some space or choose another destination folder, then try again.",
            raw,
        )

    if any(token in lowered for token in ("permission denied", "access is denied", "errno 13", "winerror 5")):
        return _error(
            "PERMISSION_DENIED",
            "Windows blocked access to that folder",
            prefix + "BoingBoing Downloader doesn't have permission to write there.",
            "Choose a folder inside your Downloads or Music library, or check the folder's permissions.",
            raw,
        )

    if any(token in lowered for token in ("being used by another process", "winerror 32", "file is open", "sharing violation")):
        return _error(
            "FILE_IN_USE",
            "A file is open in another app",
            prefix + "Another program is holding the file BoingBoing Downloader needs to replace.",
            "Close the player or editor using that file, then try again.",
            raw,
        )

    # FFmpeg / conversion problems.
    if any(token in lowered for token in ("ffmpeg is not installed", "ffmpeg not installed", "ffmpeg not found", "ffprobe and ffmpeg not found", "ffmpeg is missing", "ffmpeg not found. please install")):
        return _error(
            "FFMPEG_MISSING",
            "FFmpeg is missing",
            "BoingBoing Downloader needs FFmpeg to convert and finish downloads, but couldn't find it.",
            "Install FFmpeg and make sure both ffmpeg and ffprobe are on your PATH, then restart BoingBoing Downloader.",
            raw,
        )

    if "ffmpeg" in lowered and any(token in lowered for token in ("failed", "error", "exited with code", "conversion")):
        return _error(
            "CONVERSION_FAILED",
            "The file couldn't be converted",
            prefix + "FFmpeg started but couldn't finish processing the media.",
            "Try a different format, or choose a lower video quality.",
            raw,
        )

    # Authentication / availability. Private-content checks must come before
    # the sign-in check: YouTube's private-video message also says "Sign in".
    if any(token in lowered for token in ("private video", "this video is private", "video is private", "private account", "this account is private", "content is private")):
        return _error(
            "PRIVATE_CONTENT",
            "That content is private",
            prefix + "Only public or unlisted links can be downloaded.",
            "Ask the owner to make it public, or try a different link.",
            raw,
        )

    if any(token in lowered for token in ("sign in", "login required", "log in", "cookies", "age-restricted", "age restricted", "confirm your age", "members-only", "members only", "this video is only available to")):
        return _error(
            "SIGN_IN_REQUIRED",
            "This one needs a signed-in account",
            prefix + "The site won't share this media with a signed-out downloader.",
            "Age-restricted, members-only and private content aren't supported. Try a public version of the link.",
            raw,
        )

    if any(token in lowered for token in ("not available in your country", "available in your country", "geo restricted", "georestricted", "blocked it in your country", "not available in your region", "video unavailable in your")):
        return _error(
            "GEO_BLOCKED",
            "Not available in your region",
            prefix + "The site has restricted this media to other countries.",
            "There's no local workaround for regional blocks. Try another source for the same title.",
            raw,
        )

    if any(token in lowered for token in ("http error 429", "too many requests", "rate limit", "rate-limit")):
        return _error(
            "RATE_LIMITED",
            "The site asked us to slow down",
            prefix + "Too many requests were sent in a short time.",
            "Wait a minute or two, then try again.",
            raw,
        )

    if any(token in lowered for token in (
        "video unavailable", "this video is unavailable", "video has been removed", "has been removed",
        "account associated with this video has been terminated", "copyright", "no longer available",
        "content isn't available", "content is not available", "this video is no longer",
        "track no longer exists", "episode no longer exists", "does not exist", "not found", "http error 404", "http error 410",
    )):
        return _error(
            "UNAVAILABLE",
            "That media isn't available",
            prefix + "The site says the link no longer points to something playable.",
            "Double-check that the link still works in your browser, or search for another upload.",
            raw,
        )

    if any(token in lowered for token in ("unsupported url", "no suitable extractor", "is not a valid url", "unable to extract", "could not find a suitable")):
        return _error(
            "UNSUPPORTED_URL",
            "That link isn't supported",
            prefix + "The page doesn't contain media BoingBoing Downloader knows how to download.",
            "Open the link in your browser and copy the address of the actual video, song or playlist.",
            raw,
        )

    if any(token in lowered for token in ("http error 401", "http error 403", "forbidden", "access denied")):
        return _error(
            "ACCESS_DENIED",
            "The site refused access",
            prefix + "This page needs permission BoingBoing Downloader doesn't have.",
            "Make sure the link is public and works in a private browser window, then try again.",
            raw,
        )

    # Network problems.
    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionError)) or any(token in lowered for token in (
        "timed out", "timeout", "getaddrinfo failed", "name or service not known", "temporary failure in name resolution",
        "nodename nor servname", "connection refused", "connection reset", "connection aborted", "failed to resolve",
        "network is unreachable", "unable to download webpage", "urlopen error", "ssl", "proxyerror", "max retries exceeded",
        "remote end closed connection", "incompleteread", "connectionerror", "transporterror",
    )):
        code = "NETWORK_ERROR"
        title = "Couldn't reach the site"
        message = prefix + "The connection timed out or couldn't be established."
        hint = "Check your internet connection, turn off any VPN or proxy that might be blocking the site, then try again."
        if context == "inspect":
            title = "Couldn't read that link"
            message = "The site didn't respond in time."
        return _error(code, title, message, hint, raw)

    # yt-dlp format selection and matching.
    if any(token in lowered for token in ("requested format is not available", "no video formats found", "no video could be found")):
        return _error(
            "FORMAT_UNAVAILABLE",
            "That quality isn't available",
            prefix + "This link doesn't offer the format or quality you picked.",
            "Try Best quality or a different format.",
            raw,
        )

    if any(token in lowered for token in ("no results found for song", "no results found", "couldn't find a downloadable match", "no playable")):
        return _error(
            "NO_MATCH",
            "Couldn't find a matching source",
            prefix + "BoingBoing Downloader couldn't find a downloadable version of this track.",
            "The track may be too rare or region-locked. Try another link or a different track.",
            raw,
        )

    if "live event" in lowered or "this live event will begin" in lowered or "premieres in" in lowered:
        return _error(
            "NOT_STARTED",
            "This hasn't started yet",
            prefix + "The page is for a live event or premiere that hasn't begun.",
            "Come back once it's available to watch.",
            raw,
        )

    if "is live" in lowered or "live stream" in lowered and context == "download":
        return _error(
            "LIVE_STREAM",
            "Live streams can't be saved",
            prefix + "BoingBoing Downloader downloads finished media, not an ongoing broadcast.",
            "Try again after the stream has ended and a replay is posted.",
            raw,
        )

    # Spotify-specific.
    if any(token in lowered for token in ("spotify", "spotdl")):
        return _error(
            "SPOTIFY_FAILED",
            "Spotify download failed",
            prefix + "The Spotify link could be read, but matching or saving it didn't work.",
            "Check that the link is public and try again. If it keeps failing, try the same track directly from YouTube.",
            raw,
        )

    if context == "inspect":
        return _error(
            "INSPECT_FAILED",
            "Couldn't read that link",
            "The site didn't return usable details for this page.",
            "Check the link in your browser, then paste it again. Some sites need the original page rather than a shortened link.",
            raw,
        )

    return _error(
        "DOWNLOAD_FAILED",
        "The download didn't finish",
        prefix + "Something interrupted the download before it could be saved.",
        "Try again. If it keeps failing, try a different format or quality.",
        raw,
    )
