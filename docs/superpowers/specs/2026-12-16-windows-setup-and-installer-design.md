# Windows Setup and Offline Installer Design

## Intent

A fresh Windows clone of Ninaman Downloader should run with one command, and an end user should get one `Setup.exe` that needs no Python, no FFmpeg and no admin rights.

## Goals

- `setup.bat` prepares a working local environment: `.venv`, runtime requirements, and local `ffmpeg.exe` / `ffprobe.exe` with their license.
- The app finds project-local or install-local FFmpeg before any system copy.
- `build_installer.bat` / `scripts\build_installer.ps1` produces `dist\NinamanDownloader-Setup.exe`.
- The installer is per-user, creates shortcuts and an uninstaller, checks/installs WebView2 when missing, and leaves user settings and downloads alone on uninstall.

## Non-goals

- macOS or Linux installers.
- Code signing.
- Auto-updates.
- Installing Python or FFmpeg system-wide.

## Approaches

1. **Bundled offline installer + Windows clone setup (chosen).** The clone setup downloads FFmpeg into the project; the installer bundles the app, FFmpeg and the WebView2 bootstrapper. Works without internet after install, at the cost of a larger setup file.
2. Online-download installer. Smaller setup file, but depends on internet and proxies during installation.
3. Dependencies-only installer. Installs Python, pip and FFmpeg system-wide and runs from source; slower, needs admin, and is easier to break.

## Design

### Clone setup

- `setup.bat` at the repository root calls `scripts\setup.ps1` using Windows PowerShell 5.1 compatible syntax with execution policy bypassed.
- `setup.ps1` finds Python 3.11+ via `py -3` or `python`, creates `.venv` when missing, upgrades pip, installs `requirements.txt`, then runs `scripts\fetch_ffmpeg.py`.
- `scripts\fetch_ffmpeg.py` uses only the standard library. It downloads `https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip`, checks the published SHA-256 from `ffmpeg-release-essentials.zip.sha256`, and extracts the archive's `bin/ffmpeg.exe`, `bin/ffprobe.exe` and `LICENSE` into `vendor\ffmpeg\bin\ffmpeg.exe`, `vendor\ffmpeg\bin\ffprobe.exe` and `vendor\ffmpeg\LICENSE`.
- Re-running setup is safe: working local files are skipped unless `--force` is passed. `--archive <path>` extracts a local zip without downloading, which makes testing and offline setup possible.
- No PATH changes and no admin rights. The app still starts with `.venv\Scripts\python.exe app.py`.
- `vendor\ffmpeg\` and `vendor\webview2\` are gitignored.

### App FFmpeg discovery

- `find_ffmpeg()` checks local candidates first:
  - Frozen/installed app: `<exe folder>\ffmpeg\bin\ffmpeg.exe`.
  - Source clone: `<project>\vendor\ffmpeg\bin\ffmpeg.exe`.
  - Then existing PATH, spotDL and common install locations remain as fallbacks.
- `find_ffprobe(ffmpeg_exe)` checks for `ffprobe.exe` beside the chosen FFmpeg first, then PATH.
- The missing-FFmpeg error hint points to `setup.bat` or reinstalling the app.

### Installer build

- `scripts\build_installer.ps1` calls `scripts\setup.ps1`, installs PyInstaller into `.venv`, downloads the WebView2 Evergreen bootstrapper into `vendor\webview2\MicrosoftEdgeWebview2Setup.exe`, and locates Inno Setup 6 (installing `JRSoftware.InnoSetup` through `winget` when missing).
- It builds the app with `.venv\Scripts\python.exe -m PyInstaller NinamanDownloader.spec --noconfirm --clean`, reads `cadence.__version__`, and compiles `installer\NinamanDownloader.iss` with `/DAppVersion=<version>`.
- Output: `dist\NinamanDownloader-Setup.exe`. `build_installer.bat` is a double-click wrapper.
- WebView2 bootstrapper download: `https://go.microsoft.com/fwlink/p/?LinkId=2124703`.

### Installer behavior

- Inno Setup 6 script, per-user install (`PrivilegesRequired=lowest`), default directory `{localappdata}\Programs\Ninaman Downloader`.
- Installs `NinamanDownloader.exe`, `ffmpeg\bin\ffmpeg.exe`, `ffmpeg\bin\ffprobe.exe`, and `licenses\FFmpeg-LICENSE.txt`.
- Detects WebView2 Runtime through the known EdgeUpdate client registry keys. If absent, extracts the bundled bootstrapper with `ExtractTemporaryFile` and runs it silently from `PrepareToInstall`; on failure setup stops with a clear message and the WebView2 download link.
- Creates a Start Menu shortcut, an optional Desktop shortcut, an optional post-install launch, and the standard uninstaller.
- Uninstall removes installed files and shortcuts only; `%APPDATA%\Cadence` and downloads remain.

## Constraints

- Windows x64 installer and Windows clone setup only; existing macOS/Linux source instructions remain.
- FFmpeg is the Gyan.dev essentials release (GPLv3); the license is bundled in `vendor\ffmpeg\LICENSE` and installed with the app.
- The installer is unsigned, so SmartScreen may warn.
- The build environment must have internet access for FFmpeg, WebView2 bootstrapper, PyInstaller and Inno Setup.
- Existing 100 offline tests must keep passing in both system Python and `.venv`.

## Verification

- Offline unit tests: FFmpeg discovery precedence, ffprobe sibling preference, fetch/extract/checksum/idempotence with a fake zip.
- Live setup run on Windows; source app finds local FFmpeg with system FFmpeg removed from PATH.
- Full 100+ test suite passes in both environments.
- `dist\NinamanDownloader-Setup.exe` builds; silent install to a temp folder installs all files and the uninstaller.
- Installed app starts with FFmpeg removed from PATH; `/api/health` reports the installed `ffmpeg\bin\ffmpeg.exe`; closing the window exits cleanly.
- Silent uninstall removes the install folder while a test settings/downloads folder survives.
