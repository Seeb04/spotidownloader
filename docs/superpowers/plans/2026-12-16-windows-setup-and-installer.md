# Windows Setup and Offline Installer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A fresh Windows clone boots with `setup.bat`, and `build_installer.bat` produces `dist\NinamanDownloader-Setup.exe` containing the app, FFmpeg, and WebView2 bootstrapper.

**Architecture:** Local FFmpeg is discovered next to the exe or in the project’s `vendor\ffmpeg\bin`. `scripts\fetch_ffmpeg.py` downloads and verifies Gyan.dev’s FFmpeg essentials build; `setup.ps1` provisions `.venv` and calls it. `build_installer.ps1` builds the PyInstaller app in `.venv` and compiles an Inno Setup 6 per-user installer.

**Tech Stack:** Python 3.11+ (stdlib-only fetch helper), PowerShell 5.1, PyInstaller, Inno Setup 6, Gyan.dev FFmpeg essentials, Microsoft Edge WebView2 Evergreen bootstrapper.

**Spec:** `docs/superpowers/specs/2026-12-16-windows-setup-and-installer-design.md`

## Global Constraints

- Windows clone setup and Windows x64 installer only; macOS/Linux source instructions stay unchanged.
- No admin rights or PATH edits for clone setup; installer uses `PrivilegesRequired=lowest`.
- FFmpeg source: `https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip`; checksum: same URL + `.sha256`; extract `ffmpeg.exe`, `ffprobe.exe`, `LICENSE`.
- WebView2 bootstrapper URL: `https://go.microsoft.com/fwlink/p/?LinkId=2124703`; installed filename `MicrosoftEdgeWebview2Setup.exe`.
- Output installer name: `dist\NinamanDownloader-Setup.exe`.
- Downloaded binaries live in `vendor\ffmpeg\` and `vendor\webview2\`, both gitignored.
- Installed layout: `NinamanDownloader.exe`, `ffmpeg\bin\ffmpeg.exe`, `ffmpeg\bin\ffprobe.exe`, `licenses\FFmpeg-LICENSE.txt`, uninstaller.
- Keep all 100 existing tests passing in both system Python and `.venv`; update README test count to the real final number.
- Do not commit `dist/`, `build/`, `.venv/`, `vendor/ffmpeg/`, or `vendor/webview2/`.

## Review Focus

- **Old or missing system FFmpeg / ffprobe on PATH:** local bundled FFmpeg and its sibling ffprobe must win; covered by Task 1 tests `test_source_vendor_ffmpeg_preferred_over_path`, `test_frozen_install_ffmpeg_found_beside_exe`, `test_ffprobe_prefers_sibling_of_chosen_ffmpeg`.
- **Partial or interrupted FFmpeg extraction / rerun:** setup must never report success with missing or stale files and `--force` must replace them; covered by Task 2 `test_extract_ffmpeg_zip_rejects_missing_binaries`, `test_main_archive_is_idempotent_and_force_restores`.
- **Fresh clone with no FFmpeg installed:** `setup.bat` must finish without admin/PATH changes; verified live in Task 3 and by installed health check in Task 4.
- **WebView2 missing or bootstrapper fails:** setup must abort with a clear message rather than leaving an unopenable app; pinned by Task 4 contract test `test_installer_script_has_required_install_layout` and code review of `PrepareToInstall`.
- **Uninstall after use:** installed files and shortcuts go, `%APPDATA%\Cadence` and downloads stay; verified live in Task 4.

---

### Task 1: Bundled FFmpeg discovery in the app

**Files:**
- Modify: `cadence/downloader.py`
- Test: `tests/test_ffmpeg_discovery.py`

**Interfaces:**
- Consumes: existing `find_ffmpeg() -> str | None`, `find_ffprobe(ffmpeg_exe: str | None = None) -> str | None`, `_require_ffmpeg() -> str`.
- Produces: `_local_ffmpeg_candidates() -> list[Path]` in `cadence/downloader.py`. It returns local candidate paths in priority order:
  - Every root = exe folder when `getattr(sys, "frozen", False)` (plus `sys._MEIPASS` if present), or `Path(__file__).resolve().parent.parent` when running from source.
  - For each root: `root/"ffmpeg"/"bin"/name` then `root/"vendor"/"ffmpeg"/"bin"/name`, where `name` is `ffmpeg.exe` on Windows and `ffmpeg` elsewhere.

- [ ] **Step 1: Write the failing tests in `tests/test_ffmpeg_discovery.py`**

```python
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
        exe = self.tmp / "install/NinamanDownloader.exe"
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

    def test_missing_ffmpeg_hint_points_to_setup_bat(self):
        with mock.patch.object(downloader, "find_ffmpeg", return_value=None):
            with self.assertRaises(downloader.AppError) as ctx:
                downloader._require_ffmpeg()
        self.assertEqual(ctx.exception.code, "FFMPEG_MISSING")
        self.assertIn("setup.bat", ctx.exception.hint)
