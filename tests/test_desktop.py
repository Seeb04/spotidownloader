import os
import shutil
import socket
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from cadence.desktop import WINDOW_BACKGROUND, WINDOW_HEIGHT, WINDOW_MIN_SIZE, WINDOW_WIDTH, run_desktop
from cadence.errors import AppError


class FakeClosedEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


class FakeEvents:
    def __init__(self):
        self.closed = FakeClosedEvent()


class FakeWindow:
    def __init__(self, args, kwargs):
        self.args = args
        self.kwargs = kwargs
        self.events = FakeEvents()


class FakeWebview:
    def __init__(self, *, fail_create=False, fetch_status=None):
        self.windows = []
        self.start_kwargs = None
        self.fail_create = fail_create
        self.fetch_status = fetch_status
        self.url = None

    def create_window(self, *args, **kwargs):
        if self.fail_create:
            raise RuntimeError("WebView2 runtime is missing")
        window = FakeWindow(args, kwargs)
        self.windows.append(window)
        self.url = args[1] if len(args) > 1 else kwargs.get("url")
        return window

    def start(self, **kwargs):
        self.start_kwargs = kwargs
        if self.url and self.fetch_status is not None:
            with urllib.request.urlopen(self.url, timeout=4) as response:
                self.fetch_status.append(response.status)
        for handler in self.windows[0].events.closed.handlers:
            handler()


def port_is_closed(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) != 0


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cadence_desktop_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = mock.patch.dict(os.environ, {"CADENCE_CONFIG_DIR": str(self.tmp / "cfg")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_run_desktop_opens_one_window_then_stops_server(self):
        fake = FakeWebview(fetch_status=[])
        code = run_desktop(webview_module=fake)
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.windows), 1)
        window = fake.windows[0]
        title, url = window.args[0], window.args[1]
        self.assertEqual(title, "BoingBoing Downloader")
        self.assertTrue(url.startswith("http://127.0.0.1:"))
        self.assertEqual(window.kwargs["width"], WINDOW_WIDTH)
        self.assertEqual(window.kwargs["height"], WINDOW_HEIGHT)
        self.assertEqual(window.kwargs["min_size"], WINDOW_MIN_SIZE)
        self.assertEqual(window.kwargs["background_color"], WINDOW_BACKGROUND)
        self.assertFalse(window.kwargs["confirm_close"])
        self.assertEqual(fake.fetch_status, [200])  # server was serving before close
        self.assertFalse(fake.start_kwargs["private_mode"])
        expected_gui = "edgechromium" if os.name == "nt" else None
        self.assertEqual(fake.start_kwargs["gui"], expected_gui)
        self.assertEqual(Path(fake.start_kwargs["storage_path"]), self.tmp / "cfg" / "webview")
        port = int(url.rsplit(":", 1)[1].strip("/"))
        self.assertTrue(port_is_closed(port), "server port must close after the window closes")

    def test_window_failure_stops_server_and_explains_webview2(self):
        fake = FakeWebview(fail_create=True)
        fake_url = {}

        original_create = fake.create_window

        def capture_and_fail(*args, **kwargs):
            fake_url["url"] = args[1]
            return original_create(*args, **kwargs)

        fake.create_window = capture_and_fail  # type: ignore[method-assign]
        with self.assertRaises(AppError) as ctx:
            run_desktop(webview_module=fake)
        self.assertEqual(ctx.exception.code, "DESKTOP_UNAVAILABLE")
        self.assertIn("WebView2", ctx.exception.hint)
        self.assertIn("WebView2 runtime is missing", ctx.exception.detail)
        port = int(fake_url["url"].rsplit(":", 1)[1].strip("/"))
        self.assertTrue(port_is_closed(port))

    def test_window_uses_configured_port(self):
        fake = FakeWebview(fetch_status=[])
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        code = run_desktop(port=port, webview_module=fake)
        self.assertEqual(code, 0)
        self.assertTrue(fake.windows[0].args[1].startswith(f"http://127.0.0.1:{port}/"))


if __name__ == "__main__":
    unittest.main()
