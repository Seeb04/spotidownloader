import http.server
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class _RuntimeInstallerHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"this is not a signed Microsoft runtime installer"
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@unittest.skipUnless(os.name == "nt", "Windows PowerShell scripts are Windows-only")
class WindowsScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cadence_ps_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _powershell(self, runner_text, extra_path=None):
        runner = self.tmp / "runner.ps1"
        runner.write_text(runner_text, encoding="utf-8")
        env = os.environ.copy()
        if extra_path is not None:
            env["PATH"] = str(extra_path) + os.pathsep + env.get("PATH", "")
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(runner)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=40,
            env=env,
        )

    def test_python_probe_skips_candidate_that_writes_stderr(self):
        fakebin = self.tmp / "fakebin"
        fakebin.mkdir()
        (fakebin / "py.cmd").write_text("@echo off\r\necho simulated launcher error 1>&2\r\nexit /b 103\r\n", encoding="ascii")
        helper = ROOT / "scripts" / "setup_helpers.ps1"
        runner = (
            "$ErrorActionPreference = 'Stop'\n"
            f". '{helper}'\n"
            "$found = Get-BasePython\n"
            "Write-Output $found.Path\n"
        )
        result = self._powershell(runner, extra_path=fakebin)
        self.assertEqual(result.returncode, 0, msg=f"stdout={result.stdout!r}\nstderr={result.stderr!r}")
        python_path = result.stdout.strip().splitlines()[-1].strip()
        self.assertTrue(Path(python_path).is_file(), msg=f"unexpected python path: {python_path!r}")
        self.assertIn("python", Path(python_path).name.lower())

    def test_webview2_runtime_installer_rejects_nonempty_partial_file(self):
        partial = self.tmp / "partial.exe"
        partial.write_bytes(b"MZ" + b"\x00" * 150000)
        helper = ROOT / "scripts" / "build_helpers.ps1"
        runner = (
            "$ErrorActionPreference = 'Stop'\n"
            f". '{helper}'\n"
            f"if (Test-WebView2RuntimeInstaller -Path '{partial}') {{ exit 0 }} else {{ exit 2 }}\n"
        )
        result = self._powershell(runner)
        self.assertEqual(result.returncode, 2, msg=f"stdout={result.stdout!r}\nstderr={result.stderr!r}")

    def test_webview2_runtime_download_failure_does_not_leave_partial_final_file(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RuntimeInstallerHandler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            final = self.tmp / "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
            helper = ROOT / "scripts" / "build_helpers.ps1"
            runner = (
                "$ErrorActionPreference = 'Stop'\n"
                f". '{helper}'\n"
                "try {\n"
                f"  Get-WebView2RuntimeInstaller -Path '{final}' -Url 'http://127.0.0.1:{port}/runtime.exe'\n"
                "  exit 0\n"
                "} catch {\n"
                "  Write-Output $_.Exception.Message\n"
                "  exit 3\n"
                "}\n"
            )
            result = self._powershell(runner)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.assertNotEqual(result.returncode, 0, msg=f"invalid runtime installer was accepted: stdout={result.stdout!r}")
        self.assertEqual(result.returncode, 3, msg=f"stdout={result.stdout!r}\nstderr={result.stderr!r}")
        self.assertEqual(list(self.tmp.glob("MicrosoftEdgeWebView2RuntimeInstallerX64.exe*")), [])
