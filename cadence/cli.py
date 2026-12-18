"""Command-line entry point for BoingBoing Downloader."""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

from . import APP_NAME, __version__
from .desktop import run_desktop
from .errors import AppError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="boingboing-downloader",
        description="BoingBoing Downloader — download audio and video from Spotify, YouTube and other sites.",
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    parser.add_argument("--port", type=int, default=0, help="Local port for the app's internal server (default: choose a free port).")
    parser.add_argument("--verbose", action="store_true", help="Print internal HTTP request logs to the console.")
    return parser


def _write_line(stream: object, text: str) -> None:
    """Write a line only when a usable stream exists.

    Windowed PyInstaller builds have ``sys.stdout is None`` and
    ``sys.stderr is None``; calling ``print`` or ``.flush()`` there crashes the
    app before its window opens.
    """

    if stream is None:
        return
    try:
        stream.write(text + "\n")  # type: ignore[attr-defined]
        stream.flush()  # type: ignore[attr-defined]
    except Exception:
        pass


def _startup_error(text: str) -> None:
    _write_line(sys.stderr, text)
    if sys.stderr is None and sys.stdout is None and sys.platform == "win32":
        # A windowed build has no console; surface startup failures in a
        # native message box instead of failing silently.
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, f"{APP_NAME} couldn't start", 0x10)  # type: ignore[attr-defined]
        except Exception:
            pass


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run_desktop(port=args.port, verbose=args.verbose)
    except AppError as exc:
        _startup_error(f"{APP_NAME} couldn't start: {exc.message}" + (f"\n{exc.hint}" if exc.hint else ""))
        return 1
    except OSError as exc:
        _startup_error(f"{APP_NAME} couldn't start its local server: {exc}")
        return 1
