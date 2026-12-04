"""Platform state: operational data (pandas, rebuilt from Data_Pack + ingests) and
durable records (SQLite: cases, audit trail, work-order audit, ingest rejections, queue snapshots)."""
import json, sqlite3, threading
from datetime import datetime, timezone
import pandas as pd
from .core import DATA_PACK, DB_PATH, BASE_AS_OF, parse_ts, iso, get_logger, log_event, METRICS
from . import ingest
from .generator import extend_history

log = get_logger("store")
SAMPLES = DATA_PACK / "samples"
SCEN = DATA_PACK / "scenarios"

DDL = """
CREATE TABLE IF NOT EXISTS cases(case_id TEXT PRIMARY KEY, dma_id TEXT, title TEXT, priority_rank INTEGER,
  status TEXT, owner TEXT, assigned_to TEXT, next_step TEXT, linked_wo TEXT, created_at TEXT, updated_at TEXT,
  confidence REAL, review_required INTEGER);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, entity TEXT, entity_id TEXT,
  action TEXT, actor TEXT, from_status TEXT, to_status TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS ingest_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, source TEXT, entity TEXT,
  line INTEGER, reason TEXT, row_json TEXT);
CREATE TABLE IF NOT EXISTS snapshots(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, as_of TEXT, payload TEXT);
"""


