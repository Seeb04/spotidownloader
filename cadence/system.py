"""Native desktop helpers: folder picker, reveal in file manager, browser."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .errors import AppError


def _no_window_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _powershell_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _pick_folder_windows(initial: str | None) -> str | None:
    import shutil

    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        return _pick_folder_tk(initial)
    initial_path = initial or ""
    script = f"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = 'Choose where Ninaman Downloader saves downloads'
$dialog.ShowNewFolderButton = $true
if (Test-Path -LiteralPath {_powershell_quote(initial_path)}) {{
    $dialog.SelectedPath = (Resolve-Path -LiteralPath {_powershell_quote(initial_path)}).Path
}}
$owner = New-Object System.Windows.Forms.Form
$owner.Text = 'Ninaman Downloader'
$owner.TopMost = $true
$owner.StartPosition = 'CenterScreen'
$owner.ShowInTaskbar = $false
$owner.FormBorderStyle = 'None'
$owner.Size = New-Object System.Drawing.Size(1, 1)
$owner.Opacity = 0
$owner.Show()
$owner.Activate()
$result = $dialog.ShowDialog($owner)
$owner.Close()
if ($result -eq [System.Windows.Forms.DialogResult]::OK) {{
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    Write-Output $dialog.SelectedPath
}}
"""
    try:
        completed = subprocess.run(
            [powershell, "-NoProfile", "-STA", "-Command", script],
            capture_output=True,
            timeout=600,
            creationflags=_no_window_flags(),
        )
    except Exception as exc:
        raise AppError(
            "FOLDER_PICKER_FAILED",
            "Couldn't open the folder picker",
            "Windows didn't open the folder picker.",
            "Type or paste a folder path into the destination field instead.",
            detail=str(exc),
            status=500,
        ) from exc
    raw = completed.stdout or b""
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        err = (completed.stderr or b"").decode("utf-8", errors="replace").strip()
        # An empty output on a zero exit code means the dialog was dismissed.
        if completed.returncode == 0 and not err:
            return None
        if completed.returncode != 0:
            raise AppError(
                "FOLDER_PICKER_FAILED",
                "Couldn't open the folder picker",
                "Windows didn't open the folder picker.",
                "Type or paste a folder path into the destination field instead.",
                detail=err[:500] or f"Exit code {completed.returncode}",
                status=500,
            )
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else None


def _pick_folder_tk(initial: str | None) -> str | None:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        try:
            selected = filedialog.askdirectory(initialdir=initial or str(Path.home()), title="Choose where Ninaman Downloader saves downloads", mustexist=False)
        finally:
            root.destroy()
        return selected or None
    except Exception as exc:
        raise AppError(
            "FOLDER_PICKER_FAILED",
            "Couldn't open the folder picker",
            "This system didn't let Ninaman Downloader open a folder picker window.",
            "Type or paste a folder path into the destination field instead.",
            detail=str(exc),
            status=500,
        ) from exc


def pick_folder(initial: str | None = None) -> str | None:
    if os.name == "nt":
        return _pick_folder_windows(initial)
    return _pick_folder_tk(initial)


def _reveal_windows(target: Path) -> None:
    if target.is_file():
        # explorer's /select, switch expects the path as its own argument.
        subprocess.Popen(["explorer", "/select,", str(target)], creationflags=0)
    else:
        os.startfile(str(target))  # type: ignore[attr-defined]


def reveal_in_folder(file_path: str | None = None, folder: str | None = None) -> None:
    """Open a folder, or reveal a file inside Explorer/Finder."""

    target: Path | None = None
    folder_path: Path | None = None

    if file_path:
        candidate = Path(file_path)
        if candidate.exists():
            target = candidate
        elif candidate.parent.exists():
            folder_path = candidate.parent
    if target is None and folder:
        candidate = Path(folder)
        if candidate.exists():
            if candidate.is_file():
                target = candidate
            else:
                folder_path = candidate

    if target is None and folder_path is None:
        raise AppError(
            "FOLDER_NOT_FOUND",
            "That folder isn't there anymore",
            "The destination folder may have been moved, renamed or deleted.",
            "Choose a destination folder again, or start a new download.",
            status=404,
        )

    try:
        if os.name == "nt":
            if target is not None:
                _reveal_windows(target)
            else:
                assert folder_path is not None
                os.startfile(str(folder_path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            if target is not None:
                subprocess.Popen(["open", "-R", str(target)])
            else:
                assert folder_path is not None
                subprocess.Popen(["open", str(folder_path)])
        else:
            destination = target.parent if target is not None and target.is_file() else (target or folder_path)
            subprocess.Popen(["xdg-open", str(destination)])
    except Exception as exc:
        raise AppError(
            "OPEN_FOLDER_FAILED",
            "Couldn't open the folder",
            "The file manager didn't open.",
            "Open the folder shown in the destination field yourself.",
            detail=str(exc),
            status=500,
        ) from exc
