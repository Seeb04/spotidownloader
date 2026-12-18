import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cadence import downloader

FFMPEG_NAME = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
FFPROBE_NAME = "ffprobe.exe" if os.name == "nt" else "ffprobe"


class FfmpegDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cadence_ffmpeg_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _touch(self, relative):
        path = self.tmp / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        return path

    def test_source_vendor_ffmpeg_preferred_over_path(self):
        local = self._touch(f"project/vendor/ffmpeg/bin/{FFMPEG_NAME}")
        system = self._touch(f"system/{FFMPEG_NAME}")
        with mock.patch.object(downloader, "__file__", str(self.tmp / "project/cadence/downloader.py")), \
             mock.patch.object(downloader.sys, "frozen", False, create=True), \
             mock.patch.object(downloader.shutil, "which", return_value=str(system)):
            self.assertEqual(downloader.find_ffmpeg(), str(local))

    def test_frozen_install_ffmpeg_found_beside_exe(self):
        installed = self._touch(f"install/ffmpeg/bin/{FFMPEG_NAME}")
        exe = self.tmp / "install/BoingBoingDownloader.exe"
        exe.write_bytes(b"x")
        with mock.patch.object(downloader.sys, "frozen", True, create=True), \
             mock.patch.object(downloader.sys, "executable", str(exe)), \
             mock.patch.object(downloader.sys, "_MEIPASS", str(self.tmp / "missing-mei"), create=True), \
             mock.patch.object(downloader.shutil, "which", return_value=None):
            self.assertEqual(downloader.find_ffmpeg(), str(installed))

    def test_path_is_used_when_no_local_ffmpeg_exists(self):
        system = self._touch(f"system/{FFMPEG_NAME}")
        with mock.patch.object(downloader, "_local_ffmpeg_candidates", return_value=[]), \
             mock.patch.object(downloader.shutil, "which", return_value=str(system)):
            self.assertEqual(downloader.find_ffmpeg(), str(system))

    def test_ffprobe_prefers_sibling_of_chosen_ffmpeg(self):
        ffmpeg = self._touch(f"local/{FFMPEG_NAME}")
        sibling = self._touch(f"local/{FFPROBE_NAME}")
        system_probe = self._touch(f"system/{FFPROBE_NAME}")
        with mock.patch.object(downloader.shutil, "which", return_value=str(system_probe)):
            self.assertEqual(downloader.find_ffprobe(str(ffmpeg)), str(sibling))

    def test_ffprobe_falls_back_to_path(self):
        ffmpeg = self._touch(f"local/{FFMPEG_NAME}")
        system_probe = self._touch(f"system/{FFPROBE_NAME}")
        with mock.patch.object(downloader.shutil, "which", return_value=str(system_probe)):
            self.assertEqual(downloader.find_ffprobe(str(ffmpeg)), str(system_probe))

    def test_missing_ffmpeg_hint_points_to_server_install(self):
        with mock.patch.object(downloader, "find_ffmpeg", return_value=None):
            with self.assertRaises(downloader.AppError) as ctx:
                downloader._require_ffmpeg()
        self.assertEqual(ctx.exception.code, "FFMPEG_MISSING")
        self.assertIn("server PATH", ctx.exception.hint)

    def test_ffprobe_without_argument_finds_local_ffmpeg_sibling(self):
        self._touch(f"project/vendor/ffmpeg/bin/{FFMPEG_NAME}")
        sibling = self._touch(f"project/vendor/ffmpeg/bin/{FFPROBE_NAME}")
        with mock.patch.object(downloader, "__file__", str(self.tmp / "project/cadence/downloader.py")), \
             mock.patch.object(downloader.sys, "frozen", False, create=True), \
             mock.patch.object(downloader.shutil, "which", return_value=None):
            self.assertEqual(downloader.find_ffprobe(), str(sibling))
