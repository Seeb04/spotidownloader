# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for BoingBoing Downloader.

Build from the project root:
    python -m pip install pyinstaller
    pyinstaller BoingBoingDownloader.spec --noconfirm
"""

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

# Native window (pywebview + pythonnet) needs its DLLs and JavaScript assets.
wv_datas, wv_binaries, wv_hidden = collect_all("webview")
net_datas, net_binaries, net_hidden = collect_all("pythonnet")
clr_datas, clr_binaries, clr_hidden = collect_all("clr_loader")

# pykakasi (used by spotDL) needs its dictionary databases at runtime, and
# ytmusicapi needs its gettext locale files. spotDL's own templates are tiny
# and bundled for completeness. Metadata for yt-dlp and spotDL lets the app
# report versions correctly.
datas = (
    collect_data_files("cadence")
    + collect_data_files("pykakasi")
    + collect_data_files("ytmusicapi")
    + collect_data_files("spotdl")
    + copy_metadata("yt-dlp")
    + copy_metadata("spotdl")
    + wv_datas
    + net_datas
    + clr_datas
)
binaries = wv_binaries + net_binaries + clr_binaries

# spotDL and yt-dlp resolve many providers/extractors dynamically, so make
# sure their submodules are visible to the frozen application.
hiddenimports = (
    collect_submodules("spotdl")
    + collect_submodules("yt_dlp")
    + collect_submodules("bottle")
    + collect_submodules("proxy_tools")
    + wv_hidden
    + net_hidden
    + clr_hidden
)


a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "customtkinter", "playwright", "pytest"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="BoingBoingDownloader",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
