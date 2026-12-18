import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cadence.downloader import (
    FILENAME_PREFIX,
    _YtDlpJob,
    _build_ytdlp_options,
    _find_audio_match,
    _human_bytes,
    _human_eta,
    _spotdl_output_template,
    stages_for,
)
from cadence.errors import DownloadCancelled


class FakeCtx:
    """Minimal stand-in for JobContext so hook behaviour can be tested offline."""

    def __init__(self):
        self.cancelled = False
        self.job = {"items": [], "total_items": 1, "stages": [], "stage": "fetching"}
        self.logs = []
        self.stages = []
        self.files = []
        self.transfers = []
        self.fields = {}

    def check_cancelled(self):
        if self.cancelled:
            raise DownloadCancelled()

    def log(self, level, message):
        self.logs.append((level, message))

    def configure_stages(self, stages):
        self.job["stages"] = [dict(stage) for stage in stages]

    def set_stage(self, stage, progress, message, detail="", *, indeterminate=False):
        self.stages.append({"stage": stage, "progress": round(float(progress), 2), "message": message, "detail": detail, "indeterminate": indeterminate})
        self.job["stage"] = stage

    def set_fields(self, **fields):
        self.fields.update(fields)

    def set_context(self, *, current_item=None, total_items=None):
        if current_item is not None:
            self.job["current_item"] = current_item
        if total_items is not None:
            self.job["total_items"] = total_items

    def set_items(self, items, *, total_items=None, current_item=None):
        self.job["items"] = [dict(item) for item in items]
        if total_items is not None:
            self.job["total_items"] = total_items

    def update_item(self, index, **fields):
        while len(self.job["items"]) <= index:
            self.job["items"].append({"index": len(self.job["items"]), "title": f"Track {len(self.job['items']) + 1}", "progress": 0.0, "status": "pending", "status_label": "Waiting"})
        item = self.job["items"][index]
        for key, value in fields.items():
            if key == "progress":
                item["progress"] = max(float(item.get("progress") or 0), float(value))
            else:
                item[key] = value

    def set_transfer(self, downloaded, total, speed, eta):
        self.transfers.append((downloaded, total, speed, eta))

    def add_file(self, path):
        self.files.append(path)

    @property
    def last_stage(self):
        return self.stages[-1]


def _video_info(title="Example Video", uploader="Uploader", duration=60, fmt_id="137", filename="Example Video.f137.mp4", playlist_index=None, playlist_count=None, n_entries=None, playlist=None):
    info = {"title": title, "uploader": uploader, "duration": duration, "format_id": fmt_id, "id": "abc123", "playlist_index": playlist_index, "playlist_count": playlist_count, "n_entries": n_entries, "playlist": playlist}
    return info, {"info_dict": info, "filename": filename}


