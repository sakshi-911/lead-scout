"""SQLite holds the run, its queries, one task per (query, site), and the deduped leads.

Every method opens its own short connection, so the dashboard process and the
worker process can both use the file safely.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from .models import Lead

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, name TEXT, request TEXT, region TEXT, max_queries INTEGER,
    sources TEXT, status TEXT NOT NULL DEFAULT 'draft',  -- draft|running|paused|stopped|blocked|done|error
    control TEXT NOT NULL DEFAULT '',                    -- '' | pause | stop   (asked of the worker)
    pid INTEGER NOT NULL DEFAULT 0, folder TEXT, note TEXT NOT NULL DEFAULT '', created TEXT
);
CREATE TABLE IF NOT EXISTS queries (
    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL, position INTEGER NOT NULL, text TEXT NOT NULL,
    UNIQUE(run_id, text)
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL, query_id INTEGER NOT NULL, source TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',              -- pending|running|done|failed
    attempts INTEGER NOT NULL DEFAULT 0, found INTEGER NOT NULL DEFAULT 0,
    dropped INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
    UNIQUE(query_id, source)
);
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL, dedupe_key TEXT NOT NULL,
    name TEXT, category TEXT, address TEXT, city TEXT, phone TEXT, website TEXT, email TEXT,
    rating REAL, reviews INTEGER, sources TEXT NOT NULL DEFAULT '', source_url TEXT NOT NULL DEFAULT '',
    UNIQUE(run_id, dedupe_key)
);
CREATE TABLE IF NOT EXISTS hits (task_id INTEGER NOT NULL, lead_id INTEGER NOT NULL, PRIMARY KEY(task_id, lead_id));
CREATE TABLE IF NOT EXISTS page_log (day TEXT PRIMARY KEY, n INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS city_marks (city TEXT NOT NULL, state TEXT NOT NULL, done INTEGER NOT NULL, PRIMARY KEY(city, state));
"""

