import http.client
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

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
        path = Path(opts["output_dir"]) / f"{slug}.mp3"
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

    def test_web_worker_env_config(self):
        defaults = load_web_config({})
        self.assertEqual(defaults.allowed_origins, ("http://127.0.0.1:3000", "http://localhost:3000"))
        self.assertEqual(defaults.job_ttl_seconds, 1800)
        self.assertEqual(defaults.max_active_per_client, 2)
        custom = load_web_config(
            {
                "ALLOWED_ORIGINS": "https://ninaman.vercel.app, https://*.vercel.app",
                "JOB_ROOT": str(self.tmp / "custom-root"),
                "JOB_TTL_SECONDS": "600",
                "MAX_ACTIVE_PER_CLIENT": "1",
            }
        )
        self.assertEqual(custom.allowed_origins, ("https://ninaman.vercel.app", "https://*.vercel.app"))
        self.assertEqual(custom.job_root, self.tmp / "custom-root")
        self.assertEqual(custom.job_ttl_seconds, 600)
        self.assertEqual(custom.max_active_per_client, 1)


if __name__ == "__main__":
    unittest.main()
