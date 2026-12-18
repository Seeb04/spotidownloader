import http.client
import io
import json
import shutil
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import quote

import cadence.server as server_module

from cadence.config import ConfigStore
from cadence.downloader import clear_inspect_cache
from cadence.jobs import JobManager
from cadence.server import WebConfig, create_server
from cadence.web_worker import load_web_config


class WebApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cadence_web_api_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.job_root = self.tmp / "jobs"
        self.job_root.mkdir()
        self.store = ConfigStore(self.tmp / "config.json")
        self.store.set_output_dir(str(self.out))
        clear_inspect_cache()
        self.release = threading.Event()
        self.manager = JobManager(
            self.store,
            runner=self.runner,
            job_output_root=self.job_root,
            job_ttl_seconds=30,
            max_active_per_client=2,
        )
        self.config = WebConfig(
            allowed_origins=("http://127.0.0.1:3000", "https://*.vercel.app"),
            job_root=self.job_root,
            job_ttl_seconds=30,
            max_active_per_client=2,
        )
        self.server = create_server(0, store=self.store, manager=self.manager, web_config=self.config)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        clear_inspect_cache()

    def runner(self, ctx, opts):
        slug = opts["url"].rsplit("=", 1)[-1]
        if "hold" in slug:
            while not self.release.is_set():
                ctx.check_cancelled()
                time.sleep(0.01)
        out = Path(opts["output_dir"])
        if slug.startswith("special"):
            path = out / "Café #1's 100% Mix.mp3"
            path.write_bytes(b"special")
            ctx.add_file(str(path))
            return None
        if slug.startswith("multi"):
            ctx.set_fields(title="Mix: Café #1 100%")
            first = out / "Track A.mp3"
            second = out / "Café #2's 100%.mp3"
            first.write_bytes(b"a")
            second.write_bytes(b"b")
            ctx.add_file(str(first))
            ctx.add_file(str(second))
            return None
        if slug.startswith("outside"):
            outside = self.tmp / "outside.mp3"
            outside.write_bytes(b"outside")
            ctx.add_file(str(outside))
            return None
        path = out / f"{slug}.mp3"
        path.write_bytes(b"audio")
        ctx.add_file(str(path))
        return None

    def request(self, method, path, body=None, *, client="client-aaaa1111", origin=None, extra_headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        headers = {}
        if client is not None:
            headers["X-Client-Id"] = client
        if origin is not None:
            headers["Origin"] = origin
        if extra_headers:
            headers.update(extra_headers)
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

    def wait_for_job(self, job_id, client="client-aaaa1111", statuses=("completed", "failed", "canceled"), timeout=4.0):
        deadline = time.time() + timeout
        snapshot = None
        while time.time() < deadline:
            status, _headers, _raw, payload = self.request("GET", f"/api/jobs/{job_id}?after=0", client=client)
            self.assertEqual(status, 200)
            snapshot = payload
            if payload["job"]["status"] in statuses:
                return payload
            time.sleep(0.02)
        self.fail(f"job did not reach {statuses}: {snapshot}")

    def wait_active_empty(self, client="client-aaaa1111", timeout=4.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self.manager.active_job_ids_for(client):
                return
            time.sleep(0.01)
        self.fail("job stayed active")

    def wait_all_active_empty(self, timeout=4.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self.manager.active_job_ids():
                return
            time.sleep(0.01)
        self.fail("jobs stayed active")

    def create_and_finish(self, slug, client="client-aaaa1111"):
        status, _headers, _raw, payload = self.request(
            "POST",
            "/api/jobs",
            {"url": f"https://example.com/watch?v={slug}", "mode": "audio", "format": "mp3"},
            client=client,
        )
        self.assertEqual(status, 202)
        job_id = payload["job"]["id"]
        snapshot = self.wait_for_job(job_id, client=client)
        self.wait_active_empty(client)
        return job_id, snapshot

    def test_single_file_download_headers_and_body(self):
        job_id, snapshot = self.create_and_finish("fast")
        job = snapshot["job"]
        self.assertNotIn("output_dir", job)
        self.assertEqual(job["files"], ["fast.mp3"])
        download = job["download"]
        self.assertEqual(download["kind"], "file")
        self.assertEqual(download["filename"], "fast.mp3")
        self.assertEqual(download["count"], 1)
        self.assertTrue(download["url"].startswith(f"/api/jobs/{job_id}/download?token="))
        self.assertGreater(len(download["url"].split("token=", 1)[1]), 10)

        status, headers, raw, _payload = self.request("GET", download["url"], client=None)
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"audio")
        self.assertEqual(headers["content-type"], "application/octet-stream")
        self.assertEqual(headers["content-length"], "5")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertIn('attachment; filename="fast.mp3"', headers["content-disposition"])
        self.assertIn("filename*=UTF-8''fast.mp3", headers["content-disposition"])

        status, headers, raw, _payload = self.request("HEAD", download["url"], client=None)
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"")
        self.assertEqual(headers["content-length"], "5")

    def test_unicode_and_special_filenames_download_safely(self):
        _job_id, snapshot = self.create_and_finish("special1")
        filename = "Café #1's 100% Mix.mp3"
        download = snapshot["job"]["download"]
        self.assertEqual(download["filename"], filename)
        status, headers, raw, _payload = self.request("GET", download["url"], client=None)
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"special")
        self.assertNotIn("\r", headers["content-disposition"])
        self.assertNotIn("\n", headers["content-disposition"])
        self.assertIn(f"filename*=UTF-8''{quote(filename, safe='')}", headers["content-disposition"])
        fallback = headers["content-disposition"].split('filename="', 1)[1].split('"', 1)[0]
        self.assertTrue(fallback.isascii())
        self.assertNotIn("\\", fallback)

    def test_multi_file_job_download_is_zip(self):
        job_id, snapshot = self.create_and_finish("multi1")
        job = snapshot["job"]
        self.assertEqual(job["files"], ["Track A.mp3", "Café #2's 100%.mp3"])
        self.assertEqual(job["detail"], "2 files ready")
        download = job["download"]
        self.assertEqual(download["kind"], "zip")
        self.assertEqual(download["count"], 2)
        self.assertEqual(download["filename"], "Mix_ Café #1 100%.zip")
        status, headers, raw, _payload = self.request("GET", download["url"], client=None)
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "application/zip")
        self.assertIn(f"filename*=UTF-8''{quote('Mix_ Café #1 100%.zip', safe='')}", headers["content-disposition"])
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            self.assertEqual(sorted(archive.namelist()), sorted(["Track A.mp3", "Café #2's 100%.mp3"]))
            self.assertEqual(archive.read("Track A.mp3"), b"a")
            self.assertEqual(archive.read("Café #2's 100%.mp3"), b"b")

    def test_bad_token_and_expired_download_return_404(self):
        job_id, snapshot = self.create_and_finish("fast")
        url = snapshot["job"]["download"]["url"]
        tampered = url.rsplit("token=", 1)[0] + "token=not-the-token"
        status, _headers, _raw, payload = self.request("GET", tampered, client=None)
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "DOWNLOAD_NOT_FOUND")

        self.assertEqual(self.manager.cleanup_expired(now=time.time() + 31), 1)
        status, _headers, _raw, payload = self.request("GET", url, client=None)
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "DOWNLOAD_NOT_FOUND")
        status, _headers, _raw, payload = self.request("GET", f"/api/jobs/{job_id}?after=0", client="client-aaaa1111")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "JOB_NOT_FOUND")

    def test_web_snapshot_hides_paths_and_rejects_outside_files(self):
        job_id, snapshot = self.create_and_finish("fast")
        self.assertNotIn("output_dir", snapshot["job"])
        self.assertTrue(all("/" not in name and "\\" not in name for name in snapshot["job"]["files"]))
        self.assertEqual(self.manager.download_payload(job_id, "client-bbbb2222"), None)
        self.assertEqual(self.manager.prepare_download(job_id, "wrong"), None)

        outside_id, outside_snapshot = self.create_and_finish("outside1")
        self.assertNotIn("download", outside_snapshot["job"])
        self.assertIsNone(self.manager.download_payload(outside_id, "client-aaaa1111"))
        self.assertIsNone(self.manager.prepare_download(outside_id, "any-token"))

    def test_web_mode_isolates_jobs_by_client(self):
        status, _headers, _raw, payload = self.request(
            "POST",
            "/api/jobs",
            {"url": "https://example.com/watch?v=fast", "mode": "audio", "format": "mp3", "output_dir": str(self.tmp / "evil")},
            client="client-aaaa1111",
        )
        self.assertEqual(status, 202)
        job_id = payload["job"]["id"]
        self.wait_for_job(job_id, client="client-aaaa1111")
        self.assertFalse((self.tmp / "evil").exists())
        self.assertTrue((self.job_root / job_id).exists())

        status, _headers, _raw, payload = self.request("GET", f"/api/jobs/{job_id}?after=0", client="client-bbbb2222")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "JOB_NOT_FOUND")

        status, _headers, _raw, payload = self.request("POST", f"/api/jobs/{job_id}/cancel", {}, client="client-bbbb2222")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "JOB_NOT_FOUND")

        status, _headers, _raw, payload = self.request("GET", "/api/settings", client="client-bbbb2222")
        self.assertEqual(status, 200)
        self.assertEqual(payload["active_job_ids"], [])
        self.assertEqual(payload["recent"], [])
        self.assertEqual(payload["output_dir"], "")
        self.assertEqual(payload["destination_choice"], "ask")

    def test_web_mode_disables_desktop_routes(self):
        requests = [
            ("POST", "/api/pick-folder", {}),
            ("POST", "/api/reveal", {}),
            ("POST", "/api/settings", {"output_dir": str(self.out)}),
            ("POST", "/api/settings/reset", {}),
            ("POST", "/api/clear-history", {}),
            ("POST", "/api/jobs/nope/log", {}),
        ]
        for method, path, body in requests:
            with self.subTest(path=path):
                status, _headers, _raw, payload = self.request(method, path, body)
                self.assertEqual(status, 404)
                self.assertEqual(payload["error"]["code"], "NOT_FOUND")

    def test_web_mode_cors_preflight_and_client_header(self):
        self.assertTrue(self.config.origin_allowed("http://127.0.0.1:3000"))
        self.assertTrue(self.config.origin_allowed("https://preview-abc.vercel.app"))
        self.assertFalse(self.config.origin_allowed("https://evil.example"))
        self.assertFalse(self.config.origin_allowed("https://vercel.app.evil.example"))

        status, headers, raw, _payload = self.request(
            "OPTIONS",
            "/api/inspect",
            client=None,
            origin="http://127.0.0.1:3000",
            extra_headers={"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "Content-Type, X-Client-Id"},
        )
        self.assertEqual(status, 204)
        self.assertEqual(raw, b"")
        self.assertEqual(headers["access-control-allow-origin"], "http://127.0.0.1:3000")
        self.assertIn("POST", headers["access-control-allow-methods"])
        self.assertIn("X-Client-Id", headers["access-control-allow-headers"])
        self.assertEqual(headers["vary"], "Origin")

        status, headers, _raw, payload = self.request("GET", "/api/health", client=None, origin="https://preview-abc.vercel.app")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertNotIn("output_dir", payload)
        self.assertEqual(headers["access-control-allow-origin"], "https://preview-abc.vercel.app")

        status, headers, _raw, _payload = self.request("GET", "/api/health", client=None, origin="https://evil.example")
        self.assertEqual(status, 200)
        self.assertNotIn("access-control-allow-origin", headers)

        status, _headers, _raw, payload = self.request("GET", "/api/settings", client=None)
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "CLIENT_ID_REQUIRED")
        status, _headers, _raw, payload = self.request("GET", "/api/settings", client="bad client")
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "CLIENT_ID_REQUIRED")

    def test_web_mode_per_client_limit_and_global_limit(self):
        for index in range(2):
            status, _headers, _raw, payload = self.request(
                "POST",
                "/api/jobs",
                {"url": f"https://example.com/watch?v=hold-a{index}", "mode": "audio", "format": "mp3"},
                client="client-aaaa1111",
            )
            self.assertEqual(status, 202)
        status, _headers, _raw, payload = self.request(
            "POST",
            "/api/jobs",
            {"url": "https://example.com/watch?v=hold-a2", "mode": "audio", "format": "mp3"},
            client="client-aaaa1111",
        )
        self.assertEqual(status, 429)
        self.assertEqual(payload["error"]["code"], "CLIENT_LIMIT")

        status, _headers, _raw, payload = self.request(
            "POST",
            "/api/jobs",
            {"url": "https://example.com/watch?v=hold-b0", "mode": "audio", "format": "mp3"},
            client="client-bbbb2222",
        )
        self.assertEqual(status, 202)
        status, _headers, _raw, payload = self.request(
            "POST",
            "/api/jobs",
            {"url": "https://example.com/watch?v=hold-b1", "mode": "audio", "format": "mp3"},
            client="client-bbbb2222",
        )
        self.assertEqual(status, 202)
        status, _headers, _raw, payload = self.request(
            "POST",
            "/api/jobs",
            {"url": "https://example.com/watch?v=hold-c0", "mode": "audio", "format": "mp3"},
            client="client-cccc3333",
        )
        self.assertEqual(status, 202)
        # Five active jobs now fill the global capacity.
        status, _headers, _raw, payload = self.request(
            "POST",
            "/api/jobs",
            {"url": "https://example.com/watch?v=hold-d0", "mode": "audio", "format": "mp3"},
            client="client-dddd4444",
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "BATCH_LIMIT")
        self.release.set()
        self.wait_all_active_empty()

    def test_web_worker_env_config(self):
        defaults = load_web_config({})
        self.assertEqual(defaults.allowed_origins, ("http://127.0.0.1:3000", "http://localhost:3000"))
        self.assertEqual(defaults.job_ttl_seconds, 1800)
        self.assertEqual(defaults.max_active_per_client, 2)
        self.assertEqual(defaults.inspect_rate_limit, 30)
        self.assertEqual(defaults.jobs_rate_limit, 10)
        self.assertEqual(defaults.thumbnail_rate_limit, 120)
        self.assertEqual(defaults.rate_window_seconds, 60.0)
        self.assertEqual(defaults.max_stored_bytes, 2 * 1024 * 1024 * 1024)
        custom = load_web_config(
            {
                "ALLOWED_ORIGINS": "https://ninaman.vercel.app, https://*.vercel.app",
                "JOB_ROOT": str(self.tmp / "custom-root"),
                "JOB_TTL_SECONDS": "600",
                "MAX_ACTIVE_PER_CLIENT": "1",
                "INSPECT_RATE_LIMIT": "7",
                "JOBS_RATE_LIMIT": "3",
                "THUMBNAIL_RATE_LIMIT": "11",
                "MAX_STORED_BYTES": "1024",
            }
        )
        self.assertEqual(custom.allowed_origins, ("https://ninaman.vercel.app", "https://*.vercel.app"))
        self.assertEqual(custom.job_root, self.tmp / "custom-root")
        self.assertEqual(custom.job_ttl_seconds, 600)
        self.assertEqual(custom.max_active_per_client, 1)
        self.assertEqual(custom.inspect_rate_limit, 7)
        self.assertEqual(custom.jobs_rate_limit, 3)
        self.assertEqual(custom.thumbnail_rate_limit, 11)
        self.assertEqual(custom.max_stored_bytes, 1024)

    def test_rate_limits_by_ip_and_reset_after_window(self):
        clock = [100.0]
        with mock.patch.object(server_module.time, "monotonic", side_effect=lambda: clock[0]):
            for _ in range(30):
                status, _headers, _raw, payload = self.request("POST", "/api/inspect", {}, client="client-inspect1")
                self.assertEqual(status, 400)
                self.assertEqual(payload["error"]["code"], "INVALID_URL")
            status, _headers, _raw, payload = self.request("POST", "/api/inspect", {}, client="client-inspect1")
            self.assertEqual(status, 429)
            self.assertEqual(payload["error"]["code"], "RATE_LIMITED")
            self.assertEqual(payload["error"]["title"], "Slow down for a moment and try again.")
            # Rotating the client id does not bypass the IP limit.
            status, _headers, _raw, payload = self.request("POST", "/api/inspect", {}, client="client-other111")
            self.assertEqual(status, 429)
            self.assertEqual(payload["error"]["code"], "RATE_LIMITED")
            # A different forwarded client IP is not affected.
            status, _headers, _raw, payload = self.request(
                "POST",
                "/api/inspect",
                {},
                client="client-other111",
                extra_headers={"X-Forwarded-For": "198.51.100.7"},
            )
            self.assertEqual(status, 400)
            self.assertEqual(payload["error"]["code"], "INVALID_URL")
            # After the window the original IP is allowed again.
            clock[0] = 161.0
            status, _headers, _raw, payload = self.request("POST", "/api/inspect", {}, client="client-inspect1")
            self.assertEqual(status, 400)
            self.assertEqual(payload["error"]["code"], "INVALID_URL")

            for _ in range(10):
                status, _headers, _raw, payload = self.request("POST", "/api/jobs", {}, client="client-jobs1111")
                self.assertEqual(status, 400)
                self.assertEqual(payload["error"]["code"], "INVALID_URL")
            status, _headers, _raw, payload = self.request("POST", "/api/jobs/batch", {"items": []}, client="client-jobs1111")
            self.assertEqual(status, 429)
            self.assertEqual(payload["error"]["code"], "RATE_LIMITED")
            self.assertEqual(payload["error"]["title"], "Slow down for a moment and try again.")

    def test_thumbnail_rejects_untrusted_hosts_and_rate_limits(self):
        for url in ["https://example.com/image.jpg", "http://127.0.0.1:9/secret", "file:///etc/passwd"]:
            with self.subTest(url=url):
                status, _headers, _raw, payload = self.request("GET", f"/api/thumbnail?url={quote(url, safe='')}", client=None)
                self.assertEqual(status, 400)
                self.assertEqual(payload["error"]["code"], "INVALID_THUMBNAIL_URL")

        allowed = quote("https://i.ytimg.com/vi/demo/hqdefault.jpg", safe="")
        with mock.patch.object(server_module, "fetch_image", return_value=(b"image", "image/jpeg")):
            statuses = [
                self.request("GET", f"/api/thumbnail?url={allowed}", client=None)[0]
                for _ in range(121)
            ]
        self.assertEqual(statuses[:120], [200] * 120)
        self.assertEqual(statuses[120], 429)

    def test_web_mode_allows_batch_of_three_when_idle(self):
        items = [
            {"url": f"https://example.com/watch?v=hold-batch-{index}", "mode": "audio", "format": "mp3"}
            for index in range(3)
        ]
        status, _headers, _raw, payload = self.request("POST", "/api/jobs/batch", {"items": items}, client="client-batch111")
        self.assertEqual(status, 202)
        self.assertEqual(len(payload["jobs"]), 3)
        # While that batch is active the per-client cap still blocks extra work.
        status, _headers, _raw, payload = self.request(
            "POST",
            "/api/jobs",
            {"url": "https://example.com/watch?v=hold-extra", "mode": "audio", "format": "mp3"},
            client="client-batch111",
        )
        self.assertEqual(status, 429)
        self.assertEqual(payload["error"]["code"], "CLIENT_LIMIT")
        self.release.set()
        self.wait_all_active_empty()


if __name__ == "__main__":
    unittest.main()
