import contextlib
import hashlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path

from scripts import fetch_quickjs


class FetchQuickJsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cadence_quickjs_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake = self.tmp / "qjs-source.exe"
        self.fake.write_bytes(b"fake-quickjs")
        self.digest = hashlib.sha256(b"fake-quickjs").hexdigest()

    def test_download_quickjs_verifies_and_writes(self):
        dest = self.tmp / "vendor"
        with contextlib.redirect_stdout(io.StringIO()):
            target = fetch_quickjs.download_quickjs(dest, url=self.fake.as_uri(), expected_sha256=self.digest)
        self.assertEqual(target, dest / "qjs.exe")
        self.assertEqual(target.read_bytes(), b"fake-quickjs")
        self.assertEqual(list(dest.glob("*.download")), [])

    def test_download_quickjs_rejects_bad_hash_and_leaves_no_partial(self):
        dest = self.tmp / "vendor"
        with self.assertRaises(ValueError):
            fetch_quickjs.download_quickjs(dest, url=self.fake.as_uri(), expected_sha256="0" * 64)
        self.assertEqual(list(dest.glob("qjs*")) if dest.exists() else [], [])

    def test_download_quickjs_skips_valid_file_and_force_replaces(self):
        dest = self.tmp / "vendor"
        with contextlib.redirect_stdout(io.StringIO()):
            fetch_quickjs.download_quickjs(dest, url=self.fake.as_uri(), expected_sha256=self.digest)
            # Existing valid copy must be reused even with an unreachable URL.
            fetch_quickjs.download_quickjs(dest, url="http://127.0.0.1:1/nope", expected_sha256=self.digest)
        self.assertEqual((dest / "qjs.exe").read_bytes(), b"fake-quickjs")
        self.fake.write_bytes(b"newer-quickjs")
        new_digest = hashlib.sha256(b"newer-quickjs").hexdigest()
        with contextlib.redirect_stdout(io.StringIO()):
            fetch_quickjs.download_quickjs(dest, url=self.fake.as_uri(), expected_sha256=new_digest, force=True)
        self.assertEqual((dest / "qjs.exe").read_bytes(), b"newer-quickjs")
