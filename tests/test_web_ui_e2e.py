import functools
import http.server
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cadence.config import ConfigStore
from cadence.errors import AppError
from cadence.jobs import JobManager
from cadence import server as server_module
from cadence.server import WebConfig, create_server

try:
    from playwright.sync_api import sync_playwright
except Exception:  # pragma: no cover - optional dependency
    sync_playwright = None

HAS_PLAYWRIGHT = sync_playwright is not None
HAS_NODE = shutil.which("node") is not None
ROOT = Path(__file__).resolve().parent.parent


def tag_from_url(url):
    values = parse_qs(urlsplit(url).query).get("v") or ["item"]
    return values[0]


def fake_inspect(url):
    tag = tag_from_url(url)
    return {
        "url": url,
        "title": f"Test Track {tag}",
        "creator": "Test Artist",
        "source": "web",
        "source_label": "YouTube",
        "kind": "video",
        "kind_label": "Video",
        "explicit": False,
        "duration": 60,
        "thumbnail_url": "",
        "item_count": 1,
        "items": [],
    }


class QuietStaticHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return


@unittest.skipUnless(HAS_PLAYWRIGHT and HAS_NODE, "Playwright and Node are required for web UI end-to-end tests")
class WebUiE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cadence_web_e2e_"))
        cls.job_root = cls.tmp / "jobs"
        cls.job_root.mkdir()
        cls.attempts = {}
        cls.attempt_lock = threading.Lock()
        cls.old_inspect = server_module.inspect_link
        server_module.inspect_link = fake_inspect

        cls.static_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), QuietStaticHandler)
        cls.static_port = cls.static_server.server_address[1]
        cls.site_origin = f"http://127.0.0.1:{cls.static_port}"
        handler = functools.partial(QuietStaticHandler, directory=str(cls.tmp / "public"))
        cls.static_server.RequestHandlerClass = handler

        cls.store = ConfigStore(cls.tmp / "config.json")
        cls.manager = JobManager(
            cls.store,
            runner=cls.runner,
            job_output_root=cls.job_root,
            job_ttl_seconds=1800,
            max_active_per_client=2,
        )
        cls.config = WebConfig(
            allowed_origins=(cls.site_origin,),
            job_root=cls.job_root,
            job_ttl_seconds=1800,
            max_active_per_client=2,
            inspect_rate_limit=30,
            jobs_rate_limit=2,
            rate_window_seconds=60.0,
            max_stored_bytes=2 * 1024 * 1024 * 1024,
        )
        cls.worker = create_server(0, store=cls.store, manager=cls.manager, web_config=cls.config)
        cls.api_port = cls.worker.server_address[1]
        cls.api_origin = f"http://127.0.0.1:{cls.api_port}"

        env = os.environ.copy()
        env["NINAMAN_OUTPUT_DIR"] = str(cls.tmp / "public")
        env["NINAMAN_API_URL"] = cls.api_origin
        built = subprocess.run(
            ["node", "scripts/build_web.mjs"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if built.returncode != 0:
            raise RuntimeError(f"web build failed: {built.stderr}")

        cls.static_thread = threading.Thread(target=cls.static_server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        cls.worker_thread = threading.Thread(target=cls.worker.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        cls.static_thread.start()
        cls.worker_thread.start()

        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.browser.close()
        finally:
            cls.playwright.stop()
            cls.worker.shutdown()
            cls.worker.server_close()
            cls.worker_thread.join(timeout=2)
            cls.static_server.shutdown()
            cls.static_server.server_close()
            cls.static_thread.join(timeout=2)
            server_module.inspect_link = cls.old_inspect
            shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def runner(cls, ctx, opts):
        tag = tag_from_url(opts["url"])
        if "failonce" in tag:
            with cls.attempt_lock:
                attempts = cls.attempts.get(opts["url"], 0) + 1
                cls.attempts[opts["url"]] = attempts
            if attempts == 1:
                raise AppError("TEST_FAILURE", "The test failed", "Nothing was saved.", "Try again.", detail="raw detail", status=502)
        title = f"Test Track {tag}"
        ctx.log("info", f"Starting {title}")
        ctx.set_fields(title=title, creator="Test Artist")
        ctx.set_stage("downloading", 40, "Downloading audio", "Halfway")
        path = Path(opts["output_dir"]) / f"NinamanInititated - {title}.mp3"
        path.write_bytes(f"audio-{tag}".encode("utf-8"))
        ctx.add_file(str(path))
        ctx.log("success", f"Saved {title}")
        return None

    def setUp(self):
        with self.worker._rate_lock:
            self.worker._rate_events.clear()
        self.context = self.browser.new_context(viewport={"width": 1360, "height": 950}, accept_downloads=True)
        self.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=self.site_origin)
        self.page = self.context.new_page()
        self.page_errors = []
        self.console_errors = []
        self.page.on("pageerror", lambda exc: self.page_errors.append(str(exc)))
        self.page.on("console", self._on_console)

    def tearDown(self):
        self.context.close()

    def _on_console(self, msg):
        if msg.type != "error":
            return
        text = msg.text
        if "Failed to load resource" in text or "net::ERR_FAILED" in text:
            return
        self.console_errors.append(text)

    def assert_no_js_errors(self):
        self.assertEqual(self.page_errors, [])
        self.assertEqual(self.console_errors, [])

    def open_app(self):
        self.page.goto(self.site_origin + "/")
        self.page.wait_for_selector("#inspect-btn")
        self.page.wait_for_function("() => document.querySelector('#history-empty') !== null")

    def inspect(self, tag):
        self.page.fill("#url-input", f"https://example.com/watch?v={tag}")
        self.page.click("#inspect-btn")
        self.page.wait_for_function(
            "t => document.querySelector('#preview-card').dataset.state === 'loaded' && document.querySelector('#preview-title').textContent.includes(t)",
            arg=f"Test Track {tag}",
        )

    def wait_single_download_ready(self):
        self.page.wait_for_selector("#download-file-btn:not([hidden])", timeout=8000)

    def save_download(self, selector):
        with self.page.expect_download(timeout=8000) as info:
            self.page.click(selector)
        download = info.value
        return download.suggested_filename, Path(download.path()).read_bytes()

    def test_single_download_logs_and_local_history(self):
        self.open_app()
        self.assertEqual(self.page.locator("#output-folder-path, #destination-prompt, #browse-btn, #open-folder-btn").count(), 0)
        self.inspect("single1")
        self.assertEqual(self.page.locator("#save-to, #destination-input").count(), 0)
        self.page.click("#download-btn")
        self.wait_single_download_ready()
        filename, data = self.save_download("#download-file-btn")
        self.assertEqual(filename, "NinamanInititated - Test Track single1.mp3")
        self.assertEqual(data, b"audio-single1")

        self.page.click("#log-details summary")
        self.page.click("#copy-log-btn")
        self.page.wait_for_selector(".toast:has-text('Log copied.')")
        clipboard = self.page.evaluate("() => navigator.clipboard.readText()")
        self.assertIn("Ninaman Downloader log", clipboard)
        self.assertIn("Starting Test Track single1", clipboard)
        self.assertNotIn("Output folder:", clipboard)

        log_name, log_data = self.save_download("#save-log-btn")
        self.assertTrue(log_name.startswith("NinamanDownloader-log-"))
        self.assertTrue(log_name.endswith(".log"))
        self.assertIn("Ninaman Downloader log", log_data.decode("utf-8"))
        self.assertIn("Saved Test Track single1", log_data.decode("utf-8"))
        self.assertIn("Log saved:", self.page.locator(".toast").last.inner_text())

        self.page.wait_for_selector("#history-list .history-item")
        self.assertIn("Test Track single1", self.page.locator("#history-list .history-item").first.inner_text())
        self.page.reload()
        self.page.wait_for_selector("#history-list .history-item")
        self.assertIn("Test Track single1", self.page.locator("#history-list .history-item").first.inner_text())
        self.page.click("#clear-history-btn")
        self.page.wait_for_selector("#history-empty:not([hidden])")
        self.assertEqual(self.page.locator("#history-list .history-item").count(), 0)
        self.page.reload()
        self.page.wait_for_selector("#history-empty:not([hidden])")
        self.assertEqual(self.page.locator("#history-list .history-item").count(), 0)
        self.assert_no_js_errors()

    def test_batch_three_links_download(self):
        self.open_app()
        self.page.click("#link-plus-btn")
        self.page.wait_for_selector("#link-more-menu:not([hidden])")
        self.page.click("#batch-start-btn")
        self.page.wait_for_selector("#batch-panel:not([hidden])")
        self.page.click("#batch-add-btn")
        slots = self.page.locator(".batch-slot")
        self.assertEqual(slots.count(), 3)
        for index, tag in enumerate(["batch1", "batch2", "batch3"]):
            slot = slots.nth(index)
            slot.locator("input[type=url]").fill(f"https://example.com/watch?v={tag}")
            slot.locator(".slot-inspect-btn").click()
        self.page.wait_for_function(
            "() => [...document.querySelectorAll('.batch-slot')].every(el => el.dataset.state === 'loaded')"
        )
        self.page.click("#batch-download-btn")
        self.page.wait_for_function(
            "() => document.querySelectorAll('.batch-job').length === 3 && [...document.querySelectorAll('.batch-job')].every(card => card.dataset.status === 'completed')",
            timeout=8000,
        )
        cards = self.page.locator(".batch-job")
        found = {}
        for index in range(3):
            with self.page.expect_download(timeout=8000) as info:
                cards.nth(index).locator(".btn-primary:not([hidden])").click()
            download = info.value
            found[download.suggested_filename] = Path(download.path()).read_bytes()
        self.assertEqual(
            found,
            {
                "NinamanInititated - Test Track batch1.mp3": b"audio-batch1",
                "NinamanInititated - Test Track batch2.mp3": b"audio-batch2",
                "NinamanInititated - Test Track batch3.mp3": b"audio-batch3",
            },
        )
        self.assertEqual(self.page.locator("#batch-browse-btn, #batch-destination-path").count(), 0)
        self.assert_no_js_errors()

    def test_failed_job_hides_download_and_retry_succeeds(self):
        self.open_app()
        self.inspect("failonce1")
        self.page.click("#download-btn")
        self.page.wait_for_selector("#retry-btn:not([hidden])", timeout=8000)
        self.assertFalse(self.page.is_visible("#download-file-btn"))
        self.assertIn("The test failed", self.page.locator("#job-error").inner_text())
        self.page.click("#retry-btn")
        self.wait_single_download_ready()
        filename, data = self.save_download("#download-file-btn")
        self.assertEqual(filename, "NinamanInititated - Test Track failonce1.mp3")
        self.assertEqual(data, b"audio-failonce1")
        self.assert_no_js_errors()

    def test_worker_unreachable_shows_plain_error(self):
        self.page.route(f"{self.api_origin}/**", lambda route: route.abort())
        self.page.goto(self.site_origin + "/")
        self.page.wait_for_selector("#link-alert:not([hidden])")
        self.assertIn("Ninaman Downloader isn't responding", self.page.locator("#link-alert-title").inner_text())
        self.assertIn("download server didn't answer", self.page.locator("#link-alert-message").inner_text())
        self.assertEqual(self.page.locator("#output-folder-path, #destination-prompt, #browse-btn").count(), 0)
        self.assert_no_js_errors()

    def test_rate_limit_error_is_plain_toast(self):
        self.open_app()
        self.inspect("rate1")
        for expected_history in (1, 2):
            self.page.click("#download-btn")
            self.wait_single_download_ready()
            self.page.wait_for_function(
                "count => document.querySelectorAll('#history-list .history-item').length === count",
                arg=expected_history,
                timeout=8000,
            )
            self.page.wait_for_function("() => document.querySelector('#state-pill-text').textContent.trim() === 'Complete'")
        self.page.click("#download-btn")
        self.page.wait_for_selector("#download-error:not([hidden])", timeout=5000)
        self.assertEqual(self.page.locator("#download-error-title").inner_text().strip(), "Slow down for a moment and try again.")
        self.assertIn("Too many requests", self.page.locator("#download-error-message").inner_text())
        self.page.wait_for_selector(".toast:has-text('Too many requests')")
        self.assertEqual(self.page.locator("#history-list .history-item").count(), 2)
        self.assert_no_js_errors()

    def test_expired_download_shows_plain_toast(self):
        self.open_app()
        self.inspect("expire1")
        self.page.click("#download-btn")
        self.wait_single_download_ready()
        self.manager.cleanup_expired(now=time.time() + 1801)
        self.page.click("#download-file-btn")
        self.page.wait_for_selector(".toast:has-text('That download is no longer available')", timeout=5000)
        self.assertEqual(self.page.url, self.site_origin + "/")
        self.assertTrue(self.page.is_visible("#inspect-btn"))
        self.assert_no_js_errors()

    def test_responsive_layout_and_no_folder_controls(self):
        self.open_app()
        self.inspect("layout1")
        for width, height in [(1360, 950), (900, 800), (390, 844)]:
            self.page.set_viewport_size({"width": width, "height": height})
            self.page.wait_for_timeout(120)
            overflow = self.page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            self.assertLessEqual(overflow, 1, f"horizontal overflow at {width}px")
            self.assertEqual(self.page.locator("#output-folder-path, #destination-prompt, #browse-btn, #batch-browse-btn, #open-folder-btn").count(), 0)
        self.assert_no_js_errors()


if __name__ == "__main__":
    unittest.main()
