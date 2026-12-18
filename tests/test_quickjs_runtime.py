import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cadence import downloader
from tests.test_ytdlp_hooks import FakeCtx

QJS_NAME = "qjs.exe" if os.name == "nt" else "qjs"


class QuickJsRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cadence_quickjs_paths_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _touch(self, relative):
        path = self.tmp / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"qjs")
        return path

    def test_source_vendor_quickjs_is_found(self):
        local = self._touch(f"project/vendor/quickjs/{QJS_NAME}")
        with mock.patch.object(downloader, "__file__", str(self.tmp / "project/cadence/downloader.py")), \
             mock.patch.object(downloader.sys, "frozen", False, create=True), \
             mock.patch.object(downloader.shutil, "which", return_value=None):
            self.assertEqual(downloader.find_js_runtime(), str(local))

    def test_frozen_install_quickjs_is_found_beside_exe(self):
        installed = self._touch(f"install/js/{QJS_NAME}")
        exe = self.tmp / "install/BoingBoingDownloader.exe"
        exe.write_bytes(b"x")
        with mock.patch.object(downloader.sys, "frozen", True, create=True), \
             mock.patch.object(downloader.sys, "executable", str(exe)), \
             mock.patch.object(downloader.sys, "_MEIPASS", str(self.tmp / "missing-mei"), create=True), \
             mock.patch.object(downloader.shutil, "which", return_value=None):
            self.assertEqual(downloader.find_js_runtime(), str(installed))

    def test_ytdlp_options_include_quickjs_runtime(self):
        ctx = FakeCtx()
        job = downloader._YtDlpJob(ctx, {"mode": "audio", "format": "mp3", "quality": "Best", "output_dir": str(self.tmp), "url": "https://example.com/x", "kind": "video", "item_count": 1})
        with mock.patch.object(downloader, "find_js_runtime", return_value="C:/tools/qjs.exe"):
            opts = downloader._build_ytdlp_options(job, None, sys.executable)
        self.assertEqual(opts["js_runtimes"], {"quickjs": {"path": "C:/tools/qjs.exe"}})

    def test_inspect_ytdlp_uses_quickjs_runtime(self):
        captured = {}

        class FakeYDL:
            def __init__(self, opts):
                captured.update(opts)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def extract_info(self, url, download=False):
                raise RuntimeError("stop")

        fake_yt_dlp = mock.Mock(YoutubeDL=FakeYDL)
        with mock.patch.object(downloader, "_require_ytdlp", return_value=fake_yt_dlp), \
             mock.patch.object(downloader, "find_js_runtime", return_value="C:/tools/qjs.exe"), \
             mock.patch.object(downloader, "classify_exception", return_value={"code": "X", "title": "t", "message": "m"}):
            with self.assertRaises(downloader.AppError):
                downloader._inspect_ytdlp("https://www.youtube.com/watch?v=KZzfyiRys7A")
        self.assertEqual(captured["js_runtimes"], {"quickjs": {"path": "C:/tools/qjs.exe"}})

    def test_spotdl_downloader_passes_quickjs_runtime(self):
        captured = {}

        class FakeProgress:
            web_ui = False
            update_callback = None

        class FakeDownloader:
            def __init__(self, settings):
                captured.update(settings)
                self.settings = settings
                self.loop = object()
                self.progress_handler = FakeProgress()
                self.errors = []
                self.scan_formats = []

        with mock.patch.object(downloader, "find_js_runtime", return_value="C:/tools/qjs.exe"), \
             mock.patch("spotdl.download.downloader.Downloader", FakeDownloader):
            downloader._create_spotdl_downloader(self.tmp, "mp3", sys.executable)
        self.assertIn('--js-runtimes "quickjs:C:/tools/qjs.exe"', captured.get("yt_dlp_args", ""))