```

- [ ] **Step 2: Run test file to verify it fails**

Run: `.venv\Scripts\python.exe -m unittest tests.test_ffmpeg_discovery -v`
Expected: FAIL/ERROR because `_local_ffmpeg_candidates` is missing and current lookup order/hint is wrong.

- [ ] **Step 3: Implement discovery in `cadence/downloader.py`**

Add `import sys`. Add `_local_ffmpeg_candidates()` as specified in Interfaces. Make `find_ffmpeg()` check each local candidate first, then `shutil.which("ffmpeg")`, then the existing spotDL and hardcoded fallbacks. Make `find_ffprobe(ffmpeg_exe)` check the sibling first when `ffmpeg_exe` is given, then `shutil.which("ffprobe")`. Update `_require_ffmpeg` hint to:

`"Run setup.bat from the project folder, or reinstall Ninaman Downloader so its bundled FFmpeg is restored."`

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv\Scripts\python.exe -m unittest tests.test_ffmpeg_discovery -v`
Expected: 6 tests pass. Also run `python -m unittest tests.test_ffmpeg_discovery -v`.

- [ ] **Step 5: Commit**

```powershell
git add cadence/downloader.py tests/test_ffmpeg_discovery.py
git commit -m "Find bundled and local FFmpeg before system copies"
```

---

### Task 2: FFmpeg fetch helper

**Files:**
- Create: `scripts/fetch_ffmpeg.py`
- Test: `tests/test_fetch_ffmpeg.py`
- Modify: `.gitignore`

**Interfaces:**
- `FFMPEG_ZIP_URL: str`, `FFMPEG_SHA256_URL: str` (constants above).
- `is_ffmpeg_installed(destination: Path) -> bool`: true only when `bin/ffmpeg.exe`, `bin/ffprobe.exe`, and `LICENSE` exist and are non-empty.
- `verify_sha256(archive: Path, expected_hex: str) -> None`: raises `ValueError` on mismatch.
- `extract_ffmpeg_zip(archive: Path, destination: Path) -> Path`: finds case-insensitive zip members ending in `bin/ffmpeg.exe`, `bin/ffprobe.exe`, and `LICENSE` (allowing a top-level version folder); writes `destination/bin/ffmpeg.exe`, `destination/bin/ffprobe.exe`, `destination/LICENSE`; raises `RuntimeError` naming the missing member otherwise; returns `destination`.
- `download_file(url: str, target: Path) -> None`: streams from `urllib.request.urlopen` with a 60-second timeout and a user agent, writing `.part` then replacing `target`.
- `main(argv: list[str] | None = None) -> int`: supports `--dest PATH` (default `vendor/ffmpeg` under the repo root), `--force`, and `--archive PATH`. Returns 0 on success, prints a short line, raises/exits nonzero with a clear message on failure. Normal path downloads the zip and `.sha256` text, verifies, extracts via a temp directory, and moves files into place. `--archive` skips network and checksum. Existing install is skipped unless `--force`.

