"""The run loop. Runs as its own process so a browser crash never takes the dashboard down.

    python -m leadscout.worker RUN_ID
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from pathlib import Path

from . import config, exporter
from .guards import Blocked, check_blocked
from .pacing import Throttle
from .sources import build_source
from .store import Store


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')}  {msg}", flush=True)


def _screenshot(driver, folder: Path, task_id: int) -> None:
    try:
        (folder / "errors").mkdir(parents=True, exist_ok=True)
        driver.save_screenshot(str(folder / "errors" / f"task-{task_id}.png"))
    except Exception:
        pass  # a failed screenshot must never hide the real error


def run(cfg: dict, store: Store, run_id: int, driver=None) -> str:
    """Work through the run's tasks. Returns the final status."""
    run_row = store.get_run(run_id)
    folder = Path(run_row["folder"])
    names = json_list(run_row["sources"])
    sources = {n: build_source({**cfg["sources"][n], "name": n}) for n in names}
    pace = cfg["pacing"]
    throttle = Throttle(pace["min_delay_s"], pace["max_delay_s"], pace["daily_page_cap"], store.pages_today())

    store.update_run(run_id, status="running", pid=os.getpid(), control="", note="")
    store.reset_running(run_id)

    own_driver = driver is None
    if own_driver:
        from .browser import make_driver
        driver = make_driver(cfg["browser"]["profile_dir"], cfg["browser"].get("headless", False))

    blocked: set[str] = set()
    block_notes: dict[str, str] = {}
    status = "done"
    try:
        while True:
            control = store.get_run(run_id)["control"]
            if control in ("pause", "stop"):
                status = "paused" if control == "pause" else "stopped"
                break
            if not throttle.has_budget():
                status = "paused"
                store.update_run(run_id, note=f"Daily page cap of {throttle.daily_cap} reached. Resume tomorrow.")
                break
            task = store.claim_task(run_id, blocked)
            if not task:
                status = "blocked" if blocked and store.pending_tasks(run_id) else "done"
                break

            throttle.wait()
            source = sources[task["source"]]
            try:
                driver.get(source.url_for(task["query"]))
                store.bump_pages()
                throttle.page_loaded()
                check_blocked(driver)
                leads = source.extract(driver, task["query"])
                for _ in range(getattr(source, "extra_pages", 0)):  # place pages opened beyond the search page
                    store.bump_pages()
                    throttle.page_loaded()
                kept, dropped = store.add_leads(run_id, task["id"], task["source"], leads)
                store.finish_task(task["id"], kept, dropped)
                query = store.get_query(task["query_id"])
                exporter.write_query_csv(store, store.get_run(run_id), query)
                exporter.write_all_csv(store, store.get_run(run_id))
                log(f"[{task['source']}] {task['query']}: {kept} saved, {dropped} dropped (no contact)")
            except Blocked as e:
                _screenshot(driver, folder, task["id"])
                store.release_task(task["id"], str(e))
                blocked.add(task["source"])
                block_notes[task["source"]] = str(e)
                store.update_run(run_id, note="Switched off for this run after a block page: " +
                                 "; ".join(f"{s} ({why})" for s, why in block_notes.items()))
                log(f"[{task['source']}] BLOCKED: {e}. Site switched off for this run; other sites continue.")
            except Exception as e:  # one bad page must not kill a long run
                _screenshot(driver, folder, task["id"])
                store.fail_task(task["id"], repr(e))
                throttle.backoff()
                log(f"[{task['source']}] {task['query']}: error {e!r}")
    except Exception:
        status = "error"
        store.update_run(run_id, note="Worker crashed: " + traceback.format_exc().splitlines()[-1][:200])
        log(traceback.format_exc())
    finally:
        if own_driver:
            driver.quit()
        store.update_run(run_id, status=status, pid=0, control="")
        try:
            exporter.write_all_csv(store, store.get_run(run_id))
        except Exception:
            pass
        log(f"run finished: {status}")
    return status


def json_list(raw: str) -> list[str]:
    import json
    return json.loads(raw)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id", type=int)
    args = ap.parse_args(argv)
    cfg = config.load()
    run(cfg, Store(cfg["storage"]["db_path"]), args.run_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
