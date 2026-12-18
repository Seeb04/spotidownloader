"""Download pinned Linux FFmpeg/ffprobe and QuickJS for Render's native Python build."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import stat
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

FFMPEG_URL = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-12-17-12-44/"
    "ffmpeg-n9.1-54-gc04ebf51dc-linux64-gpl-9.1.tar.xz"
)
FFMPEG_SHA256 = "a1ca783619386ba677bc751b77d3835588e7f8a501004ca20d3fb241f8c9d3e6"
QUICKJS_URL = "https://github.com/quickjs-ng/quickjs/releases/download/v0.18.0/qjs-linux-x86_64"
QUICKJS_SHA256 = "85ded23b9fabe8c1644fc40a8d2bbdd71157affcbd807359c618cc717ee24d7d"
DEFAULT_ROOT = Path(__file__).resolve().parent.parent


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def _download_verified(url: str, target: Path, expected_sha256: str) -> Path:
    target = Path(target)
    expected = expected_sha256.strip().lower()
    if target.is_file() and _sha256(target) == expected:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".download")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "NinamanDownloaderRenderBuild/1.0"})
        with urllib.request.urlopen(request, timeout=180) as response, open(temp, "wb") as handle:
            shutil.copyfileobj(response, handle)
        actual = _sha256(temp)
        if actual != expected:
            raise ValueError(f"SHA-256 mismatch for {url}: expected {expected}, got {actual}")
        os.replace(temp, target)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
    return target


def install_quickjs(root: Path) -> Path:
    target = Path(root) / "vendor" / "quickjs" / "qjs"
    _download_verified(QUICKJS_URL, target, QUICKJS_SHA256)
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return target


def extract_ffmpeg_archive(archive_path: Path, root: Path) -> tuple[Path, Path]:
    bin_dir = Path(root) / "vendor" / "ffmpeg" / "bin"
    targets = {
        "ffmpeg": bin_dir / "ffmpeg",
        "ffprobe": bin_dir / "ffprobe",
    }
    with tarfile.open(Path(archive_path), mode="r:xz") as archive:
        members = {}
        for member in archive.getmembers():
            if not member.isfile():
                continue
            parts = [part for part in member.name.replace("\\", "/").split("/") if part]
            if len(parts) >= 2 and parts[-2] == "bin" and parts[-1] in targets:
                members[parts[-1]] = member
        missing = [name for name in targets if name not in members]
        if missing:
            raise RuntimeError(f"FFmpeg archive is missing: {', '.join(missing)}")
        bin_dir.mkdir(parents=True, exist_ok=True)
        for name, target in targets.items():
            temp = target.with_name(target.name + ".download")
            try:
                source = archive.extractfile(members[name])
                if source is None:
                    raise RuntimeError(f"FFmpeg archive entry could not be read: {name}")
                with source, open(temp, "wb") as handle:
                    shutil.copyfileobj(source, handle)
                os.replace(temp, target)
            finally:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
    for target in targets.values():
        target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return targets["ffmpeg"], targets["ffprobe"]


def install_ffmpeg(root: Path) -> tuple[Path, Path]:
    root = Path(root)
    bin_dir = root / "vendor" / "ffmpeg" / "bin"
    ffmpeg = bin_dir / "ffmpeg"
    ffprobe = bin_dir / "ffprobe"
    if ffmpeg.is_file() and ffprobe.is_file() and ffmpeg.stat().st_size > 0 and ffprobe.stat().st_size > 0:
        return ffmpeg, ffprobe
    with tempfile.TemporaryDirectory(prefix="ninaman-ffmpeg-") as temp_dir:
        archive = Path(temp_dir) / "ffmpeg-linux64-gpl.tar.xz"
        _download_verified(FFMPEG_URL, archive, FFMPEG_SHA256)
        return extract_ffmpeg_archive(archive, root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install Linux FFmpeg and QuickJS for a Render worker build.")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="Repository root (defaults to this checkout)")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    print(f"Installing Linux runtimes into {root} ...", flush=True)
    quickjs = install_quickjs(root)
    ffmpeg, ffprobe = install_ffmpeg(root)
    print(f"QuickJS: {quickjs}", flush=True)
    print(f"FFmpeg: {ffmpeg}", flush=True)
    print(f"FFprobe: {ffprobe}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
