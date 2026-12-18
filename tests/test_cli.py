import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from cadence import __version__
from cadence.cli import build_parser, main
from cadence.errors import AppError


class CliTests(unittest.TestCase):
    def test_default_launches_desktop_with_default_options(self):
        with mock.patch("cadence.cli.run_desktop", return_value=0) as launched:
            self.assertEqual(main([]), 0)
        launched.assert_called_once_with(port=0, verbose=False)

    def test_port_and_verbose_are_forwarded(self):
        with mock.patch("cadence.cli.run_desktop", return_value=0) as launched:
            self.assertEqual(main(["--port", "8765", "--verbose"]), 0)
        launched.assert_called_once_with(port=8765, verbose=True)

    def test_browser_flag_is_gone(self):
        with redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as ctx:
                build_parser().parse_args(["--no-browser"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("unrecognized arguments", err.getvalue())

    def test_version_prints_version(self):
        with redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as ctx:
                main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn(__version__, out.getvalue())
        self.assertIn("BoingBoing Downloader", out.getvalue())

    def test_startup_error_is_reported_and_returns_nonzero(self):
        with mock.patch("cadence.cli.run_desktop", side_effect=AppError("DESKTOP_UNAVAILABLE", "No window", "Couldn't open it.", "Install WebView2.", status=503)):
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main([]), 1)
        text = err.getvalue()
        self.assertIn("BoingBoing Downloader couldn't start: Couldn't open it.", text)
        self.assertIn("Install WebView2.", text)

    def test_help_mentions_desktop_app_not_browser(self):
        with redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit):
                main(["--help"])
        text = out.getvalue()
        self.assertIn("BoingBoing Downloader", text)
        self.assertNotIn("browser", text.lower())


if __name__ == "__main__":
    unittest.main()
