import errno
import socket
import unittest

from cadence.errors import AppError, DownloadCancelled, classify_exception


class ErrorClassificationTests(unittest.TestCase):
    def assertCode(self, exc, code, context="download"):
        payload = classify_exception(exc, context=context)
        self.assertEqual(payload["code"], code, payload)
        self.assertTrue(payload["title"])
        self.assertTrue(payload["message"])
        self.assertTrue(payload.get("hint"), payload)
        return payload

    def test_app_error_passes_through(self):
        exc = AppError("CUSTOM", "A title", "A message", "A hint", "detail", status=418)
        self.assertEqual(classify_exception(exc)["code"], "CUSTOM")

    def test_disk_full(self):
        exc = OSError(errno.ENOSPC, "No space left on device")
        payload = self.assertCode(exc, "DISK_FULL")
        self.assertIn("space", payload["title"].lower())

    def test_permission_and_file_in_use(self):
        self.assertCode(PermissionError("Access is denied"), "PERMISSION_DENIED")
        self.assertCode("ERROR: unable to rename file: [WinError 32] The process cannot access the file because it is being used by another process", "FILE_IN_USE")

    def test_ffmpeg_missing_and_conversion_failure(self):
        self.assertCode("ffmpeg is not installed", "FFMPEG_MISSING")
        self.assertCode("ERROR: FFmpeg failed to convert the file", "CONVERSION_FAILED")

    def test_sign_in_private_and_geo(self):
        self.assertCode("ERROR: Sign in to confirm your age. This video may be inappropriate for some users.", "SIGN_IN_REQUIRED")
        self.assertCode("ERROR: Private video. Sign in if you've been granted access to this video", "PRIVATE_CONTENT")
        self.assertCode("ERROR: The uploader has not made this video available in your country", "GEO_BLOCKED")
        self.assertCode("ERROR: Unable to download webpage: HTTP Error 403: Forbidden", "ACCESS_DENIED")

    def test_rate_limited_and_unavailable(self):
        self.assertCode("ERROR: Unable to download webpage: HTTP Error 429: Too Many Requests", "RATE_LIMITED")
        self.assertCode("ERROR: Video unavailable. This video has been removed by the uploader", "UNAVAILABLE")
        self.assertCode("ERROR: This video is no longer available because the YouTube account associated with this video has been terminated.", "UNAVAILABLE")
        self.assertCode("ERROR: [youtube:tab] PLtest: YouTube said: The playlist does not exist.", "UNAVAILABLE")

    def test_unsupported_and_network(self):
        self.assertCode("ERROR: Unsupported URL: https://example.com/foo", "UNSUPPORTED_URL")
        self.assertCode(socket.timeout("timed out"), "NETWORK_ERROR")
        self.assertCode("ERROR: Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>", "NETWORK_ERROR")
        self.assertCode(ConnectionResetError("connection reset"), "NETWORK_ERROR")

    def test_format_and_match_errors(self):
        self.assertCode("ERROR: Requested format is not available. Use --list-formats", "FORMAT_UNAVAILABLE")
        self.assertCode("ERROR: No results found for song: Example", "NO_MATCH")

    def test_spotify_fallback(self):
        payload = self.assertCode("spotDL failed to save the file", "SPOTIFY_FAILED")
        self.assertIn("Spotify", payload["title"])

    def test_cancelled_is_not_an_error(self):
        payload = classify_exception(DownloadCancelled())
        self.assertEqual(payload["code"], "CANCELLED")

    def test_context_specific_inspect_fallback(self):
        payload = self.assertCode("something odd happened", "INSPECT_FAILED", context="inspect")
        self.assertEqual(payload["title"], "Couldn't read that link")

    def test_ansi_codes_are_removed_from_detail(self):
        payload = classify_exception("\x1b[31mERROR:\x1b[0m ffmpeg is not installed")
        self.assertEqual(payload["code"], "FFMPEG_MISSING")
        self.assertNotIn("\x1b", payload["detail"])


if __name__ == "__main__":
    unittest.main()
