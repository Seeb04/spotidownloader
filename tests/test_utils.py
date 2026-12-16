import unittest

from cadence.errors import AppError
from cadence.utils import (
    format_count,
    format_duration,
    normalize_url,
    source_key,
    source_label,
    spotify_link_info,
    truncate,
)


class UrlTests(unittest.TestCase):
    def test_adds_https_when_scheme_missing(self):
        self.assertEqual(normalize_url("youtu.be/jNQXAC9IVRw"), "https://youtu.be/jNQXAC9IVRw")

    def test_strips_fragment_and_whitespace(self):
        self.assertEqual(
            normalize_url("  https://www.youtube.com/watch?v=jNQXAC9IVRw#t=10  "),
            "https://www.youtube.com/watch?v=jNQXAC9IVRw",
        )

    def test_spotify_uri_is_converted_to_web_url(self):
        self.assertEqual(
            normalize_url("spotify:track:4cOdK2wGLETKBW3PvgPWqT"),
            "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
        )

    def test_empty_and_space_input_raise_friendly_errors(self):
        for value, code in [("", "INVALID_URL"), ("two words", "INVALID_URL"), ("not-a-host", "INVALID_URL"), ("ftp://example.com/a", "INVALID_URL")]:
            with self.subTest(value=value):
                with self.assertRaises(AppError) as ctx:
                    normalize_url(value)
                self.assertEqual(ctx.exception.code, code)
                self.assertTrue(ctx.exception.hint)

    def test_spotify_link_shapes(self):
        cases = {
            "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT?si=abc": ("track", "4cOdK2wGLETKBW3PvgPWqT"),
            "https://open.spotify.com/intl-de/album/6eUW0wxWtzkFdaEFsTJto6": ("album", "6eUW0wxWtzkFdaEFsTJto6"),
            "https://open.spotify.com/embed/playlist/37i9dQZF1DXcBWIGoYBM5M": ("playlist", "37i9dQZF1DXcBWIGoYBM5M"),
            "spotify:artist:0gxyHStUsqpMadRV0Di1Qt": ("artist", "0gxyHStUsqpMadRV0Di1Qt"),
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                kind, item_id, canonical = spotify_link_info(url)
                self.assertEqual((kind, item_id), expected)
                self.assertTrue(canonical.startswith("https://open.spotify.com/"))

    def test_unsupported_spotify_link_has_clear_error(self):
        with self.assertRaises(AppError) as ctx:
            spotify_link_info("https://open.spotify.com/search/hello")
        self.assertEqual(ctx.exception.code, "UNSUPPORTED_SPOTIFY_URL")

    def test_source_labels(self):
        self.assertEqual(source_label("https://open.spotify.com/track/x"), "Spotify")
        self.assertEqual(source_label("https://music.youtube.com/watch?v=abc"), "YouTube")
        self.assertEqual(source_label("https://youtu.be/abc"), "YouTube")
        self.assertEqual(source_label("https://soundcloud.com/a/b"), "SoundCloud")
        self.assertEqual(source_label("https://example.org/a"), "Example")
        self.assertEqual(source_key("https://youtu.be/abc"), "youtube")


class FormattingTests(unittest.TestCase):
    def test_durations(self):
        self.assertEqual(format_duration(None), "")
        self.assertEqual(format_duration(0), "")
        self.assertEqual(format_duration(19), "0:19")
        self.assertEqual(format_duration(214), "3:34")
        self.assertEqual(format_duration(3600), "1:00:00")
        self.assertEqual(format_duration(3661), "1:01:01")

    def test_count_and_truncate(self):
        self.assertEqual(format_count(1234), "1,234")
        self.assertEqual(truncate("a" * 100, 12), "a" * 11 + "…")
        self.assertEqual(truncate("  lots   of\nspace  "), "lots of space")


if __name__ == "__main__":
    unittest.main()
