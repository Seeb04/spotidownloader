# Ninaman Downloader

A local desktop app that downloads audio and video from Spotify, YouTube, SoundCloud, Vimeo and the other sites yt-dlp supports. It opens in its own window, shows live progress for every download, and names every downloaded file with the prefix `NinamanInititated`.

The Windows installer is the only published build for now; the code is written to be portable and macOS/Linux packaging is planned. There is no online mode: downloads always run on your own machine.

## Download

Get the Windows installer from the landing page (deployed from `site/` on Vercel) or directly from the latest GitHub release:

- [NinamanDownloader-Setup-WithWebView2.exe](https://github.com/Seeb04/spotidownloader/releases/latest/download/NinamanDownloader-Setup-WithWebView2.exe) (includes the WebView2 runtime)

![Ninaman Downloader main window](docs/screenshots/home.jpg)

| Link preview | Download in progress |
| --- | --- |
| ![Preview](docs/screenshots/preview.jpg) | ![Progress](docs/screenshots/progress.jpg) |

## Requirements

- Python 3.11 or newer.
- `yt-dlp`, `spotDL` and `pywebview` (installed from `requirements.txt`).
- **FFmpeg and ffprobe**, used for merging, converting and tagging.
  - Windows: `setup.bat` downloads them into `vendor\ffmpeg\` automatically (see below). `winget install Gyan.FFmpeg` also works if you prefer a system install.
  - macOS: `brew install ffmpeg`
  - Linux: install `ffmpeg` from your package manager.
- On Windows, the Microsoft Edge WebView2 Runtime (already present on Windows 11 and current Windows 10). The **WithWebView2** installer checks for it and installs it from the bundled offline runtime installer if it is missing; the **WithoutWebView2** installer requires it to already be present.

## Run it

### Windows clone setup

Run `setup.bat` from the repository root. It creates `.venv`, installs the runtime requirements, downloads `ffmpeg.exe`, `ffprobe.exe` and their license to `vendor\ffmpeg\`, and downloads the QuickJS JavaScript runtime to `vendor\quickjs\qjs.exe`. Re-running it is safe. No administrator rights or PATH edits are needed. Then run `.venv\Scripts\python.exe app.py`.

For other systems, install FFmpeg with your package manager as listed under Requirements.

With the project `.venv` ready (Python 3.11 with `yt-dlp`, `spotDL`, `pywebview` and all dependencies installed):

```powershell
.venv\Scripts\python.exe app.py
```

Or use your normal Python after installing the requirements:

```powershell
python -m pip install -r requirements.txt
python app.py
```

`app.py` opens a native window titled **Ninaman Downloader**. It does not open a browser tab. Closing the window cancels any running download, stops the local background server and exits the app.

Optional arguments:

```powershell
python app.py --version
python app.py --port 8765      # pin the internal local port
python app.py --verbose        # print internal request logs
```

## Using the app

1. Paste a link or click **Paste** to read the clipboard. Press **Inspect** (or Enter). The **Supported sites** dropdown in the Link panel lists popular supported services; yt-dlp covers thousands more.
2. For non-Spotify links choose **Audio** or **Video**. Spotify links are audio only.
3. Choose an audio format (`MP3`, `M4A`, `FLAC`, `WAV`, `Opus`, `OGG`) or a video quality (`Best available` down to `360p`).
4. Check the destination folder, or click **Browse…** to pick one in the native Explorer-style folder window. When the chosen folder differs from the default, a prompt asks whether to use it for **This download only** or **Make default**. Tick **Remember my choice** to reuse that decision without being asked again; **Ask each time** in the Output folder row resets the prompt, and **Reset settings** restores the default folder and prompt. The **Output folder** row under the header always shows the saved default, with **Change folder** to pick a new default directly and **Open folder** to open it in Explorer; one-time folders are tagged **This download only** under **Save to**.
5. Click **Download**. The Download panel shows the stage, percentage, speed, time left and, for playlists, the state of each track.
6. When it finishes, click **Open folder** to reveal the saved file. Failed or cancelled jobs can be retried or dismissed. Open **Log** on any job card to use **Copy log** or **Save to file**; saved logs are written to the `logs` folder beside the app config (`%APPDATA%\Cadence\logs` on Windows, `~/.config/cadence/logs` elsewhere).

### Batch downloads

The **+** button under the Link box opens a menu with **Batch download**. Choosing it switches the workspace into batch mode: the current link becomes **Link 1**, and an empty **Link 2** slot is added below it.

- Each slot has its own link box, **Inspect** button, preview, and Audio/Video, format and quality controls. Paste a link and click **Inspect** in every slot you want to use.
- **Add link** (the plus button at the bottom) adds another slot, up to five in total. Every added slot has a minus button to remove it. When there are five slots, the plus button is disabled and shows **5 of 5**.
- Empty slots are ignored. A non-empty slot must be inspected before the batch can start. Two slots with the same link are rejected before anything starts.
- **Change folder** sets the shared destination for the batch using the same prompt (**This batch only** or **Make default**). The batch header shows the folder and tags one-time choices **This batch only**; the saved default stays unchanged unless **Make default** is chosen.
- **Download all (N)** starts every inspected, non-empty slot at the same time, up to five concurrent downloads. While they run, slot controls are locked, each slot shows a compact status (`Queued`, percentage, `Complete`, `Failed`, `Canceled`), and the Download panel shows one card per job with its own stages, progress, track list, error, log, **Cancel download**, **Open folder**, **Try again** and **Dismiss** actions.
- Cancelling one job leaves the others running. **Exit batch** returns to the single-link view once no batch download is still active; finished cards can also be dismissed one at a time.

### File naming

Every downloaded media file begins with `NinamanInititated`:

- YouTube and other yt-dlp sources: `NinamanInititated - <title>.<ext>`
- Spotify tracks and playlists: `NinamanInititated - <artists> - <title>.<ext>`

The prefix is applied in the download engine's output template, so it covers single tracks, videos and playlists.

### Metadata and cover art

Metadata is embedded into every downloaded file where the container supports it:

- **YouTube and other yt-dlp sources:** title, artist/uploader, album, date, genre and other available fields are written into MP3, M4A, FLAC, OGG, Opus, WAV and MP4 files. Cover art is embedded in MP3, M4A, FLAC, OGG, Opus and MP4. WAV gets ID3 text tags (title, artist, date and so on).
- **Spotify:** title, artists, album, release date, track/disc numbers, genre and cover art are written into MP3, M4A, FLAC, OGG, Opus and WAV where supported. Because Spotify's embed page does not include each track's album name or per-track album art in playlists, Ninaman Downloader looks those up in the public iTunes Search API and embeds the resulting artwork itself. If iTunes is unavailable, it falls back to the Spotify embed metadata and cover where reachable.
- The cover image is embedded after conversion with mutagen, so it is separate from the audio source. Existing Spotify files are reused instead of downloaded again, and their cover art is still embedded or refreshed.

### Stages

| Source | Stages | What happens |
| --- | --- | --- |
| yt-dlp single item | Fetch → Download → Decode → Finish | Resolve formats, download video/audio, merge or convert with FFmpeg, tag, save. |
| yt-dlp playlist | Fetch → Download → Finish | Each item moves through downloading, decoding and saving in the track list. |
| Spotify track | Fetch → Match → Download → Decode → Finish | Read the Spotify embed page, pick the best YouTube match, download, convert, tag. |
| Spotify album / playlist / artist | Fetch → Match → Download → Finish | Match all tracks first, then download and save them one at a time. |

While FFmpeg runs without byte counts, the bar shows a striped purple animation. Failed steps keep the raw error under **Technical detail** and in the **Log**.

## Errors and limits

- Missing FFmpeg, private/age-restricted/region-blocked/removed media, network failures, rate limits, disk-full, locked files and unwritable folders each produce a plain title, an explanation and a suggested fix.
- Spotify audio is matched from YouTube, preferring the artist's official channel or auto-generated Topic audio, then scoring title similarity, duration and popularity.
- If Spotify's image CDN is unavailable, the preview uses a plain initials tile. Downloads still try the iTunes Search API for album names and cover art; if neither artwork source can be reached, the file is saved with its text tags and without embedded art.
- Single mode runs one download at a time. Batch mode runs up to five downloads at once; a sixth job is rejected until one finishes or is cancelled. Identical links inside one batch are rejected before any job starts.
- Private, age-restricted, members-only and DRM-protected media are not supported. Only download content you have the right to save.

## Landing page and releases

`site/` is a static landing page served by Vercel; `vercel.json` sets the output directory to `site` and adds security headers. There is no build step for it.

The Windows button points at the latest GitHub release asset named `NinamanDownloader-Setup-WithWebView2.exe`, so a new release updates the download link without touching the page.

1. Build the installer with `build_installer.bat`.
2. Create a GitHub release and attach `dist\NinamanDownloader-Setup-WithWebView2.exe` with that exact file name.
3. Push to `main`; Vercel redeploys the landing page.

## Development

```text
app.py                     Launcher (python app.py)
cadence/
  desktop.py               pywebview native window, server thread and shutdown lifecycle
  cli.py                   Arguments and startup errors
  server.py                Local loopback HTTP server (127.0.0.1 only), API and static assets
  jobs.py                  Job lifecycle, thread-safe state, progress context, history
  downloader.py            yt-dlp and spotDL engines, inspection, filename prefix, cleanup
  metadata.py              iTunes metadata enrichment and mutagen cover/tag embedding
  spotify.py               Spotify embed reader and spotDL Song builder
  system.py                Native Explorer-style folder picker and reveal in Explorer/Finder
  config.py                Destination folder, prompt choice and recent history
  errors.py                AppError and friendly error classification
  utils.py                 URL normalisation, source detection, formatting
  web/
    index.html             Window markup
    styles.css             Neutral dark theme with purple accent
    app.js                 Frontend state, polling, rendering, keyboard support
    favicon.svg
site/                      Landing page deployed to Vercel
vercel.json                Vercel static config (serves site/)
tests/                     Offline tests
docs/screenshots/          Screenshots used in this README and the landing page
setup.bat                  Windows clone setup wrapper
build_installer.bat        Windows installer build wrapper
scripts/
  setup.ps1                Creates .venv, installs requirements, fetches FFmpeg and QuickJS
  setup_helpers.ps1        Finds a suitable Python 3.11+ interpreter
  fetch_ffmpeg.py          Downloads and verifies FFmpeg into vendor/ffmpeg
  fetch_quickjs.py         Downloads and verifies QuickJS into vendor/quickjs
  build_installer.ps1      Builds the app and compiles the installer
  build_helpers.ps1        Validates and downloads the offline WebView2 runtime installer
installer/
  NinamanDownloader.iss    Inno Setup script for the Windows installer
licenses/
  QuickJS-LICENSE.txt      MIT license for the bundled QuickJS runtime
NinamanDownloader.spec     PyInstaller spec (builds dist/NinamanDownloader.exe)
pyproject.toml             Dependencies and console script
requirements.txt           Runtime dependencies
```

`vendor\ffmpeg\`, `vendor\quickjs\` and `vendor\webview2\` are generated locally by setup and the installer build; they are not committed.

Settings and history, including the default folder and folder prompt choice, are stored in `%APPDATA%\Cadence\config.json` on Windows and `~/.config/cadence/config.json` elsewhere. The internal package name and config folder remain `cadence`/`Cadence` so existing settings continue to work. Set `CADENCE_CONFIG_DIR` and `CADENCE_OUTPUT_DIR` to override them.

## Tests

The offline suite uses only the standard library and needs no internet connection:

```powershell
python -m unittest discover -s tests -t .
.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

The 135 tests cover URL validation, error classification, Spotify embed parsing, job lifecycle and cancellation, five-job concurrency limits, batch validation and cancellation behavior, yt-dlp hooks (including QuickJS runtime wiring), official-source matching, filename prefixing, metadata enrichment and cover-art embedding, FFmpeg and QuickJS discovery, the FFmpeg/QuickJS fetch helpers, Windows setup/build helper checks, installer script contract checks, the local HTTP API (including log export and folder-prompt settings), native window lifecycle with a fake webview module, Windows folder-picker script checks, CLI behavior, and UI/palette/copy contract checks.

Live checks performed for this release:

- YouTube audio (MP3, OGG, WAV) and video (MP4) downloads, verifying embedded tags and cover art.
- Spotify track downloads to MP3, M4A, FLAC, OGG, Opus and WAV, verifying album/date/track/genre tags and embedded cover art.
- A mixed batch with a YouTube video, YouTube audio and a Spotify track running together, verifying concurrent progress, the filename prefix, tags and cover art for all three files.
- Two Spotify tracks downloaded together in one batch, each with its own progress, filename, album tags and embedded cover art.
- A live browser run through the batch UI downloaded a YouTube audio track and a Spotify track together, showing both job cards, updating **Recent downloads**, and restoring the original single-link preview after **Exit batch**.
- Multi-track Spotify cancellation and 182-item YouTube playlist cancellation with temporary-file cleanup.
- Real desktop window launch from `.venv`, native window close and clean exit with the internal port released.
- Playwright checks at desktop, tablet and mobile widths, including single-link error, destination, cancel, retry and dismiss flows, plus batch slots, duplicate rejection, five concurrent job cards, per-job cancel and retry, reload resume, and exit back to single mode.
- Windows clone setup with `setup.bat`: created/updated `.venv`, downloaded and checksum-verified FFmpeg 9.1 essentials, skipped FFmpeg on a second run, and `find_ffmpeg()` / `find_ffprobe()` returned `vendor\ffmpeg\bin\...` with FFmpeg removed from `PATH`.
- Installer builds with PyInstaller 6.22 and Inno Setup 6.7: both `NinamanDownloader-Setup-WithWebView2.exe` and `NinamanDownloader-Setup-WithoutWebView2.exe` were silently installed, the installed app launched with FFmpeg removed from `PATH` (health reported the installed `ffmpeg\bin` paths and `all_ready: true`), the window closed cleanly, and silent uninstall removed the install folder while leaving test settings and downloads untouched.
- Installed app download check with Deno and FFmpeg removed from `PATH`: after bundling QuickJS, the Spotify track that had intermittently failed (`4nFNJmjfgBF7jwv2oBC45b`, FLAC) completed 3 out of 3 runs using the bundled `js\qjs.exe`.
- Installer check: both variants install an **Uninstall Ninaman Downloader** shortcut in the app folder and Start Menu group; uninstalling through it removes the app, shortcuts and install folder while keeping test settings. Single-job log copy and log file export were verified via Playwright and the installed app API.
- Playwright destination checks: single and batch prompts, **This download only** / **This batch only** leaving the default unchanged, **Make default**, remembered once/default choices surviving reload, **Ask each time**, **Reset settings**, Cancel/Escape, typed path + Enter, starting a download with the prompt open, and desktop/tablet/mobile layouts with no horizontal overflow or JS errors.
- Windows folder picker check: the native Explorer-style dialog opened at the current folder with the custom title and **Select folder** button; cancelling left settings unchanged, and the picker script behavior is covered by unit tests.
- Playwright header checks: **Change folder** updates the saved default directly without prompting, preserves one-time **Save to** selections and remembered choices, follows into batch mode, handles picker cancel, and keeps the Output folder row inside the viewport at desktop, tablet and mobile widths.

## Packaging

The PyInstaller spec bundles the web assets, yt-dlp, spotDL, pykakasi dictionaries, ytmusicapi locales, pywebview, pythonnet, clr_loader and the WebView2 loader DLLs.

### Build the Windows installer

Run `build_installer.bat` from the repository root (or `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_installer.ps1`). It:

1. Runs `scripts\setup.ps1` and installs PyInstaller into `.venv`, so the build uses the project’s tested virtual environment.
2. Downloads Microsoft’s WebView2 Evergreen Standalone Installer (x64, full offline installer) to `vendor\webview2\MicrosoftEdgeWebView2RuntimeInstallerX64.exe` if it is missing.
3. Finds Inno Setup 6, installing `JRSoftware.InnoSetup` through `winget` if it is not already present. Inno Setup can also be installed manually from https://jrsoftware.org/isdl.php.
4. Builds `dist\NinamanDownloader.exe` and compiles `installer\NinamanDownloader.iss` twice, producing two installers:
   - **`dist\NinamanDownloader-Setup-WithWebView2.exe`** — includes the offline WebView2 Runtime installer.
   - **`dist\NinamanDownloader-Setup-WithoutWebView2.exe`** — smaller; does not bundle any WebView2 installer.

The build needs internet access for PyInstaller, the WebView2 standalone installer, Inno Setup (when missing), and the FFmpeg download on a first run. Build outputs (`build/`, `dist/`) and downloaded vendor folders are ignored by Git.

The installers:

- Install per-user to `%LOCALAPPDATA%\Programs\Ninaman Downloader`; no admin rights are required.
- Install the app, `ffmpeg\bin\ffmpeg.exe`, `ffmpeg\bin\ffprobe.exe`, `js\qjs.exe`, `licenses\FFmpeg-LICENSE.txt`, `licenses\QuickJS-LICENSE.txt`, Start Menu shortcuts (including **Uninstall Ninaman Downloader**), an optional Desktop shortcut, an uninstaller, and an **Uninstall Ninaman Downloader** shortcut inside the installation folder.
- Check the WebView2 Runtime registry entries. The **WithWebView2** installer runs the bundled offline runtime installer silently only when the runtime is missing; the client install does not download WebView2 from the internet. The bundled runtime version is a snapshot taken when the installer was built. If that installer fails, setup stops with a clear message and the WebView2 download link.
- The **WithoutWebView2** installer does not include a WebView2 installer. If the runtime is missing it stops with a clear message and the WebView2 download link.
- Offers to launch the app after installation.
- Uninstalling removes installed files and shortcuts only. Settings in `%APPDATA%\Cadence` and downloaded media are left alone.

FFmpeg is the Gyan.dev release essentials build (FFmpeg 9.1 at the time of writing) under GPLv3. Its license is kept at `vendor\ffmpeg\LICENSE` and installed as `licenses\FFmpeg-LICENSE.txt`. QuickJS-NG is bundled so yt-dlp can solve YouTube JavaScript challenges without requiring Deno on the client; its MIT license is at `licenses\QuickJS-LICENSE.txt`. The installer is unsigned, so Windows SmartScreen may show a warning when it is run.

To build only the standalone app executable:

```powershell
.venv\Scripts\python.exe -m PyInstaller NinamanDownloader.spec --noconfirm --clean
```

Either way, use the window close button to exit the packaged app; closing cancels any running download. The app finds FFmpeg beside the executable first (`ffmpeg\bin\ffmpeg.exe` when installed) and falls back to `vendor\ffmpeg\bin` in a source clone before checking `PATH`. QuickJS is found at `js\qjs.exe` when installed and `vendor\quickjs\qjs.exe` in a source clone.
