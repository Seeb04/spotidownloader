import contextlib
import hashlib
import io
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts import fetch_ffmpeg


def make_zip(path, members):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)


class FetchFfmpegTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cadence_fetch_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.good = {
            "ffmpeg-9.1-essentials_build/bin/ffmpeg.exe": b"fake-ffmpeg",
            "ffmpeg-9.1-essentials_build/bin/ffprobe.exe": b"fake-ffprobe",
            "ffmpeg-9.1-essentials_build/LICENSE": b"GPL text",
        }

    def test_extract_ffmpeg_zip_copies_binaries_and_license(self):
        archive = self.tmp / "ffmpeg.zip"
        make_zip(archive, self.good)
        dest = self.tmp / "vendor"
        self.assertEqual(fetch_ffmpeg.extract_ffmpeg_zip(archive, dest), dest)
        self.assertEqual((dest / "bin/ffmpeg.exe").read_bytes(), b"fake-ffmpeg")
        self.assertEqual((dest / "bin/ffprobe.exe").read_bytes(), b"fake-ffprobe")
        self.assertEqual((dest / "LICENSE").read_bytes(), b"GPL text")

    def test_extract_ffmpeg_zip_rejects_missing_binaries(self):
        archive = self.tmp / "broken.zip"
        make_zip(archive, {"ffmpeg-9.1/bin/ffmpeg.exe": b"only one"})
        with self.assertRaises(RuntimeError):
            fetch_ffmpeg.extract_ffmpeg_zip(archive, self.tmp / "vendor")
        self.assertFalse((self.tmp / "vendor/bin/ffprobe.exe").exists())

    def test_verify_sha256_accepts_and_rejects(self):
        archive = self.tmp / "data.zip"
        archive.write_bytes(b"hello")
        digest = hashlib.sha256(b"hello").hexdigest()
        fetch_ffmpeg.verify_sha256(archive, digest.upper())
        with self.assertRaises(ValueError):
            fetch_ffmpeg.verify_sha256(archive, "0" * 64)

    def test_is_ffmpeg_installed_requires_all_files_nonempty(self):
        dest = self.tmp / "vendor"
        self.assertFalse(fetch_ffmpeg.is_ffmpeg_installed(dest))
        (dest / "bin").mkdir(parents=True)
        (dest / "bin/ffmpeg.exe").write_bytes(b"x")
        (dest / "bin/ffprobe.exe").write_bytes(b"x")
        self.assertFalse(fetch_ffmpeg.is_ffmpeg_installed(dest))
        (dest / "LICENSE").write_text("gpl", encoding="utf-8")
        self.assertTrue(fetch_ffmpeg.is_ffmpeg_installed(dest))

    def test_main_archive_is_idempotent_and_force_restores(self):
        archive = self.tmp / "ffmpeg.zip"
        make_zip(archive, self.good)
        dest = self.tmp / "vendor"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(fetch_ffmpeg.main(["--archive", str(archive), "--dest", str(dest)]), 0)
        self.assertEqual((dest / "bin/ffmpeg.exe").read_bytes(), b"fake-ffmpeg")
        (dest / "bin/ffmpeg.exe").write_bytes(b"local-change")
        with contextlib.redirect_stdout(out):
            self.assertEqual(fetch_ffmpeg.main(["--archive", str(archive), "--dest", str(dest)]), 0)
        self.assertEqual((dest / "bin/ffmpeg.exe").read_bytes(), b"local-change")
        with contextlib.redirect_stdout(out):
            self.assertEqual(fetch_ffmpeg.main(["--archive", str(archive), "--dest", str(dest), "--force"]), 0)
        self.assertEqual((dest / "bin/ffmpeg.exe").read_bytes(), b"fake-ffmpeg")