class YtHelpersTests(unittest.TestCase):
    def test_human_bytes_and_eta(self):
        self.assertEqual(_human_bytes(None), "")
        self.assertEqual(_human_bytes(512), "512 B")
        self.assertEqual(_human_bytes(1536), "1.5 KB")
        self.assertEqual(_human_bytes(5 * 1024 * 1024), "5.0 MB")
        self.assertEqual(_human_eta(None), "")
        self.assertEqual(_human_eta(42), "42s")
        self.assertEqual(_human_eta(65), "1m 05s")
        self.assertEqual(_human_eta(3720), "1h 02m")

    def test_audio_match_prefers_official_upload_over_reupload(self):
        entries = [
            {"id": "reupload1", "title": "Rick Astley - Never Gonna Give You Up", "uploader": "Amazing Lyrics", "channel": "Amazing Lyrics", "duration": 214, "view_count": 1_300_000},
            {"id": "official1", "title": "Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)", "uploader": "Rick Astley", "channel": "Rick Astley", "duration": 214, "view_count": 1_800_000_000},
            {"id": "topic123", "title": "Never Gonna Give You Up", "uploader": "Rick Astley - Topic", "channel": "Rick Astley - Topic", "duration": 214, "view_count": 14_000_000},
        ]

        class FakeYDL:
            def __init__(self, options):
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, query, download=False):
                return {"entries": entries}

        fake_module = type("FakeYtDlp", (), {"YoutubeDL": FakeYDL})
        with mock.patch("cadence.downloader._require_ytdlp", return_value=fake_module):
            url = _find_audio_match("Never Gonna Give You Up", "Rick Astley", 214)
        # Either the artist's official video or their auto-generated Topic
        # audio is fine; the lyrics re-upload must not win.
        self.assertIn(url, {"https://www.youtube.com/watch?v=official1", "https://www.youtube.com/watch?v=topic123"})

    def test_stage_plans(self):
        self.assertEqual([s["key"] for s in stages_for("ytdlp", False)], ["fetching", "downloading", "decoding", "finishing"])
        self.assertEqual([s["key"] for s in stages_for("ytdlp", True)], ["fetching", "downloading", "finishing"])
        self.assertEqual([s["key"] for s in stages_for("spotify", False)], ["fetching", "matching", "downloading", "decoding", "finishing"])
        self.assertEqual([s["key"] for s in stages_for("spotify", True)], ["fetching", "matching", "downloading", "finishing"])

    def test_options_for_audio_and_video(self):
        ctx = FakeCtx()
        job = _YtDlpJob(ctx, {"mode": "audio", "format": "wav", "quality": "Best", "output_dir": tempfile.gettempdir(), "url": "https://www.youtube.com/watch?v=abc123", "kind": "video", "item_count": 1})
        opts = _build_ytdlp_options(job, None, sys.executable)
        self.assertEqual(opts["format"], "bestaudio/best")
        self.assertEqual(opts["postprocessors"][0]["key"], "FFmpegExtractAudio")
        self.assertEqual(opts["postprocessors"][0]["preferredcodec"], "wav")
        self.assertTrue(any(pp["key"] == "FFmpegMetadata" for pp in opts["postprocessors"]))
        self.assertFalse(any(pp["key"] == "EmbedThumbnail" for pp in opts["postprocessors"]))
        self.assertIsInstance(opts["outtmpl"], dict)
        self.assertTrue(opts["outtmpl"]["default"].endswith(f"{FILENAME_PREFIX} - %(title)s.%(ext)s"))
        self.assertEqual(Path(opts["outtmpl"]["default"]).name, f"{FILENAME_PREFIX} - %(title)s.%(ext)s")
        self.assertEqual(Path(opts["outtmpl"]["pl_thumbnail"]).name, f".boingboing-playlist-cover-{job.playlist_cover_token}.%(ext)s")

        ctx = FakeCtx()
        job = _YtDlpJob(ctx, {"mode": "audio", "format": "mp3", "quality": "Best", "output_dir": tempfile.gettempdir(), "url": "https://www.youtube.com/watch?v=abc123", "kind": "video", "item_count": 1})
        opts = _build_ytdlp_options(job, None, sys.executable)
        self.assertEqual(opts["postprocessors"][0]["preferredquality"], "320")
        self.assertTrue(any(pp["key"] == "FFmpegMetadata" for pp in opts["postprocessors"]))

        ctx = FakeCtx()
        job = _YtDlpJob(ctx, {"mode": "video", "format": "mp4", "quality": "1080p", "output_dir": tempfile.gettempdir(), "url": "https://www.youtube.com/watch?v=abc123", "kind": "video", "item_count": 1})
        opts = _build_ytdlp_options(job, None, sys.executable)
        self.assertIn("height<=1080", opts["format"])
        self.assertEqual(opts["merge_output_format"], "mp4")
        self.assertIn("FFmpegMetadata", [pp["key"] for pp in opts["postprocessors"]])
        self.assertTrue(opts["windowsfilenames"])
        self.assertTrue(opts["overwrites"])
        # Audio thumbnail embedding is requested for every supported container.
        ctx = FakeCtx()
        job = _YtDlpJob(ctx, {"mode": "audio", "format": "opus", "quality": "Best", "output_dir": tempfile.gettempdir(), "url": "https://www.youtube.com/watch?v=abc123", "kind": "video", "item_count": 1})
        opts = _build_ytdlp_options(job, None, sys.executable)
        self.assertEqual([pp["key"] for pp in opts["postprocessors"]][-1], "EmbedThumbnail")
        self.assertTrue(opts["writethumbnail"])

        # yt-dlp's codec table expects "vorbis" for Ogg output, not "ogg".
        ctx = FakeCtx()
        job = _YtDlpJob(ctx, {"mode": "audio", "format": "ogg", "quality": "Best", "output_dir": tempfile.gettempdir(), "url": "https://www.youtube.com/watch?v=abc123", "kind": "video", "item_count": 1})
        opts = _build_ytdlp_options(job, None, sys.executable)
        self.assertEqual(opts["postprocessors"][0]["preferredcodec"], "vorbis")

    def test_spotify_output_template_uses_prefix(self):
        template = _spotdl_output_template(Path(tempfile.gettempdir()))
        self.assertEqual(Path(template).name, f"{FILENAME_PREFIX} - {{artists}} - {{title}}.{{output-ext}}")
        self.assertEqual(FILENAME_PREFIX, "BoingBoingInititated")


