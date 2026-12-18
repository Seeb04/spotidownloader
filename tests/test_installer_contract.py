import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class InstallerContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.iss = (ROOT / "installer" / "BoingBoingDownloader.iss").read_text(encoding="utf-8")
        cls.build = (ROOT / "scripts" / "build_installer.ps1").read_text(encoding="utf-8")
        cls.bat = (ROOT / "build_installer.bat").read_text(encoding="utf-8")

    def test_installer_script_has_required_install_layout(self):
        for token in [
            "PrivilegesRequired=lowest",
            "DefaultDirName={localappdata}\\Programs\\BoingBoing Downloader",
            "OutputBaseFilename={#SetupName}",
            "BoingBoingDownloader-Setup-WithWebView2",
            "BoingBoingDownloader-Setup-WithoutWebView2",
            "#ifdef WithWebView2",
            "BoingBoingDownloader.exe",
            "ffmpeg\\bin",
            "ffprobe.exe",
            "FFmpeg-LICENSE.txt",
            "qjs.exe",
            "QuickJS-LICENSE.txt",
            "MicrosoftEdgeWebView2RuntimeInstallerX64.exe",
            "PrepareToInstall",
            "/silent /install",
            "developer.microsoft.com/microsoft-edge/webview2",
            'Name: "{app}\\Uninstall {#AppName}"',
            "{uninstallexe}",
        ]:
            with self.subTest(token=token):
                self.assertIn(token, self.iss)

    def test_build_pipeline_references_required_tools_and_outputs(self):
        for token in [
            "JRSoftware.InnoSetup",
            "PyInstaller",
            "/DAppVersion=",
            "/DWithWebView2",
            "MicrosoftEdgeWebView2RuntimeInstallerX64.exe",
            "BoingBoingDownloader-Setup-WithWebView2.exe",
            "BoingBoingDownloader-Setup-WithoutWebView2.exe",
        ]:
            with self.subTest(token=token):
                self.assertIn(token, self.build)
        self.assertIn("scripts\\build_installer.ps1", self.bat)
