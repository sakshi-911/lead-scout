"""The dashboard's backend. Runs on your own computer and only answers to localhost.

    python -m leadscout.server        then open http://127.0.0.1:5600

With a `demo:` section in the config (config.demo.yaml) it is the public demo instead: it answers on any host,
starts the fake shop site itself, writes queries from a template instead of calling Claude, caps queries per run
and keeps only the newest runs.
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, exporter, querygen
from .devtools import mock_site
from .store import Store

WEB = Path(__file__).parent / "web"
CITIES_CSV = Path(__file__).resolve().parent.parent / "reference" / "india_cities.csv"
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
RESUMABLE = {"draft", "paused", "stopped", "blocked", "error"}
QUEUE_TICK_SECONDS = 3


class NewRun(BaseModel):
    request: str
    region: str = ""
    max_queries: int = 20
    sources: list[str]


class CityMark(BaseModel):
    city: str
    state: str
    done: bool


class QueryList(BaseModel):
    queries: list[str]


def load_cities(path: Path = CITIES_CSV) -> list[dict]:
    """The reference list of Indian cities for the map. Empty if the file has not been built yet."""
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as fh:
        return [{"rank": int(r["rank"]), "city": r["city"], "state": r["state"], "region": r["region"],
                 "population": int(r["population"]), "pop_source": r["population_source"],
                 "size_band": r["size_band"], "tier": int(r["tier"]),
                 "search_region": r["search_region"], "lat": float(r["latitude"]), "lon": float(r["longitude"])}
                for r in csv.DictReader(fh)]


def need_header(x_leadscout: str = Header(default="")) -> None:
    """A custom header can't be sent by another website's page, which blocks cross-site POSTs."""
    if x_leadscout != "1":
        raise HTTPException(403, "missing X-LeadScout header")


def create_app() -> FastAPI:
    cfg = config.load()
    store = Store(cfg["storage"]["db_path"])
    runs_dir = Path(cfg["storage"].get("runs_dir", "./runs")).resolve()
    demo = cfg.get("demo")  # public demo: only the built-in fake site, see config.demo.yaml
    procs: dict[int, subprocess.Popen] = {}
    launch_lock = threading.Lock()  # one run at a time: the browser profile cannot be shared
    stop_queue = threading.Event()

    def queue_loop():
        while not stop_queue.wait(QUEUE_TICK_SECONDS):
            try:
                queue_tick()
            except Exception as e:  # a hiccup must not stop the queue for good
                print(f"queue: {e!r}", flush=True)

    @asynccontextmanager
    async def lifespan(_app):
        threading.Thread(target=queue_loop, daemon=True, name="queue").start()
        if demo:
            fake = mock_site.serve(int(demo.get("mock_port", 8765)))
            threading.Thread(target=fake.serve_forever, daemon=True, name="mock-site").start()
        yield
        stop_queue.set()

    app = FastAPI(title="Lead collector", lifespan=lifespan)

    @app.middleware("http")
    async def localhost_only(request: Request, call_next):
        if not demo and request.headers.get("host", "").split(":")[0] not in ALLOWED_HOSTS:
            return JSONResponse({"detail": "localhost only"}, status_code=403)
        return await call_next(request)

    # ---- helpers ---------------------------------------------------------
    def worker_alive(run: dict) -> bool:
        proc = procs.get(run["id"])
        if proc is not None:
            return proc.poll() is None
        if run["pid"] <= 0:
            return False
        try:
            os.kill(run["pid"], 0)
            return True
        except OSError:
            return False

    def fresh_run(run_id: int) -> dict:
        run = store.get_run(run_id)
        if not run:
            raise HTTPException(404, "no such run")
        if run["status"] == "running" and not worker_alive(run):
            store.update_run(run_id, status="paused", pid=0, control="",
                             note="The worker stopped unexpectedly. Resume to continue where it left off.")
            run = store.get_run(run_id)
        return run

    def avg_delay() -> float:
        p = cfg["pacing"]
        return (p["min_delay_s"] + p["max_delay_s"]) / 2 + 4  # plus about 4 s to load and read a page

    def task_seconds(name: str) -> float:
        """Seconds one query takes on a site. A site that scrolls and opens place pages sets est_seconds."""
        return float(cfg["sources"][name].get("est_seconds") or avg_delay())

    def view(run_id: int) -> dict:
        run = fresh_run(run_id)
        queries = store.queries(run_id)
        tasks = [t for q in queries for t in q["tasks"]]
        sources = json.loads(run["sources"])
        if tasks:
            remaining = sum(task_seconds(t["source"]) for t in tasks if t["status"] in ("pending", "running"))
        else:
            remaining = len(queries) * sum(task_seconds(n) for n in sources)
        counts = {s: sum(t["status"] == s for t in tasks) for s in ("pending", "running", "done", "failed")}
        return {
            "id": run["id"], "name": run["name"], "request": run["request"], "region": run["region"],
            "max_queries": run["max_queries"], "sources": sources, "status": run["status"],
            "control": run["control"], "note": run["note"], "folder": run["folder"], "created": run["created"],
            "queries": queries, "task_total": len(tasks), "task_counts": counts,
            "lead_count": store.lead_count(run_id),
            "estimate_minutes": round(remaining / 60, 1),
            "queue_position": next((i + 1 for i, q in enumerate(store.queued_runs()) if q["id"] == run_id), None),
        }

    # ---- read ------------------------------------------------------------
    @app.get("/api/sources")
    def sources():
        return {
            "sources": [{"name": n, "label": s.get("label", n), "verified": bool(s.get("verified", False)),
                         "default": bool(s.get("default", True)), "seconds": task_seconds(n)} for n, s in cfg["sources"].items()],
            "demo": {"max_queries": demo_cap()} if demo else None,
        }

    known_cities = {(c["city"], c["state"]) for c in load_cities()}

    @app.get("/api/cities")
    def cities():
        return load_cities()

    @app.get("/api/city-marks")
    def city_marks():
        return store.city_marks()

    @app.post("/api/city-marks", dependencies=[Depends(need_header)])
    def set_city_mark(body: CityMark):
        if (body.city, body.state) not in known_cities:
            raise HTTPException(404, "That city is not in the list.")
        store.set_city_mark(body.city, body.state, body.done)
        return store.city_marks()

    @app.get("/api/runs")
    def list_runs():
        position = {q["id"]: i + 1 for i, q in enumerate(store.queued_runs())}
        return [{"id": r["id"], "name": r["name"], "request": r["request"], "region": r["region"],
                 "status": r["status"], "created": r["created"], "lead_count": store.lead_count(r["id"]),
                 "tasks": store.task_totals(r["id"]), "queue_position": position.get(r["id"])}
                for r in store.list_runs()]

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: int):
        return view(run_id)

    @app.get("/api/runs/{run_id}/leads")
    def leads(run_id: int, limit: int = 100):
        fresh_run(run_id)
        return store.leads(run_id, max(1, min(limit, 500)))

    @app.get("/api/runs/{run_id}/csv/all")
    def csv_all(run_id: int):
        run = fresh_run(run_id)
        path = exporter.write_all_csv(store, run)
        return FileResponse(path, media_type="text/csv", filename="all_leads.csv")

    @app.get("/api/runs/{run_id}/csv/zip")
    def csv_zip(run_id: int):
        run = fresh_run(run_id)
        paths = exporter.refresh_query_csvs(store, run)
        if not paths:
            raise HTTPException(404, "No leads yet.")
        return Response(exporter.zip_query_csvs(paths), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{run["name"]}_csvs.zip"'})

    @app.get("/api/runs/{run_id}/csv/combined")
    def csv_combined(run_id: int):
        run = fresh_run(run_id)
        paths = exporter.refresh_query_csvs(store, run)
        if not paths:
            raise HTTPException(404, "No leads yet.")
        rows, _ = exporter.combine_csvs(paths)
        name = exporter.combined_filename(run)
        path = exporter.write_combined_csv(Path(run["folder"]) / name, rows)
        return FileResponse(path, media_type="text/csv", filename=name)

    @app.get("/api/runs/{run_id}/csv/{query_id}")
    def csv_query(run_id: int, query_id: int):
        run = fresh_run(run_id)
        query = store.get_query(query_id)
        if not query or query["run_id"] != run_id:
            raise HTTPException(404, "no such query")
        path = exporter.write_query_csv(store, run, query)
        return FileResponse(path, media_type="text/csv", filename=path.name)

    # ---- demo limits --------------------------------------------------------
    def demo_cap() -> int:
        return int(demo.get("max_queries", 10))

    def prune_demo_runs() -> None:
        """Keep the newest runs only, so a public demo cannot fill the disk. Running and queued runs stay."""
        keep = int(demo.get("max_runs", 30))
        for r in store.list_runs()[keep:]:  # newest first
            if r["status"] in ("running", "queued"):
                continue
            store.delete_run(r["id"])
            folder = Path(r["folder"] or "").resolve()
            if r["folder"] and folder.is_relative_to(runs_dir):
                shutil.rmtree(folder, ignore_errors=True)

    # ---- write -----------------------------------------------------------
    @app.post("/api/runs", dependencies=[Depends(need_header)])
    def new_run(body: NewRun):
        request = body.request.strip()
        if not request or len(request) > 500:
            raise HTTPException(400, "Describe what to find (up to 500 characters).")
        if not 1 <= body.max_queries <= 100:
            raise HTTPException(400, "Max queries must be between 1 and 100.")
        unknown = [s for s in body.sources if s not in cfg["sources"]]
        if unknown or not body.sources:
            raise HTTPException(400, "Pick at least one known site." if not unknown else f"Unknown site: {unknown[0]}")
        max_queries = min(body.max_queries, demo_cap()) if demo else body.max_queries
        try:
            if demo:
                queries = querygen.template_queries(request, body.region[:100], max_queries)
            else:
                queries = querygen.generate(request, body.region[:100], max_queries)
        except querygen.QueryGenError as e:
            raise HTTPException(502, str(e))
        slug = exporter.slug(request, 30)
        run_id = store.create_run(slug, request, body.region[:100], max_queries, body.sources, "")
        folder = runs_dir / f"{date.today().isoformat()}_{slug}_{run_id}"
        folder.mkdir(parents=True, exist_ok=True)
        store.update_run(run_id, folder=str(folder))
        store.set_queries(run_id, queries)
        if demo:
            prune_demo_runs()
        return view(run_id)

    @app.put("/api/runs/{run_id}/queries", dependencies=[Depends(need_header)])
    def edit_queries(run_id: int, body: QueryList):
        run = fresh_run(run_id)
        if run["status"] != "draft":
            raise HTTPException(409, "Queries can only be edited before the run starts.")
        cleaned = store.set_queries(run_id, body.queries)
        if len(cleaned) > run["max_queries"]:
            raise HTTPException(400, f"That is {len(cleaned)} queries; your limit is {run['max_queries']}.")
        return view(run_id)

    def launch(run_id: int) -> None:
        run = store.get_run(run_id)
        store.create_tasks(run_id, json.loads(run["sources"]))
        store.update_run(run_id, status="running", control="", note="")
        env = {**os.environ, "LEADSCOUT_CONFIG": str(config.config_path().resolve())}
        with open(Path(run["folder"]) / "run.log", "a") as log:  # the worker keeps its own copy; ours can close
            procs[run_id] = subprocess.Popen(
                [sys.executable, "-m", "leadscout.worker", str(run_id)],
                env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)

    def other_running(except_id: int = 0) -> dict | None:
        return next((r for r in store.running_runs() if r["id"] != except_id and worker_alive(r)), None)

    @app.post("/api/runs/{run_id}/start", dependencies=[Depends(need_header)])
    def start(run_id: int):
        run = fresh_run(run_id)
        if run["status"] not in RESUMABLE:
            raise HTTPException(409, f"This run is {run['status']}.")
        if not store.queries(run_id):
            raise HTTPException(400, "Add at least one query first.")
        with launch_lock:
            busy = other_running(run_id)
            if busy:
                raise HTTPException(409, f"“{busy['request']}” is running right now, and runs share one browser. "
                                         "Wait for it to finish, or put this run in the queue.")
            launch(run_id)
        return view(run_id)

    # ---- the queue ------------------------------------------------------
    def queue_item(r: dict) -> dict:
        return {"id": r["id"], "request": r["request"], "region": r["region"], "status": r["status"],
                "queue_order": r["queue_order"], "lead_count": store.lead_count(r["id"]), "tasks": store.task_totals(r["id"]),
                "queries": len(store.queries(r["id"])), "note": r["note"]}

    def queue_state() -> dict:
        running = [fresh_run(r["id"]) for r in store.running_runs()]
        running = [r for r in running if r["status"] == "running"]
        cur = int(store.get_setting("queue_current") or 0)
        return {"paused": store.get_setting("queue_paused") == "1", "note": store.get_setting("queue_note"),
                "running": [{**queue_item(r), "from_queue": r["id"] == cur} for r in running],
                "queued": [queue_item(r) for r in store.queued_runs()],
                "finished": [queue_item(r) for r in store.queue_history()]}

    def queue_tick() -> None:
        """Start the next queued run when nothing is running. A queued run that ends any way but 'done' (blocked,
        stopped, daily cap, crash) pauses the queue instead of rolling on into the same problem."""
        with launch_lock:
            cur = int(store.get_setting("queue_current") or 0)
            if cur:
                run = store.get_run(cur)
                if run and run["status"] == "running":
                    run = fresh_run(cur)  # flips to 'paused' if the worker died
                if run and run["status"] == "running":
                    return
                store.set_setting("queue_current", "")
                if run and run["status"] != "done":
                    why = f" {run['note']}" if run["note"] else ""
                    store.set_setting("queue_paused", "1")
                    store.set_setting("queue_note", f"Queue paused: “{run['region'] or run['request']}” ended as {run['status']}.{why} "
                                                    "Resume the queue when you are ready.")
                    return
            if store.get_setting("queue_paused") == "1" or other_running():
                return
            waiting = store.queued_runs()
            if waiting:
                launch(waiting[0]["id"])
                store.set_setting("queue_current", str(waiting[0]["id"]))

    app.state.queue_tick = queue_tick  # lets a test step the queue without waiting for the timer

    @app.get("/api/queue")
    def get_queue():
        return queue_state()

    @app.post("/api/runs/{run_id}/queue", dependencies=[Depends(need_header)])
    def queue_run(run_id: int):
        run = fresh_run(run_id)
        if run["status"] != "draft":
            raise HTTPException(409, f"Only a run that has not started can be queued; this one is {run['status']}.")
        if not store.queries(run_id):
            raise HTTPException(400, "Add at least one query first.")
        store.enqueue(run_id)
        return view(run_id)

    @app.delete("/api/runs/{run_id}", dependencies=[Depends(need_header)])
    def remove_run(run_id: int):
        with launch_lock:  # not while the queue is deciding what to start
            run = fresh_run(run_id)
            if run["status"] not in ("draft", "queued"):
                raise HTTPException(409, f"This run is {run['status']}; only a run that has not started can be removed.")
            store.delete_run(run_id)
        folder = Path(run["folder"] or "")
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
        return {"ok": True}

    @app.post("/api/queue/pause", dependencies=[Depends(need_header)])
    def pause_queue():
        store.set_setting("queue_paused", "1")
        store.set_setting("queue_note", "Queue paused by you. The run in progress carries on; the next one waits.")
        return queue_state()

    @app.post("/api/queue/resume", dependencies=[Depends(need_header)])
    def resume_queue():
        store.set_setting("queue_paused", "0")
        store.set_setting("queue_note", "")
        return queue_state()

    @app.post("/api/runs/{run_id}/pause", dependencies=[Depends(need_header)])
    def pause(run_id: int):
        return _control(run_id, "pause", "paused")

    @app.post("/api/runs/{run_id}/stop", dependencies=[Depends(need_header)])
    def stop(run_id: int):
        return _control(run_id, "stop", "stopped")

    def _control(run_id: int, control: str, final: str):
        run = fresh_run(run_id)
        if run["status"] != "running":
            raise HTTPException(409, f"This run is {run['status']}, not running.")
        store.update_run(run_id, control=control)  # the worker finishes its current page, then stops
        return view(run_id)

    if WEB.exists():
        app.mount("/static", StaticFiles(directory=WEB), name="static")

        @app.get("/")
        def index():
            return FileResponse(WEB / "index.html")

    return app


def main() -> None:
    import uvicorn
    cfg = config.load()
    srv = cfg.get("server", {})
    port = int(os.environ.get("PORT") or srv.get("port", 5600))  # hosts like Render pass the port in $PORT
    uvicorn.run(create_app(), host=srv.get("host", "127.0.0.1"), port=port, log_level="warning")


if __name__ == "__main__":
    main()
