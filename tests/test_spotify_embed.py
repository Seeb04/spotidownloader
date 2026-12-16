import io
import json
import unittest
import urllib.error
from unittest import mock

from cadence import spotify
from cadence.errors import AppError
from cadence.spotify import build_spotdl_song, _cover_url, _track_item


def _embed_html(entity):
    state = {"props": {"pageProps": {"state": {"data": {"entity": entity}}}}}
    return (
        '<html><head><script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(state)
        + "</script></head></html>"
    ).encode("utf-8")


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


class SpotifyEmbedTests(unittest.TestCase):
    def setUp(self):
        with spotify._cache_lock:
            spotify._cache.clear()

    def _resolve(self, entity, url_kind="playlist", item_id="37i9dQZF1DXcBWIGoYBM5M"):
        html = _embed_html(entity)
        with mock.patch.object(spotify.urllib.request, "urlopen", return_value=FakeResponse(html)):
            return spotify.resolve_spotify(f"https://open.spotify.com/{url_kind}/{item_id}")

    def test_track_metadata_and_cover_rewrite(self):
        entity = {
            "type": "track",
            "name": "Never Gonna Give You Up",
            "id": "4cOdK2wGLETKBW3PvgPWqT",
            "duration": 213560,
            "artists": [{"name": "Rick Astley"}],
            "isExplicit": False,
            "isPlayable": True,
            "releaseDate": {"isoString": "1987-11-12T00:00:00Z"},
            "visualIdentity": {
                "image": [
                    {"url": "https://image-cdn-ak.spotifycdn.com/image/abc64", "maxWidth": 64},
                    {"url": "https://image-cdn-ak.spotifycdn.com/image/abc640", "maxWidth": 640},
                ]
            },
        }
        info = self._resolve(entity, "track", "4cOdK2wGLETKBW3PvgPWqT")
        self.assertEqual(info["source"], "spotify")
        self.assertEqual(info["kind"], "track")
        self.assertEqual(info["title"], "Never Gonna Give You Up")
        self.assertEqual(info["creator"], "Rick Astley")
        self.assertEqual(info["duration"], 214)
        self.assertEqual(info["item_count"], 1)
        self.assertEqual(info["thumbnail_url"], "https://i.scdn.co/image/abc640")
        self.assertEqual(info["release_year"], 1987)
        self.assertEqual(info["items"][0]["track_id"], "4cOdK2wGLETKBW3PvgPWqT")
        self.assertTrue(info["items"][0]["url"].startswith("https://open.spotify.com/track/"))

    def test_playlist_track_list_and_duration(self):
        entity = {
            "type": "playlist",
            "name": "Road Trip",
            "id": "37i9dQZF1DXcBWIGoYBM5M",
            "subtitle": "Spotify",
            "trackList": [
                {"uri": "spotify:track:aaaaaaaaaaaa", "title": "First", "subtitle": "Artist One,\xa0Guest", "duration": 180000, "isExplicit": False},
                {"uri": "spotify:track:bbbbbbbbbbbb", "title": "Second", "subtitle": "Artist Two", "duration": 240000, "isExplicit": True},
            ],
        }
        info = self._resolve(entity)
        self.assertEqual(info["kind"], "playlist")
        self.assertEqual(info["item_count"], 2)
        self.assertEqual(info["duration"], 420)
        self.assertEqual(info["creator"], "Spotify")
        self.assertTrue(info["explicit"])
        self.assertEqual(info["items"][0]["subtitle"], "Artist One, Guest")
        self.assertEqual(info["items"][1]["duration"], 240)
        self.assertEqual(info["items"][1]["track_id"], "bbbbbbbbbbbb")

    def test_album_uses_subtitle_artist(self):
        entity = {
            "type": "album",
            "name": "Whenever You Need Somebody",
            "id": "6eUW0wxWtzkFdaEFsTJto6",
            "subtitle": "Rick Astley",
            "trackList": [{"uri": "spotify:track:aaaaaaaaaaaa", "title": "Track", "subtitle": "Rick Astley", "duration": 100000}],
        }
        info = self._resolve(entity, "album", "6eUW0wxWtzkFdaEFsTJto6")
        self.assertEqual(info["kind"], "album")
        self.assertEqual(info["creator"], "Rick Astley")
        self.assertEqual(info["creator"], "Rick Astley")

    def test_empty_collection_is_rejected(self):
        entity = {"type": "playlist", "name": "Empty", "id": "37i9dQZF1DXcBWIGoYBM5M", "trackList": []}
        with self.assertRaises(AppError) as ctx:
            self._resolve(entity)
        self.assertEqual(ctx.exception.code, "EMPTY_COLLECTION")

    def test_unreadable_page_is_rejected(self):
        with mock.patch.object(spotify.urllib.request, "urlopen", return_value=FakeResponse(b"<html>nope</html>")):
            with self.assertRaises(AppError) as ctx:
                spotify.resolve_spotify("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
        self.assertEqual(ctx.exception.code, "SPOTIFY_UNREADABLE")

    def test_404_becomes_friendly_unavailable(self):
        error = urllib.error.HTTPError("https://open.spotify.com", 404, "Not Found", {}, io.BytesIO(b""))
        with mock.patch.object(spotify.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(AppError) as ctx:
                spotify.resolve_spotify("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
        self.assertEqual(ctx.exception.code, "UNAVAILABLE")
        self.assertIn("Spotify", ctx.exception.title)

    def test_403_becomes_private(self):
        error = urllib.error.HTTPError("https://open.spotify.com", 403, "Forbidden", {}, io.BytesIO(b""))
        with mock.patch.object(spotify.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(AppError) as ctx:
                spotify.resolve_spotify("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
        self.assertEqual(ctx.exception.code, "PRIVATE_CONTENT")

    def test_network_failure_becomes_network_error(self):
        with mock.patch.object(spotify.urllib.request, "urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaises(AppError) as ctx:
                spotify.resolve_spotify("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
        self.assertEqual(ctx.exception.code, "NETWORK_ERROR")

    def test_result_is_cached(self):
        entity = {"type": "track", "name": "Cached", "id": "4cOdK2wGLETKBW3PvgPWqT", "duration": 1000, "artists": [{"name": "A"}]}
        with mock.patch.object(spotify.urllib.request, "urlopen", return_value=FakeResponse(_embed_html(entity))) as mocked:
            first = spotify.resolve_spotify("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
            second = spotify.resolve_spotify("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
        self.assertEqual(mocked.call_count, 1)
        self.assertEqual(first, second)
        second["title"] = "changed"
        third = spotify.resolve_spotify("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
        self.assertEqual(third["title"], "Cached")

    def test_track_item_cleans_artist_text(self):
        item = _track_item({"title": "Song", "subtitle": "A,\xa0B", "duration": 61500, "uri": "spotify:track:xyz12345"}, index=0)
        self.assertEqual(item["subtitle"], "A, B")
        self.assertEqual(item["duration"], 62)
        self.assertEqual(item["track_id"], "xyz12345")

    def test_cover_url_rewrites_new_cdn(self):
        entity = {"visualIdentity": {"image": [{"url": "https://image-cdn-ak.spotifycdn.com/image/id300", "maxWidth": 300}]}}
        self.assertEqual(_cover_url(entity), "https://i.scdn.co/image/id300")
        self.assertIsNone(_cover_url({}))

    def test_build_spotdl_song_has_safe_isrc_and_artist_lists(self):
        collection = {
            "kind": "playlist",
            "title": "My Playlist",
            "creator": "Owner",
            "release_year": 2020,
            "collection_id": "abc",
            "url": "https://open.spotify.com/playlist/abc",
            "item_count": 2,
        }
        item = {"title": "Song One", "subtitle": "Artist A, Artist B", "duration": 200, "track_id": "track1", "url": "https://open.spotify.com/track/track1", "explicit": True}
        song = build_spotdl_song(item, collection, 0)
        self.assertEqual(song.name, "Song One")
        self.assertEqual(song.artist, "Artist A")
        self.assertEqual(song.artists, ["Artist A", "Artist B"])
        self.assertEqual(song.isrc, "")
        self.assertIsNone(song.cover_url)
        self.assertEqual(song.track_number, 1)
        self.assertEqual(song.tracks_count, 2)
        self.assertEqual(song.album_name, "")
        self.assertEqual(song.list_position, 1)
        self.assertEqual(song.year, 2020)

    def test_build_spotdl_song_uses_enrichment_for_album_art_metadata(self):
        collection = {
            "kind": "playlist",
            "title": "My Playlist",
            "creator": "Owner",
            "release_year": None,
            "collection_id": "abc",
            "url": "https://open.spotify.com/playlist/abc",
            "item_count": 2,
        }
        item = {"title": "Song One", "subtitle": "Artist A, Artist B", "duration": 200, "track_id": "track1", "url": "https://open.spotify.com/track/track1", "explicit": False}
        enrichment = {
            "album": "Real Album",
            "date": "1999-05-04",
            "year": 1999,
            "track_number": 7,
            "track_count": 12,
            "disc_number": 2,
            "disc_count": 2,
            "genre": "Rock",
        }
        song = build_spotdl_song(item, collection, 0, enrichment=enrichment)
        self.assertEqual(song.album_name, "Real Album")
        self.assertEqual(song.year, 1999)
        self.assertEqual(song.date, "1999-05-04")
        self.assertEqual(song.track_number, 7)
        self.assertEqual(song.tracks_count, 12)
        self.assertEqual(song.disc_number, 2)
        self.assertEqual(song.disc_count, 2)
        self.assertEqual(song.genres, ["Rock"])
        # Spotify playlist ordering is still kept for list fields.
        self.assertEqual(song.list_position, 1)
        self.assertEqual(song.list_length, 2)

    def test_build_spotdl_song_album_title_wins_over_enrichment(self):
        collection = {"kind": "album", "title": "Spotify Album Title", "creator": "Artist", "release_year": 2001, "collection_id": "alb", "url": "", "item_count": 1}
        item = {"title": "Track", "subtitle": "Artist", "duration": 100, "track_id": "t1", "explicit": False}
        song = build_spotdl_song(item, collection, 0, enrichment={"album": "Different iTunes Title", "year": 2000, "date": "2000-01-01"})
        self.assertEqual(song.album_name, "Spotify Album Title")
        self.assertEqual(song.year, 2001)


if __name__ == "__main__":
    unittest.main()