class YtDlpSingleHooksTests(unittest.TestCase):
    def test_single_video_two_streams_full_stage_flow(self):
        ctx = FakeCtx()
        tmp = Path(tempfile.mkdtemp(prefix="cadence_hooks_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        out_file = tmp / "Example Video.mp4"
        out_file.write_bytes(b"video")
        job = _YtDlpJob(ctx, {"mode": "video", "format": "mp4", "quality": "1080p", "output_dir": str(tmp), "url": "https://www.youtube.com/watch?v=abc123", "kind": "video", "item_count": 1})
        self.assertEqual([s["key"] for s in ctx.job["stages"]], ["fetching", "downloading", "decoding", "finishing"])

        info, hook = _video_info()
        job.progress_hook({**hook, "status": "downloading", "downloaded_bytes": 50, "total_bytes": 100, "speed": 25, "eta": 2})
        self.assertEqual(ctx.job["stage"], "downloading")
        self.assertAlmostEqual(ctx.last_stage["progress"], 24.0, places=1)
        self.assertEqual(ctx.job["items"][0]["title"], "Example Video")
        self.assertEqual(ctx.job["items"][0]["status"], "downloading")
        self.assertEqual(ctx.fields["title"], "Example Video")
        self.assertEqual(ctx.transfers[-1], (50.0, 100.0, 25.0, 2.0))
        self.assertFalse(ctx.last_stage["indeterminate"])
        self.assertIn("Downloading", ctx.logs[0][1])

        job.progress_hook({**hook, "status": "downloading", "downloaded_bytes": 100, "total_bytes": 100, "speed": 25, "eta": 0})
        self.assertAlmostEqual(ctx.last_stage["progress"], 40.0, places=1)
        job.progress_hook({**hook, "status": "finished"})
        self.assertEqual(ctx.transfers[-1], (None, None, None, None))

        # Second stream (audio) begins: overall progress must keep climbing.
        info2, hook2 = _video_info(fmt_id="251", filename="Example Video.f251.webm")
        job.progress_hook({**hook2, "status": "downloading", "downloaded_bytes": 25, "total_bytes": 100, "speed": 50, "eta": 1})
        self.assertAlmostEqual(ctx.last_stage["progress"], 48.0, places=1)  # 8 + ((1 + .25) / 2) * 64
        job.progress_hook({**hook2, "status": "downloading", "downloaded_bytes": 100, "total_bytes": 100, "speed": 50, "eta": 0})
        self.assertAlmostEqual(ctx.last_stage["progress"], 72.0, places=1)
        job.progress_hook({**hook2, "status": "finished"})

        # Merging is decoding.
        job.pp_hook({"status": "started", "postprocessor": "Merger", "info_dict": info})
        self.assertEqual(ctx.job["stage"], "decoding")
        self.assertEqual(ctx.last_stage["progress"], 76)
        self.assertEqual(ctx.last_stage["message"], "Merging video and audio")
        self.assertTrue(ctx.last_stage["indeterminate"])
        self.assertEqual(ctx.job["items"][0]["status"], "decoding")

        job.pp_hook({"status": "finished", "postprocessor": "Merger", "info_dict": info})
        self.assertEqual(ctx.last_stage["progress"], 88)
        self.assertTrue(ctx.last_stage["indeterminate"])

        # Moving the file into place is the finishing stage.
        job.pp_hook({"status": "started", "postprocessor": "MoveFiles", "info_dict": {**info, "filepath": str(out_file)}})
        self.assertEqual(ctx.job["stage"], "finishing")
        self.assertEqual(ctx.last_stage["progress"], 96)
        self.assertFalse(ctx.last_stage["indeterminate"])
        self.assertEqual(ctx.job["items"][0]["status"], "finishing")

        job.pp_hook({"status": "finished", "postprocessor": "MoveFiles", "info_dict": {**info, "filepath": str(out_file)}})
        self.assertEqual(ctx.last_stage["progress"], 98)
        self.assertEqual(ctx.job["items"][0]["status"], "done")
        self.assertEqual(ctx.job["items"][0]["progress"], 100.0)
        self.assertEqual(ctx.files, [str(out_file)])
        self.assertTrue(any("Saved" in message for level, message in ctx.logs if level == "success"))

    def test_audio_postprocessor_names_are_mapped(self):
        ctx = FakeCtx()
        tmp = Path(tempfile.mkdtemp(prefix="cadence_hooks_audio_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        out_file = tmp / "Song.mp3"
        out_file.write_bytes(b"audio")
        job = _YtDlpJob(ctx, {"mode": "audio", "format": "mp3", "quality": "Best", "output_dir": str(tmp), "url": "https://www.youtube.com/watch?v=abc123", "kind": "video", "item_count": 1})
        info, hook = _video_info(title="Song", fmt_id="140", filename="Song.m4a")
        job.progress_hook({**hook, "status": "downloading", "downloaded_bytes": 10, "total_bytes": 10})
        job.progress_hook({**hook, "status": "finished"})
        job.pp_hook({"status": "started", "postprocessor": "ExtractAudio", "info_dict": info})
        self.assertEqual(ctx.last_stage["message"], "Decoding audio")
        job.pp_hook({"status": "finished", "postprocessor": "ExtractAudio", "info_dict": info})
        job.pp_hook({"status": "started", "postprocessor": "Metadata", "info_dict": info})
        self.assertEqual(ctx.last_stage["message"], "Writing metadata")
        self.assertEqual(ctx.job["stage"], "decoding")
        job.pp_hook({"status": "finished", "postprocessor": "Metadata", "info_dict": info})
        job.pp_hook({"status": "started", "postprocessor": "EmbedThumbnail", "info_dict": info})
        self.assertEqual(ctx.last_stage["message"], "Embedding cover art")
        job.pp_hook({"status": "finished", "postprocessor": "EmbedThumbnail", "info_dict": info})
        job.pp_hook({"status": "started", "postprocessor": "MoveFiles", "info_dict": {**info, "filepath": str(out_file)}})
        self.assertEqual(ctx.job["stage"], "finishing")
        job.pp_hook({"status": "finished", "postprocessor": "MoveFiles", "info_dict": {**info, "filepath": str(out_file)}})
        self.assertEqual(ctx.files, [str(out_file)])

    def test_cancellation_raises_from_hooks(self):
        ctx = FakeCtx()
        job = _YtDlpJob(ctx, {"mode": "audio", "format": "mp3", "quality": "Best", "output_dir": tempfile.gettempdir(), "url": "https://example.com/x", "kind": "video", "item_count": 1})
        ctx.cancelled = True
        info, hook = _video_info()
        with self.assertRaises(DownloadCancelled):
            job.progress_hook({**hook, "status": "downloading", "downloaded_bytes": 1, "total_bytes": 10})
        with self.assertRaises(DownloadCancelled):
            job.pp_hook({"status": "started", "postprocessor": "Merger", "info_dict": info})

    def test_cleanup_partials_keeps_preexisting_and_final_files(self):
        tmp = Path(tempfile.mkdtemp(prefix="cadence_cleanup_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        preexisting = tmp / "Cover.jpg"
        preexisting.write_bytes(b"old cover")
        ctx = FakeCtx()
        job = _YtDlpJob(ctx, {"mode": "audio", "format": "mp3", "quality": "Best", "output_dir": str(tmp), "url": "https://example.com/x", "kind": "video", "item_count": 1})
        final = tmp / "Track One.mp3"
        final.write_bytes(b"final")
        job.files_added.add(str(final))
        part = tmp / "Track One.webm.part"
        part.write_bytes(b"partial")
        ytdl = tmp / "Track One.webm.ytdl"
        ytdl.write_text("state", encoding="utf-8")
        track_thumb = tmp / "Track One.webp"
        track_thumb.write_bytes(b"thumb")
        playlist_thumb = tmp / f".boingboing-playlist-cover-{job.playlist_cover_token}.jpg"
        playlist_thumb.write_bytes(b"playlist cover")
        # A different concurrent job's freshly written cover must be left alone.
        other_job_thumb = tmp / "Another Track.webp"
        other_job_thumb.write_bytes(b"other job thumb")
        job.touched_paths.add(str(tmp / "Track One.webm"))
        removed = job.cleanup_partials()
        self.assertFalse(part.exists())
        self.assertFalse(ytdl.exists())
        self.assertFalse(track_thumb.exists())
        self.assertFalse(playlist_thumb.exists())
        self.assertTrue(other_job_thumb.exists())
        self.assertTrue(preexisting.exists())
        self.assertTrue(final.exists())
        self.assertEqual({Path(item).name for item in removed}, {"Track One.webm.part", "Track One.webm.ytdl", "Track One.webp", playlist_thumb.name})


class YtDlpCollectionHooksTests(unittest.TestCase):
    def test_playlist_promotes_stages_and_tracks_items(self):
        ctx = FakeCtx()
        tmp = Path(tempfile.mkdtemp(prefix="cadence_hooks_playlist_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        file1 = tmp / "Track One.mp3"
        file2 = tmp / "Track Two.mp3"
        file1.write_bytes(b"1")
        file2.write_bytes(b"2")
        job = _YtDlpJob(ctx, {"mode": "audio", "format": "mp3", "quality": "Best", "output_dir": str(tmp), "url": "https://www.youtube.com/playlist?list=PLx", "kind": "video", "item_count": 1})

        info1, hook1 = _video_info(title="Track One", fmt_id="140", filename="Track One.m4a", playlist_index=1, playlist_count=2, n_entries=2, playlist="My Playlist")
        job.progress_hook({**hook1, "status": "downloading", "downloaded_bytes": 50, "total_bytes": 100, "speed": 10, "eta": 5})
        self.assertEqual([s["key"] for s in ctx.job["stages"]], ["fetching", "downloading", "finishing"])
        self.assertEqual(ctx.job["total_items"], 2)
        self.assertEqual(ctx.job["current_item"], 0)
        self.assertEqual(ctx.fields.get("title"), "My Playlist")
        self.assertEqual(ctx.job["items"][0]["title"], "Track One")
        self.assertEqual(ctx.last_stage["stage"], "downloading")
        self.assertAlmostEqual(ctx.last_stage["progress"], 29.5, places=1)
        self.assertEqual(ctx.last_stage["detail"], "Track 1 of 2 · Track One")

        job.progress_hook({**hook1, "status": "finished"})
        # Per-track conversion stays inside the Download stage for collections.
        job.pp_hook({"status": "started", "postprocessor": "ExtractAudio", "info_dict": info1})
        self.assertEqual(ctx.last_stage["stage"], "downloading")
        self.assertEqual(ctx.last_stage["message"], "Decoding audio")
        self.assertTrue(ctx.last_stage["indeterminate"])
        self.assertEqual(ctx.job["items"][0]["status"], "decoding")
        job.pp_hook({"status": "finished", "postprocessor": "ExtractAudio", "info_dict": info1})
        job.pp_hook({"status": "started", "postprocessor": "MoveFiles", "info_dict": {**info1, "filepath": str(file1)}})
        self.assertEqual(ctx.last_stage["stage"], "downloading")
        self.assertEqual(ctx.last_stage["message"], "Downloading audio")
        self.assertFalse(ctx.last_stage["indeterminate"])
        job.pp_hook({"status": "finished", "postprocessor": "MoveFiles", "info_dict": {**info1, "filepath": str(file1)}})
        self.assertEqual(ctx.job["items"][0]["status"], "done")
        self.assertAlmostEqual(ctx.last_stage["progress"], 51.0, places=1)
        self.assertEqual(ctx.last_stage["detail"], "Track 1 of 2 complete")

        info2, hook2 = _video_info(title="Track Two", fmt_id="140", filename="Track Two.m4a", playlist_index=2, playlist_count=2, n_entries=2, playlist="My Playlist")
        job.progress_hook({**hook2, "status": "downloading", "downloaded_bytes": 100, "total_bytes": 100, "speed": 10, "eta": 0})
        self.assertEqual(ctx.job["current_item"], 1)
        self.assertEqual(ctx.job["items"][1]["title"], "Track Two")
        self.assertAlmostEqual(ctx.last_stage["progress"], 94.0, places=1)  # 8 + (2 / 2) * 86
        job.progress_hook({**hook2, "status": "finished"})
        job.pp_hook({"status": "started", "postprocessor": "ExtractAudio", "info_dict": info2})
        job.pp_hook({"status": "finished", "postprocessor": "ExtractAudio", "info_dict": info2})
        job.pp_hook({"status": "started", "postprocessor": "MoveFiles", "info_dict": {**info2, "filepath": str(file2)}})
        self.assertEqual(ctx.last_stage["stage"], "finishing")
        self.assertEqual(ctx.last_stage["progress"], 96)
        job.pp_hook({"status": "finished", "postprocessor": "MoveFiles", "info_dict": {**info2, "filepath": str(file2)}})
        self.assertEqual(ctx.last_stage["stage"], "finishing")
        self.assertEqual(ctx.last_stage["progress"], 97)
        self.assertEqual([item["status"] for item in ctx.job["items"]], ["done", "done"])
        self.assertEqual(ctx.files, [str(file1), str(file2)])
        self.assertEqual(ctx.job["stage"], "finishing")


if __name__ == "__main__":
    unittest.main()
