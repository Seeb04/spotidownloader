import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(shutil.which("node"), "node is required to build the web site")
class WebBuildTests(unittest.TestCase):
    def run_build(self, output_dir, api_url=None):
        env = os.environ.copy()
        env["NINAMAN_OUTPUT_DIR"] = str(output_dir)
        if api_url is None:
            env.pop("NINAMAN_API_URL", None)
        else:
            env["NINAMAN_API_URL"] = api_url
        return subprocess.run(
            ["node", "scripts/build_web.mjs"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_build_web_copies_assets_and_writes_config(self):
        with tempfile.TemporaryDirectory(prefix="ninaman_web_build_") as tmp:
            out = Path(tmp) / "public"
            result = self.run_build(out, "https://api.example.test/")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((out / "index.html").is_file())
            for name in ("app.js", "styles.css", "favicon.svg"):
                self.assertTrue((out / "assets" / name).is_file(), name)
            self.assertEqual(
                (out / "config.js").read_text(encoding="utf-8"),
                'window.NINAMAN_CONFIG = {"apiBase":"https://api.example.test"};\n',
            )
            index = (out / "index.html").read_text(encoding="utf-8")
            self.assertLess(
                index.index('<script src="/config.js"></script>'),
                index.index('<script src="/assets/app.js"'),
            )

            stale = out / "stale.txt"
            stale.write_text("old", encoding="utf-8")
            result = self.run_build(out, None)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(stale.exists())
            self.assertEqual(
                (out / "config.js").read_text(encoding="utf-8"),
                'window.NINAMAN_CONFIG = {"apiBase":"http://127.0.0.1:8000"};\n',
            )


if __name__ == "__main__":
    unittest.main()
