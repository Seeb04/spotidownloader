import json
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from cadence import metadata
from cadence.metadata import clear_metadata_cache, embed_cover_art, embed_wav_metadata, fetch_cover, lookup_itunes_track

JPEG = b"\xff\xd8\xff\xe0" + b"fake-jpeg-data"


class MetadataTests(unittest.TestCase):
    def setUp(self):
        clear_metadata_cache()
        self.addCleanup(clear_metadata_cache)

    def test_itunes_lookup_selects_matching_result_and_upgrades_artwork(self):
        payload = {
            "resultCount": 2,
            "results": [
                {
                    "trackName": "Never Gonna Give You Up (Karaoke Version)",
                    "artistName": "Some Cover Band",
                    "collectionName": "Karaoke Hits",
                    "trackNumber": 3,
                    "trackCount": 12,
                    "discNumber": 1,
                    "discCount": 1,
                    "releaseDate": "2012-01-01T07:00:00Z",
                    "primaryGenreName": "Pop",
                    "artworkUrl100": "https://example.test/wrong/100x100bb.jpg",
                },
                {
                    "trackName": "Never Gonna Give You Up",
                    "artistName": "Rick Astley",
                    "collectionName": "Whenever You Need Somebody",
                    "trackNumber": 1,
                    "trackCount": 10,
                    "discNumber": 1,
                    "discCount": 1,
                    "releaseDate": "1987-07-27T07:00:00Z",
                    "primaryGenreName": "Pop",
                    "artworkUrl100": "https://example.test/art/100x100bb.jpg",
                },
            ],
        }
        with mock.patch("cadence.metadata._http_get", return_value=(json.dumps(payload).encode("utf-8"), "text/javascript")) as http:
            meta = lookup_itunes_track("Never Gonna Give You Up", "Rick Astley")
        self.assertIsNotNone(meta)
        self.assertEqual(meta["album"], "Whenever You Need Somebody")
        self.assertEqual(meta["year"], 1987)
        self.assertEqual(meta["date"], "1987-07-27")
        self.assertEqual(meta["track_number"], 1)
        self.assertEqual(meta["track_count"], 10)
        self.assertEqual(meta["disc_number"], 1)
        self.assertEqual(meta["disc_count"], 1)
        self.assertEqual(meta["genre"], "Pop")
        self.assertEqual(meta["artwork_url"], "https://example.test/art/600x600bb.jpg")
        query_url = http.call_args[0][0]
        self.assertIn("itunes.apple.com/search", query_url)
        self.assertIn("entity=song", query_url)

        # Second call is served from the cache.
        with mock.patch("cadence.metadata._http_get", side_effect=AssertionError("should be cached")):
            again = lookup_itunes_track("Never Gonna Give You Up", "Rick Astley")
        self.assertEqual(again, meta)

    def test_itunes_lookup_returns_none_for_wrong_artist(self):
        payload = {"results": [{"trackName": "Never Gonna Give You Up", "artistName": "Completely Different Singer"}]}
        with mock.patch("cadence.metadata._http_get", return_value=(json.dumps(payload).encode("utf-8"), "application/json")):
            self.assertIsNone(lookup_itunes_track("Never Gonna Give You Up", "Rick Astley"))

    def test_itunes_lookup_handles_network_error(self):
        with mock.patch("cadence.metadata._http_get", side_effect=TimeoutError("offline")):
            self.assertIsNone(lookup_itunes_track("Some Song", "Some Artist"))

    def test_fetch_cover_sniffs_image_and_caches(self):
        with mock.patch("cadence.metadata._http_get", return_value=(JPEG, "image/jpeg")) as http:
            first = fetch_cover("https://example.test/cover.jpg")
            second = fetch_cover("https://example.test/cover.jpg")
        self.assertEqual(first, (JPEG, "image/jpeg"))
        self.assertEqual(second, first)
        self.assertEqual(http.call_count, 1)
        self.assertIsNone(fetch_cover(None))
        self.assertIsNone(fetch_cover("file:///tmp/cover.jpg"))

    def test_fetch_cover_rejects_non_image(self):
        with mock.patch("cadence.metadata._http_get", return_value=(b"<html>not an image</html>", "text/html")):
            self.assertIsNone(fetch_cover("https://example.test/page.html"))

    def test_embed_cover_art_in_mp3_round_trip(self):
        tmp = Path(tempfile.mkdtemp(prefix="cadence_meta_cover_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "cover-test.mp3"
        path.write_bytes(b"")
        self.assertTrue(embed_cover_art(str(path), JPEG, "image/jpeg"))
        from mutagen.id3 import ID3

        tags = ID3(str(path))
        frames = tags.getall("APIC")
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].data, JPEG)
        self.assertEqual(frames[0].mime, "image/jpeg")
        self.assertEqual(frames[0].type, 3)
        # Replacing the cover should not accumulate duplicate APIC frames.
        jpeg2 = b"\xff\xd8\xff\xe0" + b"second-cover"
        self.assertTrue(embed_cover_art(str(path), jpeg2, "image/jpeg"))
        frames = ID3(str(path)).getall("APIC")
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].data, jpeg2)

    def test_embed_wav_metadata_and_cover_round_trip(self):
        tmp = Path(tempfile.mkdtemp(prefix="cadence_meta_wav_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "tone.wav"
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(8000)
            handle.writeframes(b"\x00\x00" * 800)
        self.assertTrue(embed_wav_metadata(str(path), title="Me at the zoo", artist="jawed", album="", date="2005-04-24", genre="Film", track_number=1))
        self.assertTrue(embed_cover_art(str(path), JPEG, "image/jpeg"))
        from mutagen.wave import WAVE

        audio = WAVE(str(path))
        self.assertEqual(str(audio.tags.get("TIT2")), "Me at the zoo")
        self.assertEqual(str(audio.tags.get("TPE1")), "jawed")
        self.assertEqual(str(audio.tags.get("TDRC")), "2005-04-24")
        self.assertEqual(str(audio.tags.get("TRCK")), "1")
        covers = audio.tags.getall("APIC")
        self.assertEqual(len(covers), 1)
        self.assertEqual(covers[0].data, JPEG)

    def test_embed_cover_art_rejects_unsupported_or_missing(self):
        tmp = Path(tempfile.mkdtemp(prefix="cadence_meta_bad_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        txt = tmp / "notes.txt"
        txt.write_text("hello", encoding="utf-8")
        self.assertFalse(embed_cover_art(str(txt), JPEG, "image/jpeg"))
        self.assertFalse(embed_cover_art(str(tmp / "missing.mp3"), JPEG, "image/jpeg"))
        self.assertFalse(embed_cover_art(str(txt), b"", "image/jpeg"))


if __name__ == "__main__":
    unittest.main()
