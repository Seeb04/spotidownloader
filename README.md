# BoingBoing Downloader

A local desktop app that downloads audio and video from Spotify, YouTube, SoundCloud, Vimeo and the thousands of other sites yt-dlp supports. Everything runs on your PC: no account, no sign-in, and nothing is uploaded anywhere.

## Download (Windows)

- [Latest release](https://github.com/Seeb04/spotidownloader/releases/latest)
- [BoingBoingDownloader-Setup-WithWebView2.exe](https://github.com/Seeb04/spotidownloader/releases/latest/download/BoingBoingDownloader-Setup-WithWebView2.exe) (includes the WebView2 runtime)

Works on Windows 10 and 11. The installer includes everything the app needs; install it and open **BoingBoing Downloader** from the Start Menu. macOS and Linux builds aren't published yet.

## What it does

- Paste a Spotify, YouTube or other supported link, preview it, then download it.
- Audio (MP3, M4A, FLAC, WAV, Opus, OGG) or video (MP4, best quality down to 360p).
- Spotify tracks, albums, playlists and artist top tracks.
- Batch mode: up to five links at once, each with its own progress, log and cancel button.
- Live stage progress, per-job logs (copy or save them), and recent downloads.
- Downloads go to your Downloads folder by default. You can pick another folder, use it once, or make it the default.
- Every saved file starts with `BoingBoingInititated`.

## Good to know

- Private, age-restricted, members-only and DRM-protected media aren't supported.
- Only download content you have the right to save.
- When something fails, the app shows a plain explanation and a suggested fix.
- Settings and history are stored in `%APPDATA%\Cadence` on Windows. The folder keeps its old name so existing settings keep working.