- [ ] **Step 1: Write failing tests in `tests/test_fetch_ffmpeg.py`**

```python
import contextlib
import hashlib
import io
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
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, True))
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest tests.test_fetch_ffmpeg -v`
Expected: ERROR importing `scripts.fetch_ffmpeg`.

- [ ] **Step 3: Implement `scripts/fetch_ffmpeg.py` and update `.gitignore`**

Implement the functions and CLI above with standard library only. Use `zipfile.ZipFile` and copy bytes via temp files inside the destination to avoid half-written binaries. `extract_ffmpeg_zip` must only write final files after confirming all required members exist. For network mode, read checksum text as first whitespace token, download to a temp directory under system temp, verify, and extract.

Append to `.gitignore`:

```gitignore
# Downloaded runtime binaries (restored by scripts/fetch_ffmpeg.py and the installer build)
vendor/ffmpeg/
vendor/webview2/
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m unittest tests.test_fetch_ffmpeg -v` and `.venv\Scripts\python.exe -m unittest tests.test_fetch_ffmpeg -v`
Expected: 5 tests pass in both.

- [ ] **Step 5: Commit**

```powershell
git add scripts/fetch_ffmpeg.py tests/test_fetch_ffmpeg.py .gitignore
git commit -m "Add verified FFmpeg download helper for local setup"
```

---

### Task 3: Windows clone setup scripts

**Files:**
- Create: `setup.bat`
- Create: `scripts/setup.ps1`

**Interfaces:**
- `setup.bat` invokes `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<repo>\scripts\setup.ps1" %*`. It pauses only when `NINAMAN_NO_PAUSE` is undefined; exits with the PowerShell exit code.
- `scripts/setup.ps1`: `param([switch]$ForceFfmpeg)`; stops on errors; creates `.venv` if `.venv\Scripts\python.exe` is missing; validates Python >= 3.11; installs `requirements.txt`; invokes `scripts\fetch_ffmpeg.py` with optional `--force`; prints `.venv\Scripts\python.exe app.py` and `vendor\ffmpeg\bin` at the end.

- [ ] **Step 1: Write `scripts/setup.ps1` and `setup.bat`**

PowerShell 5.1 compatible only (no `??`, no ternary). Python discovery:

```powershell
function Get-BasePython {
    foreach ($candidate in @(@('py', '-3'), @('python'))) {
        $cmd = $candidate[0]
        $prefix = @($candidate | Select-Object -Skip 1)
        $probe = & $cmd @prefix -c "import sys; print(sys.executable); print(sys.version_info.major); print(sys.version_info.minor)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $probe.Count -ge 3) {
            $major = [int]$probe[1]; $minor = [int]$probe[2]
            if ($major -gt 3 -or ($major -eq 3 -and $minor -ge 11)) { return @{ Command = $cmd; Prefix = $prefix; Path = $probe[0].Trim() } }
        }
    }
    throw "Python 3.11 or newer is required. Install it from https://www.python.org/downloads/ and run setup.bat again."
}
```

After setup, print exact completion lines. `setup.bat`:

```bat
@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup.ps1" %*
set "RESULT=%ERRORLEVEL%"
echo.
if not defined NINAMAN_NO_PAUSE pause
exit /b %RESULT%
```

- [ ] **Step 2: Run live setup**

Run: `$env:NINAMAN_NO_PAUSE='1'; cmd /c setup.bat`
Expected: exit 0, prints `Setup complete.`, downloads/extracts FFmpeg into `vendor\ffmpeg\bin\ffmpeg.exe` and `ffprobe.exe`, writes `vendor\ffmpeg\LICENSE`.

- [ ] **Step 3: Verify idempotence and local discovery without system FFmpeg on PATH**

Run: `$env:NINAMAN_NO_PAUSE='1'; cmd /c setup.bat` again; expected exit 0 and a message that FFmpeg is already present.

Run:

