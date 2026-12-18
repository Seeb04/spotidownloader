import unittest
from unittest import mock

from cadence import system
from cadence.errors import AppError


class WindowsFolderPickerTests(unittest.TestCase):
    def test_picker_script_uses_modern_folder_dialog_and_quotes_initial_path(self):
        script = system._windows_folder_picker_script(r"C:\Users\O'Brien\Music")
        self.assertIn("IFileOpenDialog", script)
        self.assertIn("FOS_PICKFOLDERS", script)
        self.assertIn("Select folder", script)
        self.assertIn(r"C:\Users\O''Brien\Music", script)

    def test_pick_folder_returns_selected_path(self):
        completed = mock.Mock(returncode=0, stdout="C:\\Music\\Déjà\r\n".encode("utf-8"), stderr=b"")
        with mock.patch("shutil.which", return_value=r"C:\Windows\powershell.exe"), mock.patch(
            "cadence.system.subprocess.run", return_value=completed
        ) as run:
            result = system._pick_folder_windows(r"C:\Music")
        self.assertEqual(result, "C:\\Music\\Déjà")
        args = run.call_args.args[0]
        self.assertEqual(args[0], r"C:\Windows\powershell.exe")
        self.assertIn("-STA", args)
        self.assertEqual(run.call_args.kwargs["timeout"], 600)

    def test_pick_folder_cancel_returns_none(self):
        completed = mock.Mock(returncode=0, stdout=b"", stderr=b"")
        with mock.patch("shutil.which", return_value="powershell.exe"), mock.patch(
            "cadence.system.subprocess.run", return_value=completed
        ):
            self.assertIsNone(system._pick_folder_windows("C:\\Music"))

    def test_pick_folder_error_surfaces_failure(self):
        completed = mock.Mock(returncode=1, stdout=b"", stderr=b"Cannot bind argument")
        with mock.patch("shutil.which", return_value="powershell.exe"), mock.patch(
            "cadence.system.subprocess.run", return_value=completed
        ):
            with self.assertRaises(AppError) as ctx:
                system._pick_folder_windows("C:\\Music")
        self.assertEqual(ctx.exception.code, "FOLDER_PICKER_FAILED")
        self.assertIn("Cannot bind argument", ctx.exception.detail)


if __name__ == "__main__":
    unittest.main()
