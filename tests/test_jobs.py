import shutil
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import cadence.jobs as jobs_module
from cadence.config import ConfigStore
from cadence.downloader import _remember_inspect, clear_inspect_cache
from cadence.errors import AppError, DownloadCancelled
from cadence.jobs import MAX_ACTIVE_JOBS, JobManager


def wait_until(predicate, timeout=4.0, interval=0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return predicate()


class JobManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cadence_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.store = ConfigStore(self.tmp / "config.json")
        self.store.set_output_dir(str(self.out))
        clear_inspect_cache()

    def tearDown(self):
        clear_inspect_cache()

    def make_manager(self, runner):
        return JobManager(self.store, runner=runner)

    def test_successful_job_lifecycle_logs_and_history(self):
        def runner(ctx, opts):
            ctx.set_stage("fetching", 3, "Fetching details", "Checking the link", indeterminate=True)
            ctx.set_items(
                [{"index": 0, "title": "Test Song", "subtitle": "Tester", "duration": 42, "status": "pending", "status_label": "Waiting", "progress": 0}],
                total_items=1,
                current_item=0,
            )
            ctx.log("info", "Started test work")
            ctx.set_context(current_item=0, total_items=1)
            ctx.set_fields(title="Test Song", creator="Tester")
            ctx.set_stage("downloading", 40, "Downloading audio", "Test Song")
            ctx.set_transfer(500, 1000, 250, 2)
            ctx.update_item(0, status="downloading", status_label="Downloading", progress=50)
            ctx.log("info", "Halfway")
            path = Path(opts["output_dir"]) / "Test Song.mp3"
            path.write_bytes(b"audio")
            ctx.add_file(str(path))
            ctx.update_item(0, status="done", status_label="Saved", progress=100)
            ctx.set_transfer(None, None, None, None)
            ctx.log("success", "Saved Test Song")
            return None

        manager = self.make_manager(runner)
        job = manager.create_job(url="https://example.com/watch?v=1", mode="audio", format="mp3")
        self.assertEqual(job["status"], "queued")
        snapshot = wait_until(lambda: (lambda s: s if s["job"]["status"] == "completed" else None)(manager.get_job(job["id"], after=0)))
        self.assertIsNotNone(snapshot, "job did not complete")
        final_job = snapshot["job"]
        self.assertEqual(final_job["status"], "completed")
        self.assertEqual(final_job["progress"], 100.0)
        self.assertEqual(final_job["message"], "Download complete")
        self.assertIn("Test Song.mp3", final_job["detail"])
        self.assertEqual(final_job["title"], "Test Song")
        self.assertEqual(final_job["creator"], "Tester")
        self.assertEqual(final_job["files"], [str(self.out / "Test Song.mp3")])
        self.assertEqual(final_job["items"][0]["status"], "done")
        self.assertEqual(final_job["items"][0]["progress"], 100.0)
        self.assertFalse(final_job["indeterminate"])
        self.assertIsNone(final_job["bytes_downloaded"])
        self.assertEqual([log["message"] for log in snapshot["logs"]][:2], ["Started test work", "Halfway"])
        self.assertEqual(snapshot["next_after"], snapshot["logs"][-1]["seq"])

        # Logs are incremental.
        later = manager.get_job(job["id"], after=snapshot["next_after"])
        self.assertEqual(later["logs"], [])
        self.assertEqual(later["next_after"], snapshot["next_after"])

        # History and active pointer are updated.
        recent = self.store.recent()
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["title"], "Test Song")
        self.assertEqual(recent[0]["status"], "completed")
        self.assertEqual(manager.active_job_ids(), [])
        self.assertEqual(manager.get_logs(job["id"])[-1]["level"], "success")

    def test_web_jobs_use_temp_dirs_and_cleanup_expired(self):
        active_started = threading.Event()
        release_active = threading.Event()

        def runner(ctx, opts):
            slug = opts["url"].rsplit("=", 1)[-1]
            if slug == "active":
                active_started.set()
                while not release_active.is_set():
                    ctx.check_cancelled()
                    time.sleep(0.01)
            if slug == "done-multi":
                first = Path(opts["output_dir"]) / "One.mp3"
                second = Path(opts["output_dir"]) / "Two.mp3"
                first.write_bytes(b"audio")
                second.write_bytes(b"more")
                ctx.add_file(str(first))
                ctx.add_file(str(second))
                return None
            path = Path(opts["output_dir"]) / "One.mp3"
            path.write_bytes(b"audio")
            ctx.add_file(str(path))
            return None

        root = self.tmp / "jobs"
        root.mkdir()
        manager = JobManager(
            self.store,
            runner=runner,
            job_output_root=root,
            job_ttl_seconds=30,
            max_active_per_client=2,
        )

        job = manager.create_job(
            url="https://example.com/watch?v=done-one",
            mode="audio",
            format="mp3",
            output_dir=str(self.out),
            client_id="client-aaaa1111",
        )
        self.assertEqual(Path(job["output_dir"]), (root / job["id"]).resolve())
        self.assertNotEqual(Path(job["output_dir"]), self.out.resolve())
        final = wait_until(lambda: (lambda s: s if s["job"]["status"] == "completed" else None)(manager.get_job(job["id"], 0, client_id="client-aaaa1111")))
        self.assertIsNotNone(final)
        self.assertEqual(final["job"]["detail"], "One.mp3")
        self.assertEqual(self.store.recent(), [])
        self.assertTrue((root / job["id"] / "One.mp3").exists())

        multi = manager.create_job(url="https://example.com/watch?v=done-multi", mode="audio", format="mp3", client_id="client-aaaa1111")
        multi_final = wait_until(lambda: (lambda s: s if s["job"]["status"] == "completed" else None)(manager.get_job(multi["id"], 0, client_id="client-aaaa1111")))
        self.assertIsNotNone(multi_final)
        self.assertEqual(multi_final["job"]["detail"], "2 files ready")

        active = manager.create_job(url="https://example.com/watch?v=active", mode="audio", format="mp3", client_id="client-aaaa1111")
        self.assertTrue(active_started.wait(2))
        removed = manager.cleanup_expired(now=time.time() + 31)
        self.assertEqual(removed, 2)
        self.assertFalse((root / job["id"]).exists())
        self.assertFalse((root / multi["id"]).exists())
        self.assertIsNotNone(manager.get_job(active["id"], 0, client_id="client-aaaa1111"))
        self.assertTrue((root / active["id"]).exists())
        release_active.set()
        active_final = wait_until(lambda: (lambda s: s if s["job"]["status"] == "completed" else None)(manager.get_job(active["id"], 0, client_id="client-aaaa1111")))
        self.assertIsNotNone(active_final)
        self.assertEqual(manager.cleanup_expired(now=time.time() + 31), 1)
        self.assertFalse((root / active["id"]).exists())

    def test_cleanup_orphan_job_dirs_removes_leftovers_only(self):
        def runner(ctx, opts):
            path = Path(opts["output_dir"]) / "kept.mp3"
            path.write_bytes(b"ok")
            ctx.add_file(str(path))
            return None

        root = self.tmp / "orphan-jobs"
        root.mkdir()
        orphan = root / "orphan123"
        orphan.mkdir()
        (orphan / "stale.mp3").write_bytes(b"stale")
        manager = JobManager(self.store, runner=runner, job_output_root=root, job_ttl_seconds=30)
        job = manager.create_job(url="https://example.com/watch?v=keep", mode="audio", format="mp3", client_id="client-aaaa1111")
        final = wait_until(lambda: manager.get_job(job["id"], 0, client_id="client-aaaa1111") if manager.get_job(job["id"], 0, client_id="client-aaaa1111")["job"]["status"] == "completed" else None)
        self.assertIsNotNone(final)
        self.assertEqual(manager.cleanup_orphan_job_dirs(), 1)
        self.assertFalse(orphan.exists())
        self.assertTrue((root / job["id"]).exists())
        self.assertIsNotNone(manager.get_job(job["id"], 0, client_id="client-aaaa1111"))

    def test_canceled_web_job_does_not_promise_downloads(self):
        started = threading.Event()

        def runner(ctx, opts):
            path = Path(opts["output_dir"]) / "partial.mp3"
            path.write_bytes(b"partial")
            ctx.add_file(str(path))
            started.set()
            while True:
                ctx.check_cancelled()
                time.sleep(0.01)

        root = self.tmp / "cancel-jobs"
        root.mkdir()
        manager = JobManager(self.store, runner=runner, job_output_root=root, job_ttl_seconds=30)
        job = manager.create_job(url="https://example.com/watch?v=partial", mode="audio", format="mp3", client_id="client-aaaa1111")
        self.assertTrue(started.wait(2))
        manager.cancel_job(job["id"], client_id="client-aaaa1111")
        final = wait_until(lambda: manager.get_job(job["id"], 0, client_id="client-aaaa1111") if manager.get_job(job["id"], 0, client_id="client-aaaa1111")["job"]["status"] == "canceled" and not manager.active_job_ids() else None)
        self.assertIsNotNone(final)
        self.assertNotIn("ready to download", final["job"]["detail"].lower())
        self.assertIsNone(manager.download_payload(job["id"], "client-aaaa1111"))

    def test_batch_directory_failure_rolls_back_prepared_jobs(self):
        def runner(ctx, opts):
            path = Path(opts["output_dir"]) / "file.mp3"
            path.write_bytes(b"x")
            ctx.add_file(str(path))
            return None

        root = self.tmp / "rollback-jobs"
        root.mkdir()
        manager = JobManager(self.store, runner=runner, job_output_root=root, job_ttl_seconds=30)
        original = jobs_module._prepare_output_dir
        calls = {"count": 0}

        def fail_second(raw, fallback):
            calls["count"] += 1
            if calls["count"] == 2:
                raise AppError("OUTPUT_UNAVAILABLE", "Can't use folder", "Disk unavailable", "Try again")
            return original(raw, fallback)

        items = [{"url": f"https://example.com/watch?v=rb-{index}", "mode": "audio", "format": "mp3"} for index in range(2)]
        with mock.patch.object(jobs_module, "_prepare_output_dir", side_effect=fail_second):
            with self.assertRaises(AppError) as ctx:
                manager.create_batch_jobs(items, client_id="client-aaaa1111")
        self.assertEqual(ctx.exception.code, "OUTPUT_UNAVAILABLE")
        self.assertEqual(manager.active_job_ids(), [])
        self.assertEqual(list(root.iterdir()), [])

    def test_prepare_download_unlocks_during_zip_and_dedupes_names(self):
        def runner(ctx, opts):
            ctx.set_fields(title="Test Zip")
            out = Path(opts["output_dir"])
            (out / "sub1").mkdir()
            (out / "sub2").mkdir()
            first = out / "sub1" / "Same.mp3"
            second = out / "sub2" / "Same.mp3"
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            ctx.add_file(str(first))
            ctx.add_file(str(second))
            return None

        root = self.tmp / "zip-unlock-jobs"
        root.mkdir()
        manager = JobManager(self.store, runner=runner, job_output_root=root, job_ttl_seconds=30)
        job = manager.create_job(url="https://example.com/watch?v=zip", mode="audio", format="mp3", client_id="client-aaaa1111")
        final = wait_until(lambda: manager.get_job(job["id"], 0, client_id="client-aaaa1111") if manager.get_job(job["id"], 0, client_id="client-aaaa1111")["job"]["status"] == "completed" and not manager.active_job_ids() else None)
        self.assertIsNotNone(final)
        token = manager.download_payload(job["id"], "client-aaaa1111")["token"]
        original_zip = zipfile.ZipFile
        started = threading.Event()
        release = threading.Event()

        class SlowZip:
            def __init__(self, *args, **kwargs):
                started.set()
                release.wait(3)
                self._inner = original_zip(*args, **kwargs)

            def __enter__(self):
                return self._inner.__enter__()

            def __exit__(self, *args):
                return self._inner.__exit__(*args)

        result = []
        get_result = []
        with mock.patch.object(jobs_module.zipfile, "ZipFile", SlowZip):
            worker = threading.Thread(target=lambda: result.append(manager.prepare_download(job["id"], token)))
            worker.start()
            self.assertTrue(started.wait(2))
            try:
                getter = threading.Thread(target=lambda: get_result.append(manager.get_job(job["id"], 0, client_id="client-aaaa1111")))
                getter.start()
                getter.join(timeout=1.0)
                self.assertFalse(getter.is_alive(), "snapshot was blocked while building ZIP")
                self.assertEqual(manager.cleanup_expired(now=time.time() + 100), 0)
                self.assertTrue((root / job["id"]).exists())
            finally:
                release.set()
                worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(result), 1)
        self.assertIsNotNone(result[0])
        self.assertIsNotNone(get_result[0])
        zip_path, zip_name, content_type = result[0]
        self.assertEqual(zip_name, "Test Zip.zip")
        self.assertEqual(content_type, "application/zip")
        with original_zip(zip_path) as archive:
            self.assertEqual(sorted(archive.namelist()), ["Same (2).mp3", "Same.mp3"])
            self.assertEqual(archive.read("Same.mp3"), b"first")
            self.assertEqual(archive.read("Same (2).mp3"), b"second")

    def test_storage_limit_evicts_oldest_finished_jobs_only(self):
        active_started = threading.Event()
        release_active = threading.Event()

        def runner(ctx, opts):
            slug = opts["url"].rsplit("=", 1)[-1]
            path = Path(opts["output_dir"]) / f"{slug}.bin"
            path.write_bytes(b"x" * 10)
            ctx.add_file(str(path))
            if slug == "active":
                active_started.set()
                while not release_active.is_set():
                    ctx.check_cancelled()
                    time.sleep(0.01)
            return None

        root = self.tmp / "storage-jobs"
        root.mkdir()
        manager = JobManager(self.store, runner=runner, job_output_root=root, job_ttl_seconds=1800)
        finished = []
        for slug in ("old1", "old2", "old3"):
            job = manager.create_job(url=f"https://example.com/watch?v={slug}", mode="audio", format="mp3", client_id="client-aaaa1111")
            final = wait_until(lambda job_id=job["id"]: manager.get_job(job_id, 0, client_id="client-aaaa1111") if manager.get_job(job_id, 0, client_id="client-aaaa1111")["job"]["status"] == "completed" and not manager.active_job_ids() else None)
            self.assertIsNotNone(final)
            finished.append(job["id"])
            time.sleep(0.02)

        self.assertEqual(manager.enforce_storage_limit(25), 1)
        self.assertFalse((root / finished[0]).exists())
        self.assertTrue((root / finished[1]).exists())
        self.assertTrue((root / finished[2]).exists())

        active = manager.create_job(url="https://example.com/watch?v=active", mode="audio", format="mp3", client_id="client-aaaa1111")
        self.assertTrue(active_started.wait(2))
        self.assertEqual(manager.enforce_storage_limit(0), 2)
        self.assertFalse((root / finished[1]).exists())
        self.assertFalse((root / finished[2]).exists())
        self.assertIsNotNone(manager.get_job(active["id"], 0, client_id="client-aaaa1111"))
        self.assertTrue((root / active["id"]).exists())
        release_active.set()
        active_final = wait_until(lambda: manager.get_job(active["id"], 0, client_id="client-aaaa1111") if manager.get_job(active["id"], 0, client_id="client-aaaa1111")["job"]["status"] == "completed" else None)
        self.assertIsNotNone(active_final)

    def test_failure_produces_friendly_error_and_history(self):
        def runner(ctx, opts):
            ctx.set_stage("downloading", 30, "Downloading audio", "Broken")
            raise AppError("TEST_FAILURE", "The test failed", "Nothing was saved.", "Try again later.", detail="raw detail", status=502)

        manager = self.make_manager(runner)
        job = manager.create_job(url="https://example.com/watch?v=2", mode="audio", format="mp3")
        snapshot = wait_until(lambda: (lambda s: s if s["job"]["status"] == "failed" else None)(manager.get_job(job["id"], after=0)))
        self.assertIsNotNone(snapshot)
        final_job = snapshot["job"]
        self.assertEqual(final_job["status"], "failed")
        self.assertEqual(final_job["message"], "The test failed")
        self.assertEqual(final_job["detail"], "Nothing was saved.")
        self.assertEqual(final_job["error"]["code"], "TEST_FAILURE")
        self.assertEqual(final_job["error"]["hint"], "Try again later.")
        self.assertEqual(final_job["error"]["detail"], "raw detail")
        self.assertEqual(final_job["progress"], 30.0)
        self.assertFalse(final_job["indeterminate"])
        self.assertEqual(snapshot["logs"][-2]["level"], "error")
        self.assertIn("raw detail", snapshot["logs"][-1]["message"])
        recent = self.store.recent()
        self.assertEqual(recent[0]["status"], "failed")
        self.assertEqual(recent[0]["error"]["code"], "TEST_FAILURE")
        self.assertEqual(manager.active_job_ids(), [])

    def test_cancel_stops_job_and_keeps_partial_file_out_of_history(self):
        started = threading.Event()

        def runner(ctx, opts):
            started.set()
            while True:
                ctx.check_cancelled()
                time.sleep(0.01)

        manager = self.make_manager(runner)
        job = manager.create_job(url="https://example.com/watch?v=slow", mode="audio", format="mp3")
        self.assertTrue(started.wait(2))
        requested = manager.cancel_job(job["id"])
        self.assertTrue(requested["cancel_requested"])
        self.assertEqual(requested["message"], "Canceling…")
        snapshot = wait_until(lambda: (lambda s: s if s["job"]["status"] == "canceled" else None)(manager.get_job(job["id"], after=0)))
        self.assertIsNotNone(snapshot)
        final_job = snapshot["job"]
        self.assertEqual(final_job["status"], "canceled")
        self.assertEqual(final_job["message"], "Download canceled")
        self.assertFalse(final_job["cancel_requested"])
        self.assertIsNone(final_job["error"])
        self.assertEqual(self.store.recent(), [])
        self.assertEqual(snapshot["logs"][-1]["level"], "warn")
        self.assertEqual(manager.active_job_ids(), [])

    def test_five_jobs_run_concurrently_and_sixth_is_rejected(self):
        release = threading.Event()
        started = 0
        started_lock = threading.Lock()

        def runner(ctx, opts):
            nonlocal started
            slug = opts["url"].rsplit("/", 1)[-1]
            if "slow" in slug:
                with started_lock:
                    started += 1
                while not release.is_set():
                    ctx.check_cancelled()
                    time.sleep(0.01)
            path = Path(opts["output_dir"]) / f"{slug}.mp3"
            path.write_bytes(b"x")
            ctx.add_file(str(path))
            return None

        manager = self.make_manager(runner)
        jobs = [manager.create_job(url=f"https://example.com/slow-{i}", mode="audio", format="mp3") for i in range(MAX_ACTIVE_JOBS)]
        self.assertEqual(MAX_ACTIVE_JOBS, 5)
        self.assertTrue(wait_until(lambda: started == MAX_ACTIVE_JOBS))
        self.assertEqual(len(manager.active_job_ids()), MAX_ACTIVE_JOBS)
        with self.assertRaises(AppError) as ctx:
            manager.create_job(url="https://example.com/extra", mode="audio", format="mp3")
        self.assertEqual(ctx.exception.code, "BATCH_LIMIT")
        self.assertEqual(ctx.exception.status, 409)
        release.set()
        for job in jobs:
            final = wait_until(lambda job_id=job["id"]: (lambda s: s if s["job"]["status"] == "completed" else None)(manager.get_job(job_id, 0)))
            self.assertIsNotNone(final)
        self.assertEqual(manager.active_job_ids(), [])
        fast = manager.create_job(url="https://example.com/fast", mode="audio", format="mp3")
        done = wait_until(lambda: (lambda s: s if s["job"]["status"] == "completed" else None)(manager.get_job(fast["id"], 0)))
        self.assertIsNotNone(done)

    def test_cancelling_one_job_leaves_other_jobs_running(self):
        release = threading.Event()
        started = 0
        lock = threading.Lock()

        def runner(ctx, opts):
            nonlocal started
            with lock:
                started += 1
            while True:
                ctx.check_cancelled()
                if release.is_set():
                    break
                time.sleep(0.01)
            path = Path(opts["output_dir"]) / f"{opts['url'].rsplit('/', 1)[-1]}.mp3"
            path.write_bytes(b"x")
            ctx.add_file(str(path))
            return None

        manager = self.make_manager(runner)
        jobs = [manager.create_job(url=f"https://example.com/job-{i}", mode="audio", format="mp3") for i in range(3)]
        self.assertTrue(wait_until(lambda: started == 3))
        manager.cancel_job(jobs[1]["id"])
        canceled = wait_until(lambda: (lambda s: s if s["job"]["status"] == "canceled" else None)(manager.get_job(jobs[1]["id"], 0)))
        self.assertIsNotNone(canceled)
        self.assertEqual(manager.get_job(jobs[0]["id"], 0)["job"]["status"], "running")
        self.assertEqual(manager.get_job(jobs[2]["id"], 0)["job"]["status"], "running")
        release.set()
        for index in (0, 2):
            done = wait_until(lambda job_id=jobs[index]["id"]: (lambda s: s if s["job"]["status"] == "completed" else None)(manager.get_job(job_id, 0)))
            self.assertIsNotNone(done)

    def test_batch_creation_validates_every_item_before_starting_any(self):
        started = []
        manager = self.make_manager(lambda ctx, opts: started.append(opts["url"]))

        def items(*urls, **overrides):
            return [{"url": url, "mode": "audio", "format": "mp3", "quality": "Best", **overrides} for url in urls]

        with self.assertRaises(AppError) as ctx:
            manager.create_batch_jobs(items("https://example.com/a", "https://example.com/a"))
        self.assertEqual(ctx.exception.code, "DUPLICATE_URL")
        self.assertIn("Link 2", ctx.exception.message)
        self.assertEqual(manager._jobs, {})

        with self.assertRaises(AppError) as ctx:
            manager.create_batch_jobs(items("https://example.com/a", "https://example.com/b", "https://example.com/c", "https://example.com/d", "https://example.com/e", "https://example.com/f"))
        self.assertEqual(ctx.exception.code, "INVALID_BATCH")

        with self.assertRaises(AppError) as ctx:
            manager.create_batch_jobs([{"url": "https://example.com/a", "mode": "audio", "format": "mp3"}, {"url": "https://example.com/b", "mode": "audio", "format": "nope"}])
        self.assertEqual(ctx.exception.code, "INVALID_FORMAT")
        self.assertTrue(ctx.exception.title.startswith("Link 2:"))
        self.assertEqual(manager._jobs, {})
        self.assertEqual(manager.active_job_ids(), [])
        self.assertEqual(started, [])

    def test_batch_respects_available_slots(self):
        release = threading.Event()

        def runner(ctx, opts):
            while not release.is_set():
                ctx.check_cancelled()
                time.sleep(0.01)
            path = Path(opts["output_dir"]) / f"{opts['url'].rsplit('/', 1)[-1]}.mp3"
            path.write_bytes(b"x")
            ctx.add_file(str(path))
            return None

        manager = self.make_manager(runner)
        for i in range(4):
            manager.create_job(url=f"https://example.com/single-{i}", mode="audio", format="mp3")
        with self.assertRaises(AppError) as ctx:
            manager.create_batch_jobs([{"url": "https://example.com/one", "mode": "audio", "format": "mp3"}, {"url": "https://example.com/two", "mode": "audio", "format": "mp3"}])
        self.assertEqual(ctx.exception.code, "BATCH_LIMIT")
        self.assertEqual(len(manager.active_job_ids()), 4)
        batch = manager.create_batch_jobs([{"url": "https://example.com/one", "mode": "audio", "format": "mp3"}])
        self.assertEqual(len(batch), 1)
        self.assertEqual(len(manager.active_job_ids()), 5)
        release.set()
        self.assertTrue(wait_until(lambda: manager.active_job_ids() == []))

    def test_shutdown_cancels_every_active_job(self):
        started = 0
        lock = threading.Lock()

        def runner(ctx, opts):
            nonlocal started
            with lock:
                started += 1
            while True:
                ctx.check_cancelled()
                time.sleep(0.01)

        manager = self.make_manager(runner)
        batch = manager.create_batch_jobs([
            {"url": "https://example.com/one", "mode": "audio", "format": "mp3"},
            {"url": "https://example.com/two", "mode": "audio", "format": "mp3"},
            {"url": "https://example.com/three", "mode": "audio", "format": "mp3"},
        ])
        self.assertTrue(wait_until(lambda: started == 3))
        manager.shutdown()
        for job in batch:
            final = wait_until(lambda job_id=job["id"]: (lambda s: s if s["job"]["status"] == "canceled" else None)(manager.get_job(job_id, 0)))
            self.assertIsNotNone(final, "shutdown did not cancel every active job")
        self.assertEqual(manager.active_job_ids(), [])

    def test_validation_errors_are_friendly(self):
        manager = self.make_manager(lambda ctx, opts: None)
        cases = [
            (dict(url="", mode="audio", format="mp3"), "INVALID_URL"),
            (dict(url="https://example.com/x", mode="audio", format="ogg2"), "INVALID_FORMAT"),
            (dict(url="https://example.com/x", mode="karaoke", format="mp3"), "INVALID_OPTIONS"),
            (dict(url="https://example.com/x", mode="video", format="mp3", quality="9000p"), "INVALID_QUALITY"),
        ]
        for kwargs, code in cases:
            with self.subTest(code=code, kwargs=kwargs):
                with self.assertRaises(AppError) as ctx:
                    manager.create_job(**kwargs)
                self.assertEqual(ctx.exception.code, code)
                self.assertTrue(ctx.exception.hint)

    def test_unusable_output_folder_is_reported(self):
        manager = self.make_manager(lambda ctx, opts: None)
        not_a_folder = self.tmp / "file.txt"
        not_a_folder.write_text("hello", encoding="utf-8")
        with self.assertRaises(AppError) as ctx:
            manager.create_job(url="https://example.com/x", mode="audio", format="mp3", output_dir=str(not_a_folder))
        self.assertEqual(ctx.exception.code, "OUTPUT_UNAVAILABLE")
        with self.assertRaises(AppError) as ctx:
            manager.set_output_dir(str(not_a_folder))
        self.assertEqual(ctx.exception.code, "OUTPUT_UNAVAILABLE")
        new_dir = self.tmp / "new" / "nested"
        saved = manager.set_output_dir(str(new_dir))
        self.assertEqual(Path(saved), new_dir.resolve())
        self.assertTrue(new_dir.is_dir())

    def test_spotify_links_are_forced_to_audio(self):
        manager = self.make_manager(lambda ctx, opts: None)
        job = manager.create_job(url="spotify:track:4cOdK2wGLETKBW3PvgPWqT", mode="video", format="mp3", quality="1080p")
        self.assertEqual(job["mode"], "audio")
        self.assertEqual(job["source"], "spotify")
        self.assertEqual(job["quality"], None)
        self.assertEqual(job["format"], "mp3")
        self.assertEqual([stage["key"] for stage in job["stages"]], ["fetching", "matching", "downloading", "decoding", "finishing"])

    def test_job_is_seeded_from_recent_inspection(self):
        url = "https://www.youtube.com/playlist?list=PLtest"
        info = {
            "url": url,
            "source": "youtube",
            "source_label": "YouTube",
            "kind": "playlist",
            "title": "My Playlist",
            "creator": "Uploader",
            "thumbnail_url": "https://i.ytimg.com/vi/x/hqdefault.jpg",
            "item_count": 3,
            "items": [
                {"index": 0, "title": "One", "subtitle": "A", "duration": 10},
                {"index": 1, "title": "Two", "subtitle": "B", "duration": 20},
                {"index": 2, "title": "Three", "subtitle": "C", "duration": 30},
            ],
        }
        _remember_inspect([url], info)
        manager = self.make_manager(lambda ctx, opts: None)
        job = manager.create_job(url=url, mode="video", format="mp4", quality="720p")
        self.assertEqual(job["title"], "My Playlist")
        self.assertEqual(job["creator"], "Uploader")
        self.assertEqual(job["total_items"], 3)
        self.assertEqual(len(job["items"]), 3)
        self.assertEqual(job["items"][1]["title"], "Two")
        self.assertEqual([stage["key"] for stage in job["stages"]], ["fetching", "downloading", "finishing"])

    def test_engine_failure_never_marks_job_completed_without_files(self):
        manager = self.make_manager(lambda ctx, opts: None)
        job = manager.create_job(url="https://example.com/x", mode="audio", format="mp3")
        snapshot = wait_until(lambda: (lambda s: s if s["job"]["status"] not in ("queued", "running") else None)(manager.get_job(job["id"], 0)))
        self.assertEqual(snapshot["job"]["status"], "failed")
        self.assertEqual(snapshot["job"]["error"]["code"], "NO_FILE_SAVED")

    def test_update_item_is_monotonic_and_extends_placeholder_rows(self):
        manager = self.make_manager(lambda ctx, opts: None)
        with manager._lock:
            job = {"items": [], "total_items": 1}
            manager._jobs["x"] = job
        manager._update_item("x", 2, title="Late Track", status="downloading", status_label="Downloading", progress=50)
        manager._update_item("x", 2, progress=20)
        self.assertEqual(len(job["items"]), 3)
        self.assertEqual(job["total_items"], 3)
        self.assertEqual(job["items"][2]["title"], "Late Track")
        self.assertEqual(job["items"][2]["progress"], 50.0)
        self.assertEqual(job["items"][0]["status"], "pending")


if __name__ == "__main__":
    unittest.main()
