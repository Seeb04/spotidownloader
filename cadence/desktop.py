"""Native desktop window for BoingBoing Downloader, backed by pywebview."""

from __future__ import annotations

import os
import threading
from typing import Any

from .config import config_dir
from .errors import AppError
from .server import create_server

APP_TITLE = "BoingBoing Downloader"
WINDOW_WIDTH = 1180
WINDOW_HEIGHT = 800
WINDOW_MIN_SIZE = (920, 640)
WINDOW_BACKGROUND = "#0B0B0D"


def _webview_backend() -> str | None:
    return "edgechromium" if os.name == "nt" else None


def create_window(url: str, webview_module: Any = None) -> Any:
    """Create the single application window."""

    if webview_module is None:
        webview_module = _import_webview()
    return webview_module.create_window(
        APP_TITLE,
        url,
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        min_size=WINDOW_MIN_SIZE,
        background_color=WINDOW_BACKGROUND,
        confirm_close=False,
    )


def _import_webview() -> Any:
    try:
        import webview  # type: ignore

        return webview
    except Exception as exc:
        raise AppError(
            "DESKTOP_UNAVAILABLE",
            "Desktop window support is missing",
            "BoingBoing Downloader needs the pywebview package to open its own window.",
            "Install it with: python -m pip install pywebview — then restart the app.",
            detail=str(exc),
            status=503,
        ) from exc


def run_desktop(port: int = 0, verbose: bool = False, webview_module: Any = None) -> int:
    """Start the local server, open the native window and block until it closes."""

    webview = webview_module or _import_webview()
    server = create_server(port=port, verbose=verbose)
    host, bound_port = server.server_address[:2]
    url = f"http://{host}:{bound_port}/"
    server_thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.1},
        daemon=True,
        name="media-downloader-web",
    )
    server_thread.start()

    def stop_services() -> None:
        server.manager.shutdown()
        server.shutdown()
        server_thread.join(timeout=3)
        server.server_close()

    try:
        window = create_window(url, webview)
        window.events.closed += stop_services

        storage_path = config_dir() / "webview"
        try:
            storage_path.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

        webview.start(
            gui=_webview_backend(),
            private_mode=False,
            storage_path=str(storage_path),
        )
    except AppError:
        stop_services()
        raise
    except Exception as exc:
        stop_services()
        raise AppError(
            "DESKTOP_UNAVAILABLE",
            "Couldn't open the app window",
            "BoingBoing Downloader couldn't start its desktop window.",
            "On Windows, install the Microsoft Edge WebView2 Runtime and try again. On Linux, install GTK 3 or Qt WebKit.",
            detail=str(exc),
            status=503,
        ) from exc

    stop_services()
    return 0
