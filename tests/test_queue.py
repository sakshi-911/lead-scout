import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml
from fastapi import HTTPException

from leadscout import server


class FakeProc:
    """Stands in for a worker process: alive until finish() is called."""
    def __init__(self, *a, **k):
        self.done = False

    def poll(self):
        return 0 if self.done else None


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        with open(Path(__file__).resolve().parent.parent / "config.example.yaml") as fh:
            cfg = yaml.safe_load(fh)
        cfg["storage"].update(db_path=f"{self.tmp}/t.db", runs_dir=f"{self.tmp}/runs")
        path = f"{self.tmp}/c.yaml"
        with open(path, "w") as fh:
            yaml.safe_dump(cfg, fh)
        self.env = mock.patch.dict(os.environ, {"LEADSCOUT_CONFIG": path})
        self.env.start()
        self.popen = mock.patch.object(server.subprocess, "Popen", side_effect=lambda *a, **k: FakeProc())
        self.popen.start()
        self.app = server.create_app()
        self.ep = {r.path + ":" + ",".join(sorted(r.methods)): r.endpoint for r in self.app.routes if hasattr(r, "endpoint")}
        self.tick = self.app.state.queue_tick
        from leadscout.store import Store
        self.store = Store(f"{self.tmp}/t.db")

    def tearDown(self):
        self.popen.stop()
        self.env.stop()

    def call(self, path, method="GET", **kw):
        return self.ep[f"{path}:{method}"](**kw)

    def draft(self, city):
        rid = self.store.create_run(city.lower(), "retail shops", city, 5, ["test_site"], "")
        folder = Path(self.tmp) / "runs" / f"r{rid}"
        folder.mkdir(parents=True)
        self.store.update_run(rid, folder=str(folder))
        self.store.set_queries(rid, [f"kirana store {city}", f"mobile shop {city}"])
        return rid

    def status(self, rid):
        return self.store.get_run(rid)["status"]

    def test_runs_go_one_at_a_time_in_order(self):
        a, b, c = (self.draft(x) for x in ("Ranchi", "Patna", "Dhanbad"))
        for rid in (a, b, c):
            self.call("/api/runs/{run_id}/queue", "POST", run_id=rid)
        self.assertEqual([self.status(r) for r in (a, b, c)], ["queued"] * 3)
        self.assertEqual(self.call("/api/runs/{run_id}", "GET", run_id=b)["queue_position"], 2)
        self.tick()
        self.assertEqual([self.status(r) for r in (a, b, c)], ["running", "queued", "queued"])
        self.tick()  # still busy: nothing else starts
        self.assertEqual([self.status(r) for r in (a, b, c)], ["running", "queued", "queued"])
        self.store.update_run(a, status="done")
        self.tick()
        self.assertEqual([self.status(r) for r in (a, b, c)], ["done", "running", "queued"])
        self.assertEqual(self.call("/api/queue")["running"][0]["region"], "Patna")

    def test_a_run_that_does_not_finish_pauses_the_queue_until_resumed(self):
        a, b = self.draft("Ranchi"), self.draft("Patna")
        for rid in (a, b):
            self.call("/api/runs/{run_id}/queue", "POST", run_id=rid)
        self.tick()
        self.store.update_run(a, status="blocked", note="Google asked to verify.")
        self.tick()
        q = self.call("/api/queue")
        self.assertTrue(q["paused"])
        self.assertIn("Ranchi", q["note"])
        self.assertEqual(self.status(b), "queued")  # not started into the same block
        self.tick()
        self.assertEqual(self.status(b), "queued")
        self.call("/api/queue/resume", "POST")
        self.tick()
        self.assertEqual(self.status(b), "running")

    def test_remove_works_only_before_a_run_starts(self):
        a, b = self.draft("Ranchi"), self.draft("Patna")
        for rid in (a, b):
            self.call("/api/runs/{run_id}/queue", "POST", run_id=rid)
        self.tick()  # a starts
        self.call("/api/runs/{run_id}", "DELETE", run_id=b)
        self.assertIsNone(self.store.get_run(b))
        with self.assertRaises(HTTPException) as ctx:
            self.call("/api/runs/{run_id}", "DELETE", run_id=a)
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(self.call("/api/queue")["queued"], [])

    def test_a_manual_start_is_refused_while_another_run_is_running(self):
        a, b = self.draft("Ranchi"), self.draft("Patna")
        self.call("/api/runs/{run_id}/start", "POST", run_id=a)
        with self.assertRaises(HTTPException) as ctx:
            self.call("/api/runs/{run_id}/start", "POST", run_id=b)
        self.assertEqual(ctx.exception.status_code, 409)

    def test_pause_holds_the_next_run_but_not_the_current_one(self):
        a, b = self.draft("Ranchi"), self.draft("Patna")
        for rid in (a, b):
            self.call("/api/runs/{run_id}/queue", "POST", run_id=rid)
        self.call("/api/queue/pause", "POST")
        self.tick()
        self.assertEqual([self.status(a), self.status(b)], ["queued", "queued"])
        self.call("/api/queue/resume", "POST")
        self.tick()
        self.store.update_run(a, status="done")
        self.call("/api/queue/pause", "POST")
        self.tick()
        self.assertEqual(self.status(b), "queued")


if __name__ == "__main__":
    unittest.main()
