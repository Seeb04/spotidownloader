import contextlib
import hashlib
import io
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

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

    def test_extract_ffmpeg_zip_rejects_empty_member(self):
        archive = self.tmp / "empty-member.zip"
        members = dict(self.good)
        members["ffmpeg-9.1-essentials_build/bin/ffprobe.exe"] = b""
        make_zip(archive, members)
        dest = self.tmp / "vendor"
        with self.assertRaises(RuntimeError):
            fetch_ffmpeg.extract_ffmpeg_zip(archive, dest)
        self.assertFalse(fetch_ffmpeg.is_ffmpeg_installed(dest))
        self.assertFalse((dest / "bin/ffmpeg.exe").exists())

    def test_force_failure_keeps_existing_install(self):
        dest = self.tmp / "vendor"
        (dest / "bin").mkdir(parents=True)
        (dest / "bin/ffmpeg.exe").write_bytes(b"old-ffmpeg")
        (dest / "bin/ffprobe.exe").write_bytes(b"old-ffprobe")
        (dest / "LICENSE").write_bytes(b"old-license")
        archive = self.tmp / "bad.zip"
        members = dict(self.good)
        members["ffmpeg-9.1-essentials_build/bin/ffprobe.exe"] = b""
        make_zip(archive, members)
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(fetch_ffmpeg.main(["--archive", str(archive), "--dest", str(dest), "--force"]), 1)
        self.assertEqual((dest / "bin/ffmpeg.exe").read_bytes(), b"old-ffmpeg")
        self.assertEqual((dest / "bin/ffprobe.exe").read_bytes(), b"old-ffprobe")
        self.assertEqual((dest / "LICENSE").read_bytes(), b"old-license")
        self.assertTrue(fetch_ffmpeg.is_ffmpeg_installed(dest))
        self.assertFalse((dest / ".incomplete").exists())

    def test_failed_promotion_marks_install_incomplete_and_retry_succeeds(self):
        archive = self.tmp / "ffmpeg.zip"
        make_zip(archive, self.good)
        dest = self.tmp / "vendor"
        real_replace = os.replace

        def flaky_replace(src, dst):
            if Path(dst) == dest / "bin" / "ffprobe.exe":
                raise OSError("simulated disk error")
            return real_replace(src, dst)

        with mock.patch.object(fetch_ffmpeg.os, "replace", side_effect=flaky_replace):
            with self.assertRaises(OSError):
                fetch_ffmpeg.extract_ffmpeg_zip(archive, dest)
        self.assertTrue((dest / ".incomplete").exists())
        self.assertFalse(fetch_ffmpeg.is_ffmpeg_installed(dest))
        self.assertEqual(list(self.tmp.glob(".vendor-staging-*")), [])

        fetch_ffmpeg.extract_ffmpeg_zip(archive, dest)
        self.assertFalse((dest / ".incomplete").exists())
        self.assertTrue(fetch_ffmpeg.is_ffmpeg_installed(dest))
        self.assertEqual((dest / "bin/ffmpeg.exe").read_bytes(), b"fake-ffmpeg")
        self.assertEqual((dest / "bin/ffprobe.exe").read_bytes(), b"fake-ffprobe")
        self.assertEqual((dest / "LICENSE").read_bytes(), b"GPL text")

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
