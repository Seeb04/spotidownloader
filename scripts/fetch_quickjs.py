"""Download the pinned QuickJS runtime used by yt-dlp's YouTube challenge solver."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import urllib.request
from pathlib import Path

QUICKJS_VERSION = "v0.18.0"
QUICKJS_URL = "https://github.com/quickjs-ng/quickjs/releases/download/v0.18.0/qjs-windows-x86_64.exe"
QUICKJS_SHA256 = "ff03398d74ea6e6bd3a8e58058f7003225abcac229d7d57775b7aaae812a49c7"
DEFAULT_DEST = Path(__file__).resolve().parent.parent / "vendor" / "quickjs"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def download_quickjs(
    destination: Path,
    *,
    url: str = QUICKJS_URL,
    expected_sha256: str = QUICKJS_SHA256,
    force: bool = False,
) -> Path:
    destination = Path(destination)
    target = destination / "qjs.exe"
    expected = expected_sha256.strip().lower()
    if not force and target.is_file() and _sha256(target) == expected:
        print(f"QuickJS is already present in {destination}")
        return target
    destination.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".download")
    try:
        with urllib.request.urlopen(url, timeout=60) as response, open(temp, "wb") as handle:
            shutil.copyfileobj(response, handle)
        actual = _sha256(temp)
        if actual != expected:
            raise ValueError(f"SHA-256 mismatch for QuickJS: expected {expected}, got {actual}")
        os.replace(temp, target)
    finally:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass
    print(f"QuickJS installed in {destination}")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download the QuickJS runtime for BoingBoing Downloader.")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST, help="Folder that should contain qjs.exe")
    parser.add_argument("--force", action="store_true", help="Replace an existing QuickJS binary")
    args = parser.parse_args(argv)
    try:
        download_quickjs(args.dest, force=args.force)
    except Exception as exc:
        print(f"QuickJS setup failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
