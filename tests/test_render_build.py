import io
import shutil
import tarfile
import tempfile
import unittest
from pathlib import Path

from scripts import render_build


class RenderBuildTests(unittest.TestCase):
    def test_extract_ffmpeg_archive_places_only_binaries(self):
        tmp = Path(tempfile.mkdtemp(prefix="ninaman_render_build_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        archive_path = tmp / "ffmpeg.tar.xz"
        with tarfile.open(archive_path, "w:xz") as archive:
            for name, data in [
                ("ffmpeg-test/bin/ffmpeg", b"ffmpeg-binary"),
                ("ffmpeg-test/bin/ffprobe", b"ffprobe-binary"),
                ("ffmpeg-test/README.txt", b"ignored"),
            ]:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        root = tmp / "repo"
        ffmpeg, ffprobe = render_build.extract_ffmpeg_archive(archive_path, root)
        self.assertEqual(ffmpeg, root / "vendor" / "ffmpeg" / "bin" / "ffmpeg")
        self.assertEqual(ffprobe, root / "vendor" / "ffmpeg" / "bin" / "ffprobe")
        self.assertEqual(ffmpeg.read_bytes(), b"ffmpeg-binary")
        self.assertEqual(ffprobe.read_bytes(), b"ffprobe-binary")
        self.assertFalse((root / "vendor" / "ffmpeg" / "bin" / "README.txt").exists())

    def test_extract_ffmpeg_archive_rejects_missing_binary(self):
        tmp = Path(tempfile.mkdtemp(prefix="ninaman_render_build_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        archive_path = tmp / "ffmpeg.tar.xz"
        with tarfile.open(archive_path, "w:xz") as archive:
            data = b"only-ffmpeg"
            info = tarfile.TarInfo("ffmpeg-test/bin/ffmpeg")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        with self.assertRaises(RuntimeError) as ctx:
            render_build.extract_ffmpeg_archive(archive_path, tmp / "repo")
        self.assertIn("ffprobe", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