class State:
    def __init__(self):
        self.lock = threading.RLock()
        self.faults = {"model_down": False, "role_down": None, "db_down": False}
        self.events = []  # recent platform events for the UI timeline
        self.db = sqlite3.connect(DB_PATH, check_same_thread=False)
        self.db.executescript(DDL)
        self.load_baseline()

    # ------------------------------------------------------------ helpers
    def now_wall(self):
        return iso(datetime.now(timezone.utc))

    def event(self, kind, **kw):
        e = {"wall_ts": self.now_wall(), "as_of": iso(self.as_of), "kind": kind, **kw}
        self.events.append(e); self.events = self.events[-200:]
        log_event(log, kind, **kw)

    def audit(self, entity, entity_id, action, actor, from_status, to_status, note=""):
        if self.faults["db_down"]:
            raise RuntimeError("database unavailable (fault injected)")
        with self.lock:
            self.db.execute("INSERT INTO audit(ts,entity,entity_id,action,actor,from_status,to_status,note) VALUES(?,?,?,?,?,?,?,?)",
                            (iso(self.as_of), entity, entity_id, action, actor, from_status, to_status, note))
            self.db.commit()
        METRICS.inc("nrw_audit_events_total", {"entity": entity, "action": action})

    def log_rejections(self, rejected):
        with self.lock:
            for r in rejected:
                self.db.execute("INSERT INTO ingest_log(ts,source,entity,line,reason,row_json) VALUES(?,?,?,?,?,?)",
                                (self.now_wall(), r["source"], r["entity"], r["line"], r["reason"],
                                 json.dumps(r["row"], ensure_ascii=False)))
            self.db.commit()

    # ------------------------------------------------------------ baseline load
    def load_baseline(self, reset_db=False):
        with self.lock:
            if reset_db:
                for t in ("cases", "audit", "ingest_log", "snapshots"):
                    self.db.execute(f"DELETE FROM {t}")
                self.db.commit()
            self.as_of = parse_ts(BASE_AS_OF)
            self.version = getattr(self, "version", 0) + 1
            self.applied_scenarios = []
            self.global_ingest_status = "ok"
            master, rej = ingest.load_csv("dma_master", SAMPLES / "dma_master.csv", source="samples/dma_master.csv")
            self.dma = pd.DataFrame(master).set_index("dma_id", drop=False)
            self.known = set(self.dma.index)
            tables = {}
            for name in ["dma_metrics", "citizen_reports", "work_orders", "pressure_events", "critical_sites",
                         "crews", "landmark_gazetteer"]:
                acc, r = ingest.load_csv(name, SAMPLES / f"{name}.csv", self.known, source=f"samples/{name}.csv")
                rej += r
                tables[name] = acc
            self.log_rejections(rej)
            real = [dict(r, source="original") for r in tables["dma_metrics"]]
            gen = extend_history(real)
            self.metrics = self._metrics_df(real + gen)
            self.reports = self._reports_df(tables["citizen_reports"])
            self.work_orders = pd.DataFrame(tables["work_orders"])
            for c in ("closed_at", "resolution_code", "notes"):
                if c not in self.work_orders:
                    self.work_orders[c] = None
            self.pressure = pd.DataFrame(tables["pressure_events"])
            self.sites = pd.DataFrame(tables["critical_sites"])
            self.crews = pd.DataFrame(tables["crews"])
            self.gazetteer = pd.DataFrame(tables["landmark_gazetteer"])
            try:
                self.geojson = json.loads((SAMPLES / "dma_boundaries.geojson").read_text(encoding="utf-8"))
            except Exception:
                self.geojson = {"type": "FeatureCollection", "features": []}
            # sensor feed status: derived from pressure_events (all live in baseline)
            self.sensors = {}
            for _, p in self.pressure.iterrows():
                self.sensors[p["dma_id"]] = {"sensor_id": p.get("sensor_id"), "dma_id": p["dma_id"],
                                             "feed_status": (p.get("feed_status") if isinstance(p.get("feed_status"), str) and p.get("feed_status") else "live"),
                                             "last_live_at": (p.get("ts_end") if isinstance(p.get("ts_end"), str) and p.get("ts_end") else p["ts_start"])}
            for d in self.known:  # DMAs without a pressure sensor event: feed unknown, assume live baseline
                self.sensors.setdefault(d, {"sensor_id": None, "dma_id": d, "feed_status": "live", "last_live_at": None})
            self.metric_flag_overrides = {}  # dma -> {"flags": [...], "applies_at": ts}
            n_gen = len(gen)
            self.event("baseline_loaded", metrics_original=len(real), metrics_generated=n_gen,
                       reports=len(self.reports), work_orders=len(self.work_orders))
            if not self.db.execute("SELECT COUNT(*) FROM cases").fetchone()[0]:
                self._seed_demo_case()

    def _metrics_df(self, rows):
        df = pd.DataFrame(rows)
        df["t"] = pd.to_datetime(df["ts"], utc=True)
        df["flags"] = df["data_quality_flags"].apply(lambda f: "|".join(f) if isinstance(f, list) else str(f))
        return df.sort_values(["dma_id", "t"]).reset_index(drop=True)

    def _reports_df(self, rows):
        df = pd.DataFrame(rows)
        if len(df):
            df["t"] = pd.to_datetime(df["ts"], utc=True)
        return df

    def _seed_demo_case(self):
        """One owned high-priority case so ownership is visible from the start (synthetic identities)."""
        now = iso(self.as_of)
        self.db.execute("INSERT INTO cases VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ("CASE-0001", "DMA-GUL-014", "Suspected loss - Mohammadpur Beribadh", None, "assigned",
                         "coordinator.night (synthetic)", "CREW-N1 / crew_lead_night",
                         "Acoustic survey - verify before excavation", "WO-8831", now, now, None, 0))
        self.db.commit()
        self.audit("case", "CASE-0001", "create", "coordinator.night (synthetic)", None, "new", "opened from queue")
        self.audit("case", "CASE-0001", "assign", "coordinator.night (synthetic)", "new", "assigned", "sent to CREW-N1 (crew_lead_night)")

    # ------------------------------------------------------------ live ingest
    def ingest_metrics(self, rows, source, observed=True):
        acc, rej = ingest.load_rows("dma_metrics", rows, self.known, source)
        self.log_rejections(rej)
        if acc:
            add = self._metrics_df([dict(r, source="original" if observed else "generated") for r in acc])
            m = pd.concat([self.metrics, add], ignore_index=True)
            m = m.drop_duplicates(["dma_id", "ts"], keep="last")  # idempotent replay: same key -> latest version wins
            self.metrics = m.sort_values(["dma_id", "t"]).reset_index(drop=True)
            self.version += 1
            self.advance_clock(add["t"].max())
            for d in add["dma_id"].unique():  # a fresh observation clears flag-only overrides
                self.metric_flag_overrides.pop(d, None)
        return acc, rej

    def ingest_reports(self, rows, source):
        acc, rej = ingest.load_rows("citizen_reports", rows, self.known, source)
        self.log_rejections(rej)
        if acc:
            add = self._reports_df(acc)
            self.reports = pd.concat([self.reports, add], ignore_index=True).drop_duplicates("report_id", keep="last").reset_index(drop=True)
            self.version += 1
            self.advance_clock(add["t"].max())
        return acc, rej

    def advance_clock(self, t):
        t = t.to_pydatetime() if hasattr(t, "to_pydatetime") else t
        if t > self.as_of:
            self.as_of = t


STATE = None


def get_state():
    global STATE
    if STATE is None:
        STATE = State()
    return STATE