```powershell
$old = $env:PATH
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
.venv\Scripts\python.exe -c "from cadence.downloader import find_ffmpeg, find_ffprobe; print(find_ffmpeg()); print(find_ffprobe())"
$env:PATH = $old
```

Expected: both printed paths are under `<repo>\vendor\ffmpeg\bin\`.

- [ ] **Step 4: Commit**

```powershell
git add setup.bat scripts/setup.ps1
git commit -m "Add one-command Windows clone setup"
```

---

### Task 4: Inno Setup installer and build pipeline

**Files:**
- Create: `installer/NinamanDownloader.iss`
- Create: `scripts/build_installer.ps1`
- Create: `build_installer.bat`
- Test: `tests/test_installer_contract.py`

**Interfaces:**
- `scripts/build_installer.ps1` (Windows PowerShell 5.1; `param([switch]$ForceFfmpeg)`):
  1. Calls `scripts\setup.ps1` (passing `-ForceFfmpeg` if requested).
  2. Installs PyInstaller into `.venv` with `.venv\Scripts\python.exe -m pip install --upgrade "pyinstaller>=6.0"`.
  3. Reads version with `.venv\Scripts\python.exe -c "import cadence; print(cadence.__version__)"`.
  4. Downloads `https://go.microsoft.com/fwlink/p/?LinkId=2124703` to `vendor\webview2\MicrosoftEdgeWebview2Setup.exe` using `Invoke-WebRequest -UseBasicParsing` if missing/empty.
  5. Finds `ISCC.exe` from PATH, `C:\Program Files (x86)\Inno Setup 6`, `C:\Program Files\Inno Setup 6`, or `%LOCALAPPDATA%\Programs\Inno Setup 6`; if absent runs `winget install --id JRSoftware.InnoSetup --exact --silent --accept-package-agreements --accept-source-agreements`, then searches again; throws with `https://jrsoftware.org/isdl.php` instructions if still absent.
  6. Runs `.venv\Scripts\python.exe -m PyInstaller NinamanDownloader.spec --noconfirm --clean`.
  7. Runs `& $iscc "/DAppVersion=$version" "installer\NinamanDownloader.iss"`, checks exit code and `dist\NinamanDownloader-Setup.exe`, prints its path and size.
- `installer/NinamanDownloader.iss` directives:
  - `AppId={{6F2E1C4A-9B7D-4E3F-A1C2-5D8E0F7A9B31}`, `AppName=Ninaman Downloader`, `AppVersion={#AppVersion}`, `DefaultDirName={localappdata}\Programs\Ninaman Downloader`, `DisableProgramGroupPage=yes`, `PrivilegesRequired=lowest`, `OutputDir=..\dist`, `OutputBaseFilename=NinamanDownloader-Setup`, `Compression=lzma2/max`, `SolidCompression=yes`, `WizardStyle=modern`, `CloseApplications=yes`, `UninstallDisplayIcon={app}\NinamanDownloader.exe`. Default `AppVersion` define `"3.0.0"` if `/DAppVersion` not passed.
  - `[Files]`: `..\dist\NinamanDownloader.exe` -> `{app}`; `..\vendor\ffmpeg\bin\ffmpeg.exe` and `ffprobe.exe` -> `{app}\ffmpeg\bin`; `..\vendor\ffmpeg\LICENSE` -> `{app}\licenses\FFmpeg-LICENSE.txt`; `..\vendor\webview2\MicrosoftEdgeWebview2Setup.exe` with `Flags: dontcopy`.
  - `[Icons]`: Start Menu shortcut; Desktop shortcut with task `desktopicon` (`Flags: unchecked`).
  - `[Run]`: post-install launch of `{app}\NinamanDownloader.exe`, `Flags: nowait postinstall skipifsilent`.
  - `[Code]`: `HasWebView2(): Boolean` checks binary `pv` under `HKLM\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}`, `HKLM\SOFTWARE\Microsoft\EdgeUpdate\Clients\{...}`, and `HKCU\Software\Microsoft\EdgeUpdate\Clients\{...}`; empty or `0.0.0.0` is missing. `PrepareToInstall(var NeedsRestart: Boolean): String`: if missing, `ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe')`, run it with `/silent /install` hidden and wait; on failure return `'Microsoft Edge WebView2 Runtime could not be installed. Install it from https://developer.microsoft.com/microsoft-edge/webview2/ and run this setup again.'`.
