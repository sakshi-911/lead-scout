"""The public demo: template queries, open host check, query cap, run pruning."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from leadscout import server
from leadscout.querygen import template_queries

ROOT = Path(__file__).resolve().parent.parent


def status_for_host(app, host: str, path: str = "/api/sources") -> int:
    """Send one GET straight into the ASGI app with the given Host header; return the status code."""
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(b"host", host.encode())], "client": ("203.0.113.5", 4000), "server": (host, 80)}
    asyncio.run(app(scope, receive, send))
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


class TemplateQueryTests(unittest.TestCase):
    def test_splits_business_types_and_uses_the_place_from_the_request(self):
        got = template_queries("find me all pharmacies and grocery stores in Patna", "", 4)
        self.assertEqual(got, ["pharmacies Patna", "grocery stores Patna",
                               "pharmacies Main Road Patna", "grocery stores Main Road Patna"])

    def test_region_field_wins_and_the_list_is_capped_without_repeats(self):
        got = template_queries("kirana store", "Ranchi, Jharkhand", 50)
        self.assertEqual(got[0], "kirana store Ranchi")
        self.assertEqual(len(got), len(set(q.lower() for q in got)))
        self.assertLessEqual(len(got), 50)


class DemoServerTests(unittest.TestCase):
    def make_app(self, cfg_file: str, **demo):
        tmp = tempfile.mkdtemp()
        with open(ROOT / cfg_file) as fh:
            cfg = yaml.safe_load(fh)
        cfg["storage"].update(db_path=f"{tmp}/t.db", runs_dir=f"{tmp}/runs")
        if demo:
            cfg["demo"].update(demo)
        path = f"{tmp}/c.yaml"
        with open(path, "w") as fh:
            yaml.safe_dump(cfg, fh)
        env = mock.patch.dict(os.environ, {"LEADSCOUT_CONFIG": path})
        env.start()
        self.addCleanup(env.stop)
        app = server.create_app()
        ep = {r.path + ":" + ",".join(sorted(r.methods)): r.endpoint for r in app.routes if hasattr(r, "endpoint")}
        return app, ep

    def new_run(self, ep, request: str, max_queries: int) -> dict:
        body = server.NewRun(request=request, region="Patna", max_queries=max_queries, sources=["test_site"])
        return ep["/api/runs:POST"](body)

    def test_local_mode_answers_only_localhost(self):
        app, _ = self.make_app("config.example.yaml")
        self.assertEqual(status_for_host(app, "127.0.0.1:5600"), 200)
        self.assertEqual(status_for_host(app, "lead-scout.example.org"), 403)

    def test_demo_answers_any_host_caps_queries_and_never_calls_claude(self):
        app, ep = self.make_app("config.demo.yaml")
        self.assertEqual(status_for_host(app, "lead-scout.example.org"), 200)
        self.assertEqual(ep["/api/sources:GET"]()["demo"], {"max_queries": 10})
        with mock.patch.object(server.querygen, "generate", side_effect=AssertionError("called Claude")):
            run = self.new_run(ep, "pharmacy", 100)
        self.assertEqual(run["max_queries"], 10)
        self.assertEqual(len(run["queries"]), 10)

    def test_demo_keeps_only_the_newest_runs(self):
        _, ep = self.make_app("config.demo.yaml", max_runs=3)
        for i in range(5):
            self.new_run(ep, f"shop {i}", 2)
        self.assertEqual([r["request"] for r in ep["/api/runs:GET"]()], ["shop 4", "shop 3", "shop 2"])


if __name__ == "__main__":
    unittest.main()