MAX_ATTEMPTS = 3
LEAD_COLS = "name,category,phone,address,city,website,email,rating,reviews,sources,source_url"


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.tx() as db:
            db.executescript(SCHEMA)
            cols = {r["name"] for r in db.execute("PRAGMA table_info(leads)")}
            if "source_url" not in cols:
                db.execute("ALTER TABLE leads ADD COLUMN source_url TEXT NOT NULL DEFAULT ''")
            if "queue_order" not in {r["name"] for r in db.execute("PRAGMA table_info(runs)")}:
                db.execute("ALTER TABLE runs ADD COLUMN queue_order INTEGER")  # set when a run is put in the queue

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        try:
            yield db
            db.commit()
        finally:
            db.close()

    # --- runs -------------------------------------------------------------
    def create_run(self, name: str, request: str, region: str, max_queries: int, sources: list[str], folder: str) -> int:
        with self.tx() as db:
            cur = db.execute(
                "INSERT INTO runs(name,request,region,max_queries,sources,folder,created) VALUES (?,?,?,?,?,?,?)",
                (name, request, region, max_queries, json.dumps(sources), folder, datetime.now().isoformat(timespec="seconds")),
            )
            return cur.lastrowid

    def get_run(self, run_id: int) -> dict | None:
        with self.tx() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def list_runs(self) -> list[dict]:
        with self.tx() as db:
            return [dict(r) for r in db.execute("SELECT * FROM runs ORDER BY id DESC")]

    def update_run(self, run_id: int, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.tx() as db:
            db.execute(f"UPDATE runs SET {cols} WHERE id=?", (*fields.values(), run_id))

    def delete_run(self, run_id: int) -> None:
        """Forget a run that never ran (a draft or a queued run). Its queries and tasks go with it."""
        with self.tx() as db:
            db.execute("DELETE FROM hits WHERE task_id IN (SELECT id FROM tasks WHERE run_id=?)", (run_id,))
            for table in ("tasks", "queries", "leads"):
                db.execute(f"DELETE FROM {table} WHERE run_id=?", (run_id,))
            db.execute("DELETE FROM runs WHERE id=?", (run_id,))

    # --- the queue: runs wait here (status 'queued') and are started one at a time, oldest first -------
    def enqueue(self, run_id: int) -> None:
        with self.tx() as db:
            nxt = (db.execute("SELECT COALESCE(MAX(queue_order), 0) FROM runs").fetchone()[0]) + 1
            db.execute("UPDATE runs SET status='queued', queue_order=?, note='' WHERE id=?", (nxt, run_id))

    def queued_runs(self) -> list[dict]:
        with self.tx() as db:
            return [dict(r) for r in db.execute("SELECT * FROM runs WHERE status='queued' ORDER BY queue_order, id")]

    def queue_history(self, limit: int = 15) -> list[dict]:
        """Runs that went through the queue and have since left it, newest first."""
        with self.tx() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM runs WHERE queue_order IS NOT NULL AND status NOT IN ('queued','running') "
                "ORDER BY queue_order DESC LIMIT ?", (limit,))]

    def running_runs(self) -> list[dict]:
        with self.tx() as db:
            return [dict(r) for r in db.execute("SELECT * FROM runs WHERE status='running'")]

    def get_setting(self, key: str, default: str = "") -> str:
        with self.tx() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self.tx() as db:
            db.execute("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, value))

    # --- queries ----------------------------------------------------------
    def set_queries(self, run_id: int, texts: list[str]) -> list[str]:
        """Replace the run's query list. Order is kept; blanks and repeats are dropped."""
        seen, clean = set(), []
        for t in texts:
            t = " ".join(str(t).split())
            if t and t.lower() not in seen:
                seen.add(t.lower())
                clean.append(t)
        with self.tx() as db:
            db.execute("DELETE FROM tasks WHERE run_id=?", (run_id,))
            db.execute("DELETE FROM queries WHERE run_id=?", (run_id,))
            db.executemany("INSERT INTO queries(run_id,position,text) VALUES (?,?,?)",
                           [(run_id, i + 1, t) for i, t in enumerate(clean)])
        return clean

    def queries(self, run_id: int) -> list[dict]:
        with self.tx() as db:
            qs = [dict(r) for r in db.execute("SELECT * FROM queries WHERE run_id=? ORDER BY position", (run_id,))]
            tasks = [dict(r) for r in db.execute("SELECT * FROM tasks WHERE run_id=? ORDER BY id", (run_id,))]
        for q in qs:
            q["tasks"] = [t for t in tasks if t["query_id"] == q["id"]]
        return qs

    def get_query(self, query_id: int) -> dict | None:
        with self.tx() as db:
            row = db.execute("SELECT * FROM queries WHERE id=?", (query_id,)).fetchone()
        return dict(row) if row else None

    # --- tasks ------------------------------------------------------------
    def create_tasks(self, run_id: int, sources: list[str]) -> int:
        with self.tx() as db:
            qids = [r["id"] for r in db.execute("SELECT id FROM queries WHERE run_id=?", (run_id,))]
            before = db.total_changes
            db.executemany("INSERT OR IGNORE INTO tasks(run_id,query_id,source) VALUES (?,?,?)",
                           [(run_id, q, s) for q in qids for s in sources])
            return db.total_changes - before

    def reset_running(self, run_id: int) -> None:
        """A task left 'running' means the last worker died mid-page; retry it."""
        with self.tx() as db:
            db.execute("UPDATE tasks SET status='pending' WHERE run_id=? AND status='running'", (run_id,))

    def claim_task(self, run_id: int, skip_sources: set[str]) -> dict | None:
        with self.tx() as db:
            marks = ",".join("?" * len(skip_sources)) or "''"
            row = db.execute(
                f"""SELECT t.id, t.query_id, t.source, q.text AS query FROM tasks t JOIN queries q ON q.id=t.query_id
                    WHERE t.run_id=? AND t.status='pending' AND t.attempts<? AND t.source NOT IN ({marks})
                    ORDER BY q.position, t.id LIMIT 1""",
                (run_id, MAX_ATTEMPTS, *skip_sources),
            ).fetchone()
            if not row:
                return None
            db.execute("UPDATE tasks SET status='running', attempts=attempts+1 WHERE id=?", (row["id"],))
            return dict(row)

    def finish_task(self, task_id: int, found: int, dropped: int) -> None:
        with self.tx() as db:
            db.execute("UPDATE tasks SET status='done', found=?, dropped=?, error='' WHERE id=?", (found, dropped, task_id))

    def fail_task(self, task_id: int, error: str) -> None:
        with self.tx() as db:
            db.execute(
                "UPDATE tasks SET status=CASE WHEN attempts>=? THEN 'failed' ELSE 'pending' END, error=? WHERE id=?",
                (MAX_ATTEMPTS, error[:300], task_id))

    def release_task(self, task_id: int, reason: str) -> None:
        """Give the task back without counting the attempt (a site blocked us)."""
        with self.tx() as db:
            db.execute("UPDATE tasks SET status='pending', attempts=MAX(attempts-1,0), error=? WHERE id=?",
                       (reason[:300], task_id))

    def task_totals(self, run_id: int) -> dict:
        """How many of a run's tasks are done / failed / in total, for the progress bars."""
        with self.tx() as db:
            rows = db.execute("SELECT status, COUNT(*) n FROM tasks WHERE run_id=? GROUP BY status", (run_id,)).fetchall()
        by = {r["status"]: r["n"] for r in rows}
        return {"done": by.get("done", 0), "failed": by.get("failed", 0), "total": sum(by.values())}

    def pending_tasks(self, run_id: int) -> int:
        with self.tx() as db:
            return db.execute("SELECT COUNT(*) FROM tasks WHERE run_id=? AND status='pending' AND attempts<?",
                              (run_id, MAX_ATTEMPTS)).fetchone()[0]

    # --- leads ------------------------------------------------------------
    def add_leads(self, run_id: int, task_id: int, source: str, leads: list[Lead]) -> tuple[int, int]:
        """Save leads that have a contact. Returns (kept, dropped for having no phone/website/email)."""
        kept = dropped = 0
        with self.tx() as db:
            for lead in leads:
                lead.cleaned()
                if not lead.has_contact():
                    dropped += 1
                    continue
                key = lead.dedupe_key()
                db.execute(
                    """INSERT OR IGNORE INTO leads(run_id,dedupe_key,name,category,address,city,phone,website,email,rating,reviews,sources,source_url)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (run_id, key, lead.name, lead.category, lead.address, lead.city, lead.phone,
                     lead.website, lead.email, lead.rating, lead.reviews, source, lead.source_url))
                row = db.execute("SELECT id, sources FROM leads WHERE run_id=? AND dedupe_key=?", (run_id, key)).fetchone()
                srcs = set(filter(None, row["sources"].split(",")))
                srcs.add(source)
                # A second sighting fills blanks and records the extra site.
                db.execute(
                    """UPDATE leads SET sources=?,
                         phone=CASE WHEN phone IS NULL OR phone='' THEN ? ELSE phone END,
                         website=CASE WHEN website IS NULL OR website='' THEN ? ELSE website END,
                         address=CASE WHEN address IS NULL OR address='' THEN ? ELSE address END,
                         email=CASE WHEN email IS NULL OR email='' THEN ? ELSE email END,
                         source_url=CASE WHEN source_url IS NULL OR source_url='' THEN ? ELSE source_url END
                       WHERE id=?""",
                    (",".join(sorted(srcs)), lead.phone, lead.website, lead.address, lead.email,
                     lead.source_url, row["id"]))
                db.execute("INSERT OR IGNORE INTO hits(task_id,lead_id) VALUES (?,?)", (task_id, row["id"]))
                kept += 1
        return kept, dropped

    def leads(self, run_id: int, limit: int = 200) -> list[dict]:
        with self.tx() as db:
            return [dict(r) for r in db.execute(
                f"SELECT {LEAD_COLS} FROM leads WHERE run_id=? ORDER BY id LIMIT ?", (run_id, limit))]

    def all_leads_with_queries(self, run_id: int) -> list[dict]:
        with self.tx() as db:
            return [dict(r) for r in db.execute(
                f"""SELECT {", ".join("l." + c for c in LEAD_COLS.split(","))},
                           group_concat(DISTINCT q.text) AS found_by_queries
                    FROM leads l JOIN hits h ON h.lead_id=l.id JOIN tasks t ON t.id=h.task_id
                    JOIN queries q ON q.id=t.query_id WHERE l.run_id=? GROUP BY l.id ORDER BY l.id""", (run_id,))]

    def leads_for_query(self, query_id: int) -> list[dict]:
        with self.tx() as db:
            return [dict(r) for r in db.execute(
                f"""SELECT {", ".join("l." + c for c in LEAD_COLS.split(","))}
                    FROM leads l JOIN hits h ON h.lead_id=l.id JOIN tasks t ON t.id=h.task_id
                    WHERE t.query_id=? GROUP BY l.id ORDER BY l.id""", (query_id,))]

    def lead_count(self, run_id: int) -> int:
        with self.tx() as db:
            return db.execute("SELECT COUNT(*) FROM leads WHERE run_id=?", (run_id,)).fetchone()[0]

    # --- city checklist: the cities the person has ticked (or unticked) as done --------------------
    def city_marks(self) -> list[dict]:
        with self.tx() as db:
            return [{"city": r["city"], "state": r["state"], "done": bool(r["done"])}
                    for r in db.execute("SELECT city, state, done FROM city_marks ORDER BY city")]

    def set_city_mark(self, city: str, state: str, done: bool) -> None:
        with self.tx() as db:
            db.execute("INSERT INTO city_marks(city,state,done) VALUES (?,?,?) "
                       "ON CONFLICT(city,state) DO UPDATE SET done=excluded.done", (city, state, int(done)))

    # --- daily page budget ------------------------------------------------
    def pages_today(self) -> int:
        with self.tx() as db:
            row = db.execute("SELECT n FROM page_log WHERE day=?", (date.today().isoformat(),)).fetchone()
        return row["n"] if row else 0

    def bump_pages(self) -> None:
        with self.tx() as db:
            db.execute("INSERT INTO page_log(day,n) VALUES (?,1) ON CONFLICT(day) DO UPDATE SET n=n+1",
                       (date.today().isoformat(),))