- `build_installer.bat`: wrapper like `setup.bat` calling `scripts\build_installer.ps1`, honoring `NINAMAN_NO_PAUSE`.

- [ ] **Step 1: Write `tests/test_installer_contract.py` first**

```python
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class InstallerContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.iss = (ROOT / "installer" / "NinamanDownloader.iss").read_text(encoding="utf-8")
        cls.build = (ROOT / "scripts" / "build_installer.ps1").read_text(encoding="utf-8")
        cls.bat = (ROOT / "build_installer.bat").read_text(encoding="utf-8")

    def test_installer_script_has_required_install_layout(self):
        for token in [
            "PrivilegesRequired=lowest",
            "DefaultDirName={localappdata}\\Programs\\Ninaman Downloader",
            "OutputBaseFilename=NinamanDownloader-Setup",
            "NinamanDownloader.exe",
            "ffmpeg\\bin",
            "ffprobe.exe",
            "FFmpeg-LICENSE.txt",
            "MicrosoftEdgeWebview2Setup.exe",
            "PrepareToInstall",
            "/silent /install",
            "developer.microsoft.com/microsoft-edge/webview2",
        ]:
            with self.subTest(token=token):
                self.assertIn(token, self.iss)

    def test_build_pipeline_references_required_tools_and_outputs(self):
        for token in [
            "JRSoftware.InnoSetup",
            "PyInstaller",
            "/DAppVersion=",
            "MicrosoftEdgeWebview2Setup.exe",
            "NinamanDownloader-Setup.exe",
        ]:
            with self.subTest(token=token):
                self.assertIn(token, self.build)
        self.assertIn("scripts\\build_installer.ps1", self.bat)
```

- [ ] **Step 2: Run contract tests to verify they fail**

Run: `python -m unittest tests.test_installer_contract -v`
Expected: FAIL because installer files do not exist yet.

- [ ] **Step 3: Write the ISS, build script, and batch wrapper**

Implement exactly as Interfaces above. In `build_installer.ps1`, always check `$LASTEXITCODE` after external commands and throw a clear message. In `[Code]`, ensure the WebView2 bootstrapper is only required when `HasWebView2()` is false so this developer machine (runtime already present) installs normally.

- [ ] **Step 4: Run contract tests**

Run: `python -m unittest tests.test_installer_contract -v` and `.venv\Scripts\python.exe -m unittest tests.test_installer_contract -v`
Expected: pass.

- [ ] **Step 5: Build the installer**

Run: `powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\build_installer.ps1`
Expected: exit 0; `dist\NinamanDownloader-Setup.exe` exists and is at least 50 MB. If Inno Setup is missing, build script installs it via winget; verify `ISCC.exe` is then found.

- [ ] **Step 6: Verify silent install, installed launch, and uninstall**

Use a temp scratch folder (delete it afterward). Run Inno setup silently to `$scratch\install`:

```powershell
$setup = (Resolve-Path 'dist\NinamanDownloader-Setup.exe').Path
$scratch = Join-Path $env:TEMP 'NinamanInstallVerify'
if (Test-Path $scratch) { Remove-Item $scratch -Recurse -Force }
$install = Join-Path $scratch 'install'
$configDir = Join-Path $scratch 'config'
$downloads = Join-Path $scratch 'downloads'
New-Item -ItemType Directory -Force -Path $configDir, $downloads | Out-Null
Set-Content -Path (Join-Path $configDir 'keep.txt') -Value 'keep'
Set-Content -Path (Join-Path $downloads 'keep.txt') -Value 'keep'
$p = Start-Process -FilePath $setup -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/NOICONS',"/DIR=$install" -Wait -PassThru
"setup exit=$($p.ExitCode)"
Get-ChildItem -Recurse $install | Select-Object -ExpandProperty FullName
```

