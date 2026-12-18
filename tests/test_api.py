import http.client
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from cadence.config import ConfigStore, default_output_dir
from cadence.downloader import clear_inspect_cache
from cadence.errors import AppError, DownloadCancelled
from cadence.jobs import JobManager
from cadence.server import create_server


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cadence_api_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.store = ConfigStore(self.tmp / "config.json")
        self.store.set_output_dir(str(self.out))
        clear_inspect_cache()
        self.slow_started = threading.Event()
        self.manager = JobManager(self.store, runner=self.runner)
        self.server = create_server(0, store=self.store, manager=self.manager)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        clear_inspect_cache()

    def runner(self, ctx, opts):
        if "slow" in opts["url"]:
            self.slow_started.set()
            while True:
                ctx.check_cancelled()
                time.sleep(0.01)
        if "fail" in opts["url"]:
            raise AppError("TEST_FAILURE", "The download failed on purpose", "The test runner could not finish.", "Try again.", detail="test detail", status=502)
        path = Path(opts["output_dir"]) / "File One.mp3"
        path.write_bytes(b"audio bytes")
        ctx.add_file(str(path))
        ctx.log("info", "Made a file")
        ctx.log("success", "Saved File One")
        return None

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        headers_out = {key.lower(): value for key, value in response.getheaders()}
        conn.close()
        parsed = None
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
        return response.status, headers_out, raw, parsed

    def wait_for_job(self, job_id, statuses=("completed", "failed", "canceled"), timeout=4.0):
        deadline = time.time() + timeout
        snapshot = None
        while time.time() < deadline:
            status, _headers, _raw, payload = self.request("GET", f"/api/jobs/{job_id}?after=0")
            self.assertEqual(status, 200)
            snapshot = payload
            if snapshot["job"]["status"] in statuses:
                return snapshot
            time.sleep(0.02)
        self.fail(f"job did not reach {statuses}: {snapshot}")

    # ── Static and shell ─────────────────────────────────────────────────────

    def test_index_has_security_headers_and_assets_are_served(self):
        status, headers, raw, _ = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn("default-src 'self'", headers["content-security-policy"])
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        text = raw.decode("utf-8")
        self.assertIn("BoingBoing Downloader", text)
        self.assertIn("/assets/app.js", text)
        for asset, content_type in [("/assets/styles.css", "text/css"), ("/assets/app.js", "text/javascript"), ("/assets/favicon.svg", "image/svg+xml")]:
            with self.subTest(asset=asset):
                status, headers, raw, _ = self.request("GET", asset)
                self.assertEqual(status, 200)
                self.assertIn(content_type, headers["content-type"])
                self.assertGreater(len(raw), 100)

    def test_path_traversal_is_rejected(self):
        for path in ["/assets/..%2Fapp.py", "/assets/%2e%2e%2fapp.py", "/assets/nope.js"]:
            with self.subTest(path=path):
                status, _headers, _raw, payload = self.request("GET", path)
                self.assertEqual(status, 404)
                self.assertEqual(payload["error"]["code"], "NOT_FOUND")

    def test_head_request_has_no_body(self):
        status, headers, raw, _ = self.request("HEAD", "/")
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"")
        self.assertGreater(int(headers["content-length"]), 1000)

    # ── Settings and health ──────────────────────────────────────────────────

    def test_health_and_settings(self):
        status, _headers, _raw, payload = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["app"], "BoingBoing Downloader")
        self.assertIn("tools", payload)
        for tool in ("yt_dlp", "spotdl", "ffmpeg"):
            self.assertIn(tool, payload["tools"])

        status, _headers, _raw, payload = self.request("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(Path(payload["output_dir"]), self.out.resolve())
        self.assertEqual(payload["active_job_ids"], [])
        self.assertEqual(payload["destination_choice"], "ask")
        self.assertEqual(payload["recent"], [])
        self.assertTrue(payload["version"])

    def test_destination_choice_and_reset_settings(self):
        chosen = self.tmp / "chosen"
        status, _headers, _raw, payload = self.request("POST", "/api/settings", {"output_dir": str(chosen), "destination_choice": "once"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["destination_choice"], "once")
        reloaded = ConfigStore(self.tmp / "config.json")
        self.assertEqual(reloaded.destination_choice(), "once")

        status, _headers, _raw, payload = self.request("POST", "/api/settings", {"output_dir": str(chosen), "destination_choice": "nope"})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "INVALID_DESTINATION_CHOICE")
        self.assertEqual(ConfigStore(self.tmp / "config.json").get_output_dir(), str(chosen.resolve()))

        status, _headers, _raw, payload = self.request("POST", "/api/settings", {"output_dir": str(chosen), "destination_choice": "default"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["destination_choice"], "default")

        status, _headers, _raw, payload = self.request("POST", "/api/settings/reset", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["destination_choice"], "ask")
        self.assertEqual(Path(payload["output_dir"]), Path(default_output_dir()))
        reloaded = ConfigStore(self.tmp / "config.json")
        self.assertEqual(reloaded.destination_choice(), "ask")
        self.assertEqual(reloaded.get_output_dir(), str(default_output_dir()))

        # Per-job and per-batch folders do not overwrite the saved default.
        single_dir = self.tmp / "single_only"
        status, _headers, _raw, payload = self.request("POST", "/api/jobs", {"url": "https://example.com/watch?v=once", "mode": "audio", "format": "mp3", "output_dir": str(single_dir)})
        self.assertEqual(status, 202)
        single = self.wait_for_job(payload["job"]["id"])["job"]
        self.assertEqual(Path(single["output_dir"]), single_dir.resolve())
        self.assertTrue((single_dir / "File One.mp3").exists())
        self.assertEqual(ConfigStore(self.tmp / "config.json").get_output_dir(), str(default_output_dir()))

        batch_dir = self.tmp / "batch_only"
        items = [{"url": "https://example.com/watch?v=batch-once", "mode": "audio", "format": "mp3"}]
        status, _headers, _raw, payload = self.request("POST", "/api/jobs/batch", {"items": items, "output_dir": str(batch_dir)})
        self.assertEqual(status, 202)
        batch = self.wait_for_job(payload["jobs"][0]["job"]["id"])["job"]
        self.assertEqual(Path(batch["output_dir"]), batch_dir.resolve())
        self.assertTrue((batch_dir / "File One.mp3").exists())
        self.assertEqual(ConfigStore(self.tmp / "config.json").get_output_dir(), str(default_output_dir()))

    def test_update_destination_and_reject_bad_folder(self):
        new_dir = self.tmp / "music" / "cadence"
        status, _headers, _raw, payload = self.request("POST", "/api/settings", {"output_dir": str(new_dir)})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(Path(payload["output_dir"]), new_dir.resolve())
        self.assertTrue(new_dir.is_dir())
        status, _headers, _raw, payload = self.request("GET", "/api/settings")
        self.assertEqual(Path(payload["output_dir"]), new_dir.resolve())

        bad_file = self.tmp / "plain.txt"
        bad_file.write_text("x", encoding="utf-8")
        status, _headers, _raw, payload = self.request("POST", "/api/settings", {"output_dir": str(bad_file)})
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "OUTPUT_UNAVAILABLE")
        self.assertTrue(payload["error"]["hint"])

        status, _headers, _raw, payload = self.request("POST", "/api/settings", {"output_dir": 123})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "INVALID_OUTPUT_DIR")

    # ── Inspect and thumbnails ───────────────────────────────────────────────

    def test_inspect_validation_and_error_payload(self):
        status, _headers, _raw, payload = self.request("POST", "/api/inspect", {"url": ""})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "INVALID_URL")
        self.assertTrue(payload["error"]["title"])

        fake_info = {
            "url": "https://www.youtube.com/watch?v=test",
            "source": "youtube",
            "source_label": "YouTube",
            "kind": "video",
            "kind_label": "Video",
            "title": "A Video",
            "creator": "Someone",
            "thumbnail_url": None,
            "duration": 30,
            "item_count": 1,
            "items": [{"index": 0, "title": "A Video", "subtitle": "Someone", "duration": 30}],
        }
        with mock.patch("cadence.server.inspect_link", return_value=fake_info):
            status, _headers, _raw, payload = self.request("POST", "/api/inspect", {"url": "https://www.youtube.com/watch?v=test"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["info"]["title"], "A Video")

        with mock.patch("cadence.server.inspect_link", side_effect=AppError("NETWORK_ERROR", "Couldn't read that link", "The site didn't respond.", "Check your connection.", status=502)):
            status, _headers, _raw, payload = self.request("POST", "/api/inspect", {"url": "https://example.com/x"})
        self.assertEqual(status, 502)
        self.assertEqual(payload["error"]["code"], "NETWORK_ERROR")
        self.assertEqual(payload["error"]["hint"], "Check your connection.")

    def test_thumbnail_proxy(self):
        status, _headers, _raw, payload = self.request("GET", "/api/thumbnail")
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "BAD_IMAGE_URL")

        with mock.patch("cadence.server.fetch_image", return_value=(b"\x89PNG\r\n\x1a\nfake", "image/png")) as fetched:
            status, headers, raw, _ = self.request("GET", "/api/thumbnail?url=" + quote("https://i.ytimg.com/vi/x/hq.jpg", safe=""))
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "image/png")
        self.assertEqual(raw[:4], b"\x89PNG")
        self.assertEqual(fetched.call_args[0][0], "https://i.ytimg.com/vi/x/hq.jpg")

    def test_bad_json_and_wrong_shapes(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/jobs", body=b"{not-json", headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        payload = json.loads(response.read().decode("utf-8"))
        conn.close()
        self.assertEqual(response.status, 400)
        self.assertEqual(payload["error"]["code"], "BAD_REQUEST")

        status, _headers, _raw, payload = self.request("POST", "/api/jobs", ["not", "an", "object"])
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "BAD_REQUEST")

    # ── Jobs ─────────────────────────────────────────────────────────────────

    def test_job_lifecycle_over_http(self):
        status, _headers, _raw, payload = self.request("POST", "/api/jobs", {"url": "https://example.com/watch?v=fast", "mode": "audio", "format": "mp3"})
        self.assertEqual(status, 202)
        self.assertTrue(payload["ok"])
        job_id = payload["job"]["id"]
        self.assertIn(payload["job"]["status"], ("queued", "running"))

        snapshot = self.wait_for_job(job_id)
        job = snapshot["job"]
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["progress"], 100.0)
        self.assertEqual(len(job["files"]), 1)
        self.assertTrue(Path(job["files"][0]).is_file())
        self.assertEqual([entry["message"] for entry in snapshot["logs"]], ["Made a file", "Saved File One", snapshot["logs"][-1]["message"]])
        self.assertEqual(snapshot["next_after"], snapshot["logs"][-1]["seq"])

        status, _headers, _raw, payload = self.request("GET", "/api/settings")
        self.assertEqual(payload["active_job_ids"], [])
        self.assertEqual(payload["recent"][0]["id"], job_id)
        self.assertEqual(payload["recent"][0]["status"], "completed")

        status, _headers, _raw, payload = self.request("POST", "/api/jobs", {"url": "https://example.com/watch?v=fast", "mode": "video", "format": "mp3", "quality": "1080p"})
        self.assertEqual(status, 202)
        job2 = self.wait_for_job(payload["job"]["id"])["job"]
        self.assertEqual(job2["status"], "completed")
        self.assertEqual(job2["format"], "mp4")
        self.assertEqual(job2["quality"], "1080p")

    def test_failed_job_over_http(self):
        status, _headers, _raw, payload = self.request("POST", "/api/jobs", {"url": "https://example.com/fail", "mode": "audio", "format": "mp3"})
        self.assertEqual(status, 202)
        job_id = payload["job"]["id"]
        snapshot = self.wait_for_job(job_id)
        job = snapshot["job"]
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["error"]["code"], "TEST_FAILURE")
        self.assertEqual(job["error"]["detail"], "test detail")
        self.assertEqual(snapshot["logs"][-1]["level"], "warn")
        self.assertIn("Technical detail: test detail", snapshot["logs"][-1]["message"])
        status, _headers, _raw, payload = self.request("GET", "/api/settings")
        self.assertEqual(payload["recent"][0]["status"], "failed")

    def test_batch_endpoint_creates_jobs_and_validates(self):
        items = [{"url": f"https://example.com/watch?v=fast-{i}", "mode": "audio", "format": "mp3"} for i in range(3)]
        status, _headers, _raw, payload = self.request("POST", "/api/jobs/batch", {"items": items})
        self.assertEqual(status, 202)
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["jobs"]), 3)
        ids = [entry["job"]["id"] for entry in payload["jobs"]]
        self.assertEqual(len(set(ids)), 3)
        for job_id in ids:
            self.assertEqual(self.wait_for_job(job_id)["job"]["status"], "completed")

        status, _headers, _raw, payload = self.request("GET", "/api/settings")
        self.assertEqual(payload["active_job_ids"], [])
        self.assertEqual(len(payload["recent"]), 3)

        # Every item is validated before anything starts.
        status, _headers, _raw, payload = self.request("POST", "/api/jobs/batch", {"items": [{"url": "https://example.com/a", "mode": "audio", "format": "mp3"}, {"url": "https://example.com/b", "mode": "audio", "format": "aiff"}]})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "INVALID_FORMAT")
        self.assertTrue(payload["error"]["title"].startswith("Link 2:"))

        status, _headers, _raw, payload = self.request("POST", "/api/jobs/batch", {"items": [{"url": "https://example.com/a", "mode": "audio", "format": "mp3"}, {"url": "https://example.com/a", "mode": "audio", "format": "mp3"}]})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "DUPLICATE_URL")
        self.assertEqual(payload["error"]["title"], "Duplicate link in batch")

        too_many = [{"url": f"https://example.com/{i}", "mode": "audio", "format": "mp3"} for i in range(6)]
        status, _headers, _raw, payload = self.request("POST", "/api/jobs/batch", {"items": too_many})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "INVALID_BATCH")

        status, _headers, _raw, payload = self.request("POST", "/api/jobs/batch", {})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "INVALID_BATCH")

        status, _headers, _raw, payload = self.request("POST", "/api/jobs/batch", {"items": items, "output_dir": 123})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "INVALID_OUTPUT_DIR")
        # None of the rejected batches created a job.
        status, _headers, _raw, payload = self.request("GET", "/api/settings")
        self.assertEqual(payload["active_job_ids"], [])
        self.assertEqual(len(payload["recent"]), 3)

    def test_conflict_and_cancel_over_http(self):
        items = [{"url": f"https://example.com/slow-{i}", "mode": "audio", "format": "mp3"} for i in range(5)]
        status, _headers, _raw, payload = self.request("POST", "/api/jobs/batch", {"items": items})
        self.assertEqual(status, 202)
        ids = [entry["job"]["id"] for entry in payload["jobs"]]
        self.assertEqual(len(ids), 5)
        self.assertTrue(self.slow_started.wait(2))
        self.assertTrue(self.wait_for_job(ids[0], statuses=("running",), timeout=2))

        status, _headers, _raw, payload = self.request("POST", "/api/jobs", {"url": "https://example.com/watch?v=fast", "mode": "audio", "format": "mp3"})
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "BATCH_LIMIT")
        self.assertIn("5", payload["error"]["title"])

        status, _headers, _raw, payload = self.request("POST", "/api/jobs", {"url": "https://example.com/watch?v=fast", "mode": "audio", "format": "aiff"})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "INVALID_FORMAT")

        status, _headers, _raw, payload = self.request("POST", f"/api/jobs/{ids[0]}/cancel")
        self.assertEqual(status, 200)
        self.assertTrue(payload["job"]["cancel_requested"])
        self.assertEqual(payload["job"]["message"], "Canceling…")

        snapshot = self.wait_for_job(ids[0], statuses=("canceled",))
        self.assertEqual(snapshot["job"]["message"], "Download canceled")
        self.assertIsNone(snapshot["job"]["error"])
        # The other four jobs keep running after one is cancelled.
        for job_id in ids[1:]:
            self.assertIn(self.request("GET", f"/api/jobs/{job_id}?after=0")[3]["job"]["status"], ("queued", "running"))

        for job_id in ids[1:]:
            status, _headers, _raw, payload = self.request("POST", f"/api/jobs/{job_id}/cancel")
            self.assertEqual(status, 200)
            self.wait_for_job(job_id, statuses=("canceled",))

        status, _headers, _raw, payload = self.request("GET", "/api/settings")
        self.assertEqual(payload["active_job_ids"], [])
        self.assertEqual(payload["recent"], [])

    def test_save_job_log_writes_file_and_handles_missing_job(self):
        status, _headers, _raw, payload = self.request("POST", "/api/jobs", {"url": "https://example.com/watch?v=fast", "mode": "audio", "format": "mp3"})
        self.assertEqual(status, 202)
        job_id = payload["job"]["id"]
        self.wait_for_job(job_id)
        status, _headers, _raw, payload = self.request("POST", f"/api/jobs/{job_id}/log", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        log_path = Path(payload["path"])
        self.assertTrue(log_path.is_file())
        self.assertEqual(log_path.parent, self.tmp / "logs")
        text = log_path.read_text(encoding="utf-8")
        self.assertIn("BoingBoing Downloader log", text)
        self.assertIn("Status: completed", text)
        self.assertIn("https://example.com/watch?v=fast", text)
        self.assertIn("Made a file", text)

        status, _headers, _raw, payload = self.request("POST", "/api/jobs/missing-job/log", {})
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "JOB_NOT_FOUND")

    def test_missing_jobs_and_reveal_errors(self):
        status, _headers, _raw, payload = self.request("GET", "/api/jobs/doesnotexist?after=0")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "JOB_NOT_FOUND")

        status, _headers, _raw, payload = self.request("POST", "/api/jobs/doesnotexist/cancel", {})
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "JOB_NOT_FOUND")

        status, _headers, _raw, payload = self.request("POST", "/api/reveal", {"folder": str(self.tmp / "missing-folder"), "file_path": str(self.tmp / "missing-dir" / "missing.mp3")})
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "FOLDER_NOT_FOUND")

        status, _headers, _raw, payload = self.request("GET", "/api/nope")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "NOT_FOUND")

    def test_clear_history(self):
        status, _headers, _raw, payload = self.request("POST", "/api/jobs", {"url": "https://example.com/watch?v=fast", "mode": "audio", "format": "mp3"})
        self.wait_for_job(payload["job"]["id"])
        self.assertEqual(len(self.store.recent()), 1)
        status, _headers, _raw, payload = self.request("POST", "/api/clear-history", {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["recent"], [])
        self.assertEqual(self.store.recent(), [])

    def test_old_shutdown_endpoint_is_removed(self):
        status, _headers, _raw, payload = self.request("POST", "/api/shutdown", {})
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
