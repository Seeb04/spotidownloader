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


_WINDOWS_FOLDER_PICKER_CSHARP = r"""
using System;
using System.Runtime.InteropServices;

public static class BoingBoingFolderPicker
{
    private const uint FOS_NOCHANGEDIR = 0x00000008;
    private const uint FOS_PICKFOLDERS = 0x00000020;
    private const uint FOS_FORCEFILESYSTEM = 0x00000040;
    private const uint FOS_PATHMUSTEXIST = 0x00000800;
    private const uint SIGDN_FILESYSPATH = 0x80058000;
    private const int ERROR_CANCELLED = unchecked((int)0x800704C7);

    [ComImport]
    [Guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")]
    private class FileOpenDialog
    {
    }

    [ComImport]
    [Guid("D57C7288-D4AD-4768-BE02-9D969532D960")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IFileOpenDialog
    {
        [PreserveSig]
        int Show(IntPtr parent);
        void SetFileTypes(uint cFileTypes, IntPtr rgFilterSpec);
        void SetFileTypeIndex(uint iFileType);
        void GetFileTypeIndex(out uint piFileType);
        void Advise(IntPtr pfde, out uint pdwCookie);
        void Unadvise(uint dwCookie);
        void SetOptions(uint fos);
        void GetOptions(out uint pfos);
        void SetDefaultFolder(IShellItem psi);
        void SetFolder(IShellItem psi);
        void GetFolder(out IShellItem ppsi);
        void GetCurrentSelection(out IShellItem ppsi);
        void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string pszName);
        void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string pszName);
        void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string pszTitle);
        void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string pszText);
        void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string pszLabel);
        void GetResult(out IShellItem ppsi);
        void AddPlace(IShellItem psi, int fdap);
        void SetDefaultExtension([MarshalAs(UnmanagedType.LPWStr)] string pszDefaultExtension);
        void Close(int hr);
        void SetClientGuid(ref Guid guid);
        void ClearClientData();
        void SetFilter(IntPtr pFilter);
        void GetResults(out IntPtr ppenum);
        void GetSelectedItems(out IntPtr ppsai);
    }

    [ComImport]
    [Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IShellItem
    {
        void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
        void GetParent(out IShellItem ppsi);
        void GetDisplayName(uint sigdnName, out IntPtr ppszName);
        void GetAttributes(uint sfgaoMask, out uint psfgaoAttribs);
        void Compare(IShellItem psi, uint hint, out int piOrder);
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    private static extern void SHCreateItemFromParsingName(
        [MarshalAs(UnmanagedType.LPWStr)] string pszPath,
        IntPtr pbc,
        [MarshalAs(UnmanagedType.LPStruct)] Guid riid,
        [MarshalAs(UnmanagedType.Interface)] out IShellItem ppv);

    public static string Pick(IntPtr owner, string title, string initialPath)
    {
        IFileOpenDialog dialog = (IFileOpenDialog)new FileOpenDialog();
        IShellItem result = null;
        try
        {
            uint options;
            dialog.GetOptions(out options);
            options |= FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST | FOS_NOCHANGEDIR;
            dialog.SetOptions(options);
            dialog.SetTitle(title);
            dialog.SetOkButtonLabel("Select folder");

            if (!string.IsNullOrWhiteSpace(initialPath) && System.IO.Directory.Exists(initialPath))
            {
                IShellItem folder = null;
                try
                {
                    Guid shellItemIid = new Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE");
                    SHCreateItemFromParsingName(initialPath, IntPtr.Zero, shellItemIid, out folder);
                    if (folder != null)
                    {
                        dialog.SetFolder(folder);
                    }
                }
                catch
                {
                    // An unavailable starting folder should not stop the picker from opening.
                }
                finally
                {
                    if (folder != null)
                    {
                        Marshal.ReleaseComObject(folder);
                    }
                }
            }

            int hr = dialog.Show(owner);
            if (hr == ERROR_CANCELLED)
            {
                return null;
            }
            if (hr != 0)
            {
                Marshal.ThrowExceptionForHR(hr);
            }
            dialog.GetResult(out result);
            IntPtr buffer;
            result.GetDisplayName(SIGDN_FILESYSPATH, out buffer);
            try
            {
                return Marshal.PtrToStringUni(buffer);
            }
            finally
            {
                Marshal.FreeCoTaskMem(buffer);
            }
        }
        finally
        {
            if (result != null)
            {
                Marshal.ReleaseComObject(result);
            }
            Marshal.ReleaseComObject(dialog);
        }
    }
}
"""


def _windows_folder_picker_script(initial_path: str) -> str:
    initial = _powershell_quote(initial_path or "")
    return (
        "Add-Type -AssemblyName System.Windows.Forms\n"
        "Add-Type -AssemblyName System.Drawing\n"
        "Add-Type -TypeDefinition @'\n"
        + _WINDOWS_FOLDER_PICKER_CSHARP
        + "\n'@\n"
        "$owner = New-Object System.Windows.Forms.Form\n"
        "$owner.Text = 'BoingBoing Downloader'\n"
        "$owner.TopMost = $true\n"
        "$owner.StartPosition = 'CenterScreen'\n"
        "$owner.ShowInTaskbar = $false\n"
        "$owner.FormBorderStyle = 'None'\n"
        "$owner.Size = New-Object System.Drawing.Size(1, 1)\n"
        "$owner.Opacity = 0\n"
        "$owner.Show()\n"
        "$owner.Activate()\n"
        "try {\n"
        "    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
        "    $result = [BoingBoingFolderPicker]::Pick($owner.Handle, 'Choose where BoingBoing Downloader saves downloads', "
        + initial
        + ")\n"
        "    if (-not [string]::IsNullOrEmpty($result)) { Write-Output $result }\n"
        "} finally {\n"
        "    $owner.Close()\n"
        "}\n"
    )


def _pick_folder_windows(initial: str | None) -> str | None:
    import shutil

    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        return _pick_folder_tk(initial)
    script = _windows_folder_picker_script(initial or "")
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
            selected = filedialog.askdirectory(initialdir=initial or str(Path.home()), title="Choose where BoingBoing Downloader saves downloads", mustexist=False)
        finally:
            root.destroy()
        return selected or None
    except Exception as exc:
        raise AppError(
            "FOLDER_PICKER_FAILED",
            "Couldn't open the folder picker",
            "This system didn't let BoingBoing Downloader open a folder picker window.",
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