Expected: exit 0 and the tree includes `NinamanDownloader.exe`, `ffmpeg\bin\ffmpeg.exe`, `ffmpeg\bin\ffprobe.exe`, `licenses\FFmpeg-LICENSE.txt`, `unins000.exe`.

Launch the installed app with FFmpeg stripped from PATH and temp config/download folders:

```powershell
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
$env:CADENCE_CONFIG_DIR = $configDir
$env:CADENCE_OUTPUT_DIR = $downloads
$app = Start-Process -FilePath (Join-Path $install 'NinamanDownloader.exe') -ArgumentList '--port','18765' -PassThru
$health = $null
for ($i = 0; $i -lt 60 -and $null -eq $health; $i++) {
    Start-Sleep -Milliseconds 500
    try { $health = Invoke-RestMethod -Uri 'http://127.0.0.1:18765/api/health' -TimeoutSec 2 } catch { }
}
$health | ConvertTo-Json -Depth 5
$health.tools.ffmpeg.available
$health.tools.ffmpeg.path
$health.tools.ffprobe.path
$app.CloseMainWindow() | Out-Null
if (-not $app.WaitForExit(10000)) { $app.Kill(); throw 'Installed app did not close cleanly' }
"exit=$($app.ExitCode)"
```

Expected: `ffmpeg.available` is `True`; both paths are under `$install\ffmpeg\bin\`; `CloseMainWindow()` closes the app and process exits within 10 seconds with exit code 0. Then run uninstaller from `$install\unins000.exe` with `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART`, wait, verify `$install` is gone (or only empty) and both `keep.txt` files still exist. Remove `$scratch`.

- [ ] **Step 7: Commit**

```powershell
git add installer/NinamanDownloader.iss scripts/build_installer.ps1 build_installer.bat tests/test_installer_contract.py
git commit -m "Add Inno Setup installer pipeline with bundled FFmpeg"
```

---

### Task 5: README and final regression pass

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Update README**

Add under Run it a Windows clone section:

```markdown
### Windows clone setup

Run `setup.bat` from the repository root. It creates `.venv`, installs the runtime requirements, and downloads `ffmpeg.exe`, `ffprobe.exe` and their license to `vendor\ffmpeg\`. Re-running it is safe. No administrator rights or PATH edits are needed. Then run `.venv\Scripts\python.exe app.py`.

For other systems, install FFmpeg with your package manager as listed under Requirements.
```

Update Packaging to document `build_installer.bat` / `scripts\build_installer.ps1`:
- installs PyInstaller into `.venv`, obtains WebView2 Evergreen bootstrapper and Inno Setup 6 (winget if missing), produces `dist\NinamanDownloader-Setup.exe`.
- describes per-user install path, bundled FFmpeg/ffprobe and license, WebView2 runtime check, shortcuts/uninstaller, uninstaller keeping `%APPDATA%\Cadence` and downloads.
- notes unsigned build/SmartScreen, WebView2 bootstrapper needs internet only if runtime missing, GPLv3 FFmpeg license at `vendor\ffmpeg\LICENSE` and installed `licenses\FFmpeg-LICENSE.txt`.

Mention `vendor\ffmpeg\` and `vendor\webview2\` are generated locally, not committed.

- [ ] **Step 2: Run full suite in both environments**

```powershell
python -m unittest discover -s tests -t .
.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

Expected: all tests pass. Update the README “The N tests cover…” count/description to the actual final count, including FFmpeg discovery, fetch helper, and installer contract checks.

- [ ] **Step 3: Final artifact check**

Confirm `dist\NinamanDownloader-Setup.exe` exists and `git status` only shows intended tracked changes (plus ignored build/vendor dirs). Do not add build artifacts or `vendor/` to Git.

- [ ] **Step 4: Commit**

```powershell
git add README.md
git commit -m "Document Windows setup and offline installer"
```
