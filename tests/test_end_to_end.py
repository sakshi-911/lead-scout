"""Real headless Chrome against the fake shop site. Skipped when Chrome is not installed."""
import csv
import tempfile
import threading
import unittest
from pathlib import Path

from leadscout import worker
from leadscout.devtools.mock_site import serve
from leadscout.store import Store

CHROME = Path("/Applications/Google Chrome.app")


@unittest.skipUnless(CHROME.exists(), "Chrome not installed")
class EndToEnd(unittest.TestCase):
    def test_two_sites_one_gets_blocked_the_other_finishes(self):
        server = serve(0)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sel = {"card": ".listing", "name": ".name", "category": ".cat", "address": ".addr", "phone": ".phone", "website": "a.site"}
        cfg = {
            "sources": {
                "good": {"type": "selector", "url_template": f"http://127.0.0.1:{port}/search?q={{q}}", "selectors": sel, "max_pages": 1},
                "blocky": {"type": "selector", "url_template": f"http://127.0.0.1:{port}/search?block=1&q={{q}}", "selectors": sel, "max_pages": 1},
            },
            "pacing": {"min_delay_s": 0.05, "max_delay_s": 0.1, "daily_page_cap": 100},
            "browser": {"profile_dir": str(Path(tmp.name) / "profile"), "headless": True},
        }
        store = Store(Path(tmp.name) / "t.db")
        folder = Path(tmp.name) / "run"
        run_id = store.create_run("t", "shops", "Mockpur", 5, ["good", "blocky"], str(folder))
        store.set_queries(run_id, ["pharmacy Mockpur", "bakery Mockpur", "captcha test"])
        store.create_tasks(run_id, ["good", "blocky"])

        status = worker.run(cfg, store, run_id)

        self.assertEqual(status, "blocked")  # blocky still has pending tasks
        run = store.get_run(run_id)
        self.assertIn("blocky", run["note"])  # every blocked site is listed, not just the latest
        self.assertIn("good", run["note"])
        tasks = {(t["source"], q["text"]): t["status"] for q in store.queries(run_id) for t in q["tasks"]}
        self.assertEqual(tasks[("good", "pharmacy Mockpur")], "done")
        self.assertEqual(tasks[("good", "bakery Mockpur")], "done")
        self.assertEqual(tasks[("good", "captcha test")], "pending")  # the fake site blocks this query for every site
        self.assertEqual(tasks[("blocky", "pharmacy Mockpur")], "pending")

        names = sorted(p.name for p in folder.glob("*.csv"))
        self.assertEqual(names, ["01_pharmacy-mockpur.csv", "02_bakery-mockpur.csv", "all_leads.csv"])
        rows = list(csv.DictReader(open(folder / "01_pharmacy-mockpur.csv")))
        self.assertEqual(len(rows), 5)  # shared shop + 4 own; the no-contact listing was dropped
        merged = list(csv.DictReader(open(folder / "all_leads.csv")))
        self.assertEqual(len(merged), 9)  # the shared shop appears once across both queries
        self.assertTrue(all(r["phone"].startswith("+91") for r in rows))


if __name__ == "__main__":
    unittest.main()
