"""Download and unpack the FFmpeg build used by Ninaman Downloader.

Standard library only so it can run before the project's virtual environment
has any third-party packages installed.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

FFMPEG_ZIP_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
FFMPEG_SHA256_URL = FFMPEG_ZIP_URL + ".sha256"
DEFAULT_DEST = Path(__file__).resolve().parent.parent / "vendor" / "ffmpeg"

_REQUIRED_MEMBERS = (
    ("bin/ffmpeg.exe", Path("bin") / "ffmpeg.exe"),
    ("bin/ffprobe.exe", Path("bin") / "ffprobe.exe"),
    ("LICENSE", Path("LICENSE")),
)
_REQUIRED_FILES = tuple(relative for _suffix, relative in _REQUIRED_MEMBERS)
_USER_AGENT = "NinamanDownloaderSetup/1.0"
_TIMEOUT_SECONDS = 60


def is_ffmpeg_installed(destination: Path) -> bool:
    """Return True only when all required FFmpeg files exist and are non-empty."""

    destination = Path(destination)
    for relative in _REQUIRED_FILES:
        path = destination / relative
        try:
            if not path.is_file() or path.stat().st_size <= 0:
                return False
        except OSError:
            return False
    return True


def verify_sha256(archive: Path, expected_hex: str) -> None:
    """Raise ValueError when the archive checksum does not match."""

    digest = hashlib.sha256()
    with open(archive, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest().lower()
    expected = str(expected_hex or "").strip().lower()
    if not expected or actual != expected:
        raise ValueError(f"SHA-256 mismatch for {archive.name}: expected {expected or 'nothing'}, got {actual}")


def _find_members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    found: dict[str, zipfile.ZipInfo] = {}
    members = []
    for info in archive.infolist():
        if info.is_dir():
            continue
        normalized = info.filename.replace("\\", "/").lstrip("/").lower()
        members.append((normalized, info))
    for suffix, required in _REQUIRED_MEMBERS:
        suffix_lower = suffix.lower()
        match = None
        for normalized, info in members:
            if normalized == suffix_lower or normalized.endswith("/" + suffix_lower):
                match = info
                break
        if match is not None:
            found[suffix] = match
    missing = [suffix for suffix, _relative in _REQUIRED_MEMBERS if suffix not in found]
    if missing:
        raise RuntimeError(f"FFmpeg archive is missing: {', '.join(missing)}")
    return found


def _extract_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".part")
    try:
        with archive.open(info) as source, open(temp, "wb") as destination:
            shutil.copyfileobj(source, destination)
        os.replace(temp, target)
    finally:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass


def extract_ffmpeg_zip(archive: Path, destination: Path) -> Path:
    """Extract ffmpeg.exe, ffprobe.exe and LICENSE from an FFmpeg zip archive."""

    archive = Path(archive)
    destination = Path(destination)
    with zipfile.ZipFile(archive) as zf:
        # Resolve and validate every member before writing anything.
        members = _find_members(zf)
        destination.mkdir(parents=True, exist_ok=True)
        for suffix, relative in _REQUIRED_MEMBERS:
            _extract_member(zf, members[suffix], destination / relative)
    return destination


def _open_url(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    return urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS)


def download_file(url: str, target: Path) -> None:
    """Download url to target via a temporary .part file."""

    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".part")
    try:
        with _open_url(url) as response, open(temp, "wb") as handle:
            shutil.copyfileobj(response, handle)
        os.replace(temp, target)
    finally:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass


def fetch_sha256(url: str = FFMPEG_SHA256_URL) -> str:
    with _open_url(url) as response:
        text = response.read(4096).decode("utf-8", "replace")
    parts = text.split()
    if not parts:
        raise ValueError("The FFmpeg checksum file was empty")
    candidate = parts[0].strip().lower()
    if len(candidate) != 64 or any(ch not in "0123456789abcdef" for ch in candidate):
        raise ValueError("The FFmpeg checksum response was not a SHA-256 value")
    return candidate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download or extract the FFmpeg build for Ninaman Downloader.")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST, help="Folder that should contain bin/ffmpeg.exe and bin/ffprobe.exe")
    parser.add_argument("--force", action="store_true", help="Replace an existing FFmpeg install")
    parser.add_argument("--archive", type=Path, help="Extract this local FFmpeg zip instead of downloading")
    args = parser.parse_args(argv)

    destination = args.dest
    if is_ffmpeg_installed(destination) and not args.force:
        print(f"FFmpeg is already present in {destination}")
        return 0

    try:
        if args.archive:
            extract_ffmpeg_zip(args.archive, destination)
        else:
            with tempfile.TemporaryDirectory(prefix="ninaman-ffmpeg-") as temp_dir:
                temp = Path(temp_dir)
                archive = temp / "ffmpeg.zip"
                print(f"Downloading FFmpeg from {FFMPEG_ZIP_URL} ...")
                download_file(FFMPEG_ZIP_URL, archive)
                print("Verifying checksum ...")
                expected = fetch_sha256(FFMPEG_SHA256_URL)
                verify_sha256(archive, expected)
                extract_ffmpeg_zip(archive, destination)
    except Exception as exc:
        print(f"FFmpeg setup failed: {exc}", file=sys.stderr)
        return 1

    print(f"FFmpeg installed in {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
