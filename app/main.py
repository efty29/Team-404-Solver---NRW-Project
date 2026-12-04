"""FastAPI service: ingest, ranked queue, DMA detail, case workflow, scenario replay, fault injection,
health / readiness / Prometheus metrics. Run: uvicorn app.main:app --port 8000"""
import io, csv, json, time, uuid, os, copy
from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Query
from fastapi.responses import PlainTextResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from .core import METRICS, STARTED_AT, LOG_PATH, POLICY_VERSION, MODEL_VERSION, iso, get_logger, log_event, redact
from .store import get_state
from . import ingest, cases, scenarios
from .portal import get_portal, ISSUES
from .fusion import compute_queue, POLICY_RULES

log = get_logger("api")
app = FastAPI(title="NRW Command Platform - Water Loss & Leak Prioritization", version="1.0.0",
              description="Decision support only: ranks DMAs for human review. Never changes billing, service or valves.")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN")  # optional; if set, /admin and /reset require header X-Admin-Token
_CACHE = {"version": None, "queue": None, "computed_at": None}
import threading
_QLOCK = threading.Lock()  # single-flight: concurrent requests wait for one recompute instead of stampeding
ENTITIES = {"dma_metrics", "citizen_reports", "work_orders", "pressure_events"}


@app.middleware("http")
async def observe(request: Request, call_next):
    rid = request.headers.get("x-request-id", uuid.uuid4().hex[:12])
    t0 = time.perf_counter()
    try:
        resp = await call_next(request)
        status = resp.status_code
    except Exception as e:
        status = 500
        log_event(log, "unhandled_error", path=request.url.path, error=redact(str(e))[:300], request_id=rid)
        resp = JSONResponse({"detail": "internal error", "request_id": rid}, status_code=500)
    dt = time.perf_counter() - t0
    route = request.scope.get("route").path if request.scope.get("route") else request.url.path
    METRICS.inc("nrw_http_requests_total", {"route": route, "method": request.method, "status": str(status)})
    METRICS.observe("nrw_http_request_seconds", dt, {"route": route})
    resp.headers["x-request-id"] = rid
    if not route.startswith(("/health", "/metrics")):
        log_event(log, "http", method=request.method, route=route, status=status, ms=round(dt * 1000, 1), request_id=rid)
    return resp


def _admin(request: Request):
    if ADMIN_TOKEN and request.headers.get("x-admin-token") != ADMIN_TOKEN:
        raise HTTPException(401, "admin token required")


def queue():
    """Cached queue; recomputed only when data/faults change. If the DB is down we still serve the
    last good snapshot (read-only), flagged as such."""
    st = get_state()
    if st.faults.get("db_down") and _CACHE.get("last_good"):
        snap = copy.copy(_CACHE["last_good"])
        snap["read_only"] = True; snap["mode"] = "cached_snapshot"
        snap["banner"] = f"DATABASE DOWN - showing cached snapshot computed {snap['computed_at']} (as of {snap['as_of']}); read-only, case actions disabled"
        METRICS.inc("nrw_snapshot_served_total")
        return snap
    key = (st.version, json.dumps(st.faults, sort_keys=True))
    if _CACHE["version"] == key and _CACHE["queue"] is not None:
        return _CACHE["queue"]
    with _QLOCK:
        key = (st.version, json.dumps(st.faults, sort_keys=True))
        if _CACHE["version"] == key and _CACHE["queue"] is not None:
            return _CACHE["queue"]
        return _recompute(st, key)


def _recompute(st, key):
    t0 = time.perf_counter()
    q = compute_queue(st)
    METRICS.observe("nrw_queue_compute_seconds", time.perf_counter() - t0)
    q["computed_at"] = iso(__import__("datetime").datetime.now(__import__("datetime").timezone.utc))
    q["read_only"] = bool(st.faults.get("db_down"))
    if st.faults.get("db_down"):
        q["banner"] = ((q.get("banner") or "") + " | DATABASE DOWN - read-only mode; case actions disabled").strip(" |")
    else:
        try:
            st.db.execute("INSERT INTO snapshots(ts, as_of, payload) VALUES(?,?,?)",
                          (q["computed_at"], q["as_of"], json.dumps({"items": [{k: i[k] for k in ("rank", "dma_id", "priority_score", "confidence", "category")} for i in q["items"]]})))
            st.db.execute("DELETE FROM snapshots WHERE id NOT IN (SELECT id FROM snapshots ORDER BY id DESC LIMIT 100)")
            st.db.commit()
        except Exception:
            pass
    _CACHE.update(version=key, queue=q)
    if not st.faults.get("db_down"):
        _CACHE["last_good"] = q
    return q


@app.get("/", include_in_schema=False)
def root():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/docs")


# ------------------------------------------------------------------ health & observability
@app.get("/health")
def health():
    return {"status": "ok", "uptime_s": round(time.time() - STARTED_AT, 1)}


@app.get("/ready")
def ready():
    st = get_state()
    db_ok = not st.faults.get("db_down")
    if db_ok:
        try:
            st.db.execute("SELECT 1").fetchone()
        except Exception:
            db_ok = False
    body = {"ready": True, "db": "ok" if db_ok else "down (read-only mode)", "faults": st.faults,
            "ingest_status": st.global_ingest_status, "as_of": iso(st.as_of), "policy_version": POLICY_VERSION,
            "model_version": MODEL_VERSION, "applied_scenarios": st.applied_scenarios,
            "sensors": list(st.sensors.values())}
    return body


@app.get("/metrics", response_class=PlainTextResponse)
def metrics():
    st = get_state()
    METRICS.gauge("nrw_uptime_seconds", round(time.time() - STARTED_AT, 1))
    METRICS.gauge("nrw_fault_active", int(bool(st.faults.get("model_down"))), {"fault": "model_down"})
    METRICS.gauge("nrw_fault_active", int(bool(st.faults.get("db_down"))), {"fault": "db_down"})
    METRICS.gauge("nrw_fault_active", int(bool(st.faults.get("role_down"))), {"fault": "role_down"})
    for s in st.sensors.values():
        if s.get("sensor_id"):
            METRICS.gauge("nrw_sensor_live", int(s["feed_status"] == "live"), {"sensor": s["sensor_id"]})
    return METRICS.render()


@app.get("/logs")
def logs(n: int = 100):
    try:
        lines = LOG_PATH.read_text(encoding="utf-8").splitlines()[-min(n, 500):]
    except Exception:
        lines = []
    return {"lines": lines}


@app.get("/events")
def events():
    return {"events": get_state().events[-100:][::-1]}


# ------------------------------------------------------------------ queue & detail
@app.get("/queue")
def get_queue(limit: int = 50, category: str | None = None, review_only: bool = False):
    q = copy.copy(queue())
    items = q["items"]
    if category:
        items = [i for i in items if i["category"] == category]
    if review_only:
        items = [i for i in items if i["review_required"]]
    q["items"] = items[:limit]
    q.pop("report_details", None)
    return q


@app.get("/policy")
def policy():
    from .fusion import PRIOR, CAP
    from .roles import hydraulic, impact
    return {"policy_version": POLICY_VERSION, "model_version": MODEL_VERSION, "rules": POLICY_RULES,
            "role_weights": PRIOR, "confidence_caps": CAP, "hydraulic_weights": {"pressure": hydraulic.W_PRESSURE, "work_orders": hydraulic.W_WO},
            "impact_weights": impact.W, "confidence_bands": {"high": ">=0.75", "medium": "0.50-0.75", "low": "<0.50"}}


@app.get("/dma/{dma_id}")
def dma_detail(dma_id: str):
    st = get_state()
    if dma_id not in st.known:
        raise HTTPException(404, f"unknown DMA {dma_id}")
    q = queue()
    item = next(i for i in q["items"] if i["dma_id"] == dma_id)
    m = st.metrics[st.metrics["dma_id"] == dma_id].tail(35)
    series = [{"ts": r["ts"], "consumption": r["metered_consumption_kl"], "inflow": r["inflow_kl"], "night_flow": r["night_flow_kl_h"],
               "apparent_loss": (None if r["inflow_kl"] != r["inflow_kl"] else round(r["inflow_kl"] - r["metered_consumption_kl"], 1)),
               "flags": r["flags"], "source": r["source"]} for _, r in m.iterrows()]
    reps = [d for d in q.get("report_details", []) if d["dma"] == dma_id]
    wo = st.work_orders[st.work_orders["dma_id"] == dma_id]
    sites = st.sites[st.sites["dma_id"] == dma_id]
    geo = [f for f in st.geojson.get("features", []) if f["properties"].get("dma_id") == dma_id]
    return {"item": item, "series": series, "reports": reps,
            "work_orders": json.loads(wo.to_json(orient="records")), "critical_sites": json.loads(sites.to_json(orient="records")),
            "sensor": st.sensors.get(dma_id), "boundary": geo[0] if geo else None,
            "master": json.loads(st.dma.loc[[dma_id]].to_json(orient="records"))[0]}


@app.get("/reports/review")
def reports_review():
    q = queue()
    return {"needs_review": q.get("review_reports", []), "all": q.get("report_details", [])}


@app.get("/map")
def map_data():
    st = get_state(); q = queue()
    return {"dmas": [{k: i[k] for k in ("dma_id", "dma_name", "lat", "lon", "priority_score", "confidence", "category", "rank", "review_required")}
                     for i in q["items"]],
            "sites": json.loads(st.sites.to_json(orient="records")), "boundaries": st.geojson}


# ------------------------------------------------------------------ ingest
@app.post("/ingest/{entity}")
async def ingest_file(entity: str, file: UploadFile = File(...)):
    st = get_state()
    if entity not in ENTITIES:
        raise HTTPException(400, f"entity must be one of {sorted(ENTITIES)}")
    raw = await file.read()
    if len(raw) > 5_000_000:
        raise HTTPException(413, "file too large (5 MB max)")
    text = raw.decode("utf-8-sig", errors="replace")
    src = f"upload:{file.filename}"
    try:
        if file.filename.lower().endswith(".json"):
            doc = json.loads(text); rows = doc if isinstance(doc, list) else doc.get("rows", [doc])
            rows = [{k: ("|".join(v) if isinstance(v, list) else ("" if v is None else str(v))) for k, v in r.items()} for r in rows]
        else:
            rows = ingest.read_csv(text)
    except Exception as e:
        raise HTTPException(400, f"could not parse file: {e}")
    if entity == "dma_metrics":
        acc, rej = st.ingest_metrics(rows, src)
    elif entity == "citizen_reports":
        acc, rej = st.ingest_reports(rows, src)
    elif entity == "work_orders":
        acc, rej = ingest.load_rows("work_orders", rows, st.known, src); st.log_rejections(rej)
        for r in acc:  # merge by wo_id; existing owner role preserved unless provided
            cases.sync_work_order(st, {k: r.get(k) for k in ("wo_id", "status", "closed_at", "resolution_code", "notes")}, actor=src) \
                if r["wo_id"] in set(st.work_orders["wo_id"]) else None
        import pandas as pd
        new = [r for r in acc if r["wo_id"] not in set(st.work_orders["wo_id"])]
        if new:
            st.work_orders = pd.concat([st.work_orders, pd.DataFrame(new)], ignore_index=True); st.version += 1
    else:
        acc, rej = ingest.load_rows("pressure_events", rows, st.known, src); st.log_rejections(rej)
        if acc:
            import pandas as pd
            st.pressure = pd.concat([st.pressure, pd.DataFrame(acc)], ignore_index=True).drop_duplicates("event_id", keep="last"); st.version += 1
    st.event("ingest", entity=entity, source=src, accepted=len(acc), rejected=len(rej))
    return {"entity": entity, "accepted": len(acc), "rejected": len(rej),
            "rejections": [{"line": r["line"], "reason": r["reason"]} for r in rej][:200]}


@app.get("/ingest/rejections")
def rejections(limit: int = 200):
    st = get_state()
    rows = st.db.execute("SELECT ts,source,entity,line,reason,row_json FROM ingest_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return {"rejections": [dict(zip(["ts", "source", "entity", "line", "reason", "row"], r)) for r in rows]}


# ------------------------------------------------------------------ scenarios
@app.get("/scenarios")
def list_scenarios():
    return {"scenarios": scenarios.DESCR, "applied": get_state().applied_scenarios}


@app.post("/scenarios/{sid}/replay")
def replay(sid: str):
    try:
        return scenarios.replay(get_state(), sid)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except cases.CaseError as e:
        raise HTTPException(e.code, str(e))


@app.post("/reset")
def reset(request: Request):
    _admin(request)
    st = get_state()
    st.faults.update(model_down=False, role_down=None, db_down=False)
    st.load_baseline(reset_db=True)
    return {"reset": True, "as_of": iso(st.as_of)}


# ------------------------------------------------------------------ cases
class CaseCreate(BaseModel):
    dma_id: str = Field(pattern=r"^DMA-[A-Z]{3}-[0-9]{3}$")
    actor: str = Field(min_length=2, max_length=60)
    title: str | None = Field(default=None, max_length=200)


class CaseAction(BaseModel):
    action: str = Field(pattern=r"^(assign|reassign|acknowledge|start|resolve|close|escalate|reopen)$")
    actor: str = Field(min_length=2, max_length=60)
    note: str = Field(default="", max_length=1000)
    assignee: str | None = Field(default=None, max_length=80)
    owner: str | None = Field(default=None, max_length=80)
    review_ack: bool = False
    reviewer: str | None = Field(default=None, max_length=60)


@app.get("/cases")
def get_cases():
    st = get_state()
    return {"cases": cases.list_cases(st), "read_only": bool(st.faults.get("db_down"))}


@app.get("/cases/{case_id}")
def get_case(case_id: str):
    try:
        return cases.get_case(get_state(), case_id)
    except cases.CaseError as e:
        raise HTTPException(e.code, str(e))


@app.post("/cases")
def create_case(body: CaseCreate):
    st = get_state()
    item = next((i for i in queue()["items"] if i["dma_id"] == body.dma_id), None)
    try:
        return cases.create_case(st, body.dma_id, body.actor, item, body.title)
    except cases.CaseError as e:
        raise HTTPException(e.code, str(e))


@app.post("/cases/{case_id}/transition")
def case_transition(case_id: str, body: CaseAction):
    try:
        return cases.transition(get_state(), case_id, body.action, body.actor, body.note, body.assignee, body.owner,
                                body.review_ack, body.reviewer)
    except cases.CaseError as e:
        raise HTTPException(e.code, str(e))


@app.get("/audit")
def audit(limit: int = 500, fmt: str = Query("json", pattern="^(json|csv)$")):
    st = get_state()
    rows = st.db.execute("SELECT id,ts,entity,entity_id,action,actor,from_status,to_status,note FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    cols = ["id", "ts", "entity", "entity_id", "action", "actor", "from_status", "to_status", "note"]
    if fmt == "csv":
        buf = io.StringIO(); w = csv.writer(buf); w.writerow(cols); w.writerows(rows)
        return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=audit.csv"})
    return {"audit": [dict(zip(cols, r)) for r in rows]}


# ------------------------------------------------------------------ fault injection (resilience demo)
class Faults(BaseModel):
    model_down: bool | None = None
    db_down: bool | None = None
    role_down: str | None = Field(default=None, pattern=r"^(temporal|hydraulic|reports|impact|none)$")


@app.get("/admin/faults")
def get_faults():
    return get_state().faults


@app.post("/admin/faults")
def set_faults(body: Faults, request: Request):
    _admin(request)
    st = get_state()
    if body.model_down is not None:
        st.faults["model_down"] = body.model_down
    if body.db_down is not None:
        st.faults["db_down"] = body.db_down
    if body.role_down is not None:
        st.faults["role_down"] = None if body.role_down == "none" else body.role_down
    st.event("faults_changed", **{k: v for k, v in st.faults.items()})
    return st.faults


# ------------------------------------------------------------------ accounts & citizen portal
class Login(BaseModel):
    email: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=120)


class PortalReport(BaseModel):
    issue: str = Field(pattern=r"^(no_water|low_pressure|leak_burst|dirty_water|other)$")
    dma_id: str = Field(pattern=r"^DMA-[A-Z]{3}-[0-9]{3}$")
    landmark: str | None = Field(default=None, max_length=120)
    text: str = Field(default="", max_length=1500)
    lat: float | None = Field(default=None, ge=20.5, le=26.7)
    lon: float | None = Field(default=None, ge=88.0, le=92.7)


def _session(request: Request, role=None):
    tok = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    s = get_portal().whoami(tok)
    if not s:
        raise HTTPException(401, "login required")
    if role and s["role"] != role:
        raise HTTPException(403, f"{role} role required")
    return s


@app.post("/auth/login")
def auth_login(body: Login):
    r = get_portal().login(body.email, body.password)
    METRICS.inc("nrw_logins_total", {"result": "ok" if r else "fail"})
    if not r:
        log_event(log, "login_failed", email=redact(body.email))
        raise HTTPException(401, "invalid email or password")
    get_state().event("login", role=r["role"])
    return r


@app.post("/auth/logout")
def auth_logout(request: Request):
    get_portal().logout((request.headers.get("authorization") or "").removeprefix("Bearer ").strip())
    return {"ok": True}


@app.get("/auth/me")
def auth_me(request: Request):
    s = _session(request)
    return {k: s[k] for k in ("email", "name", "role")}


@app.get("/portal/options")
def portal_options():
    st = get_state()
    areas = [{"dma_id": d, "name": r["name"]} for d, r in st.dma.iterrows()]
    lms = [{"landmark": g["landmark"], "dma_id": g["dma_id"]} for _, g in st.gazetteer.iterrows()]
    return {"areas": areas, "landmarks": lms, "issues": {k: v[0] for k, v in ISSUES.items()}}


@app.post("/portal/reports")
def portal_submit(body: PortalReport, request: Request):
    s = _session(request)
    st = get_state()
    if body.dma_id not in st.known:
        raise HTTPException(400, "unknown area")
    rid = get_portal().submit(s, body.issue, body.dma_id, body.landmark, body.text, body.lat, body.lon, iso(st.as_of))
    METRICS.inc("nrw_portal_reports_total", {"issue": body.issue})
    st.event("portal_report", report_id=rid, dma=body.dma_id, issue=body.issue)
    return {"report_id": rid, "status": "pending", "message": "Thank you - your report is queued for the control room."}


@app.get("/portal/reports/mine")
def portal_mine(request: Request):
    s = _session(request)
    return {"reports": get_portal().list(s["email"])}


@app.get("/admin/portal/reports")
def portal_all(request: Request):
    _session(request, "admin")
    return {"reports": get_portal().list()}


@app.get("/admin/portal/reports.csv")
def portal_csv(request: Request):
    _session(request, "admin")
    return Response(get_portal().csv_text(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=portal_citizen_reports.csv"})


@app.post("/admin/portal/ingest")
def portal_ingest(request: Request):
    """Push pending portal submissions through the SAME validated ingest path as any other source."""
    s = _session(request, "admin")
    st = get_state(); p = get_portal()
    rows = [{k: str(v) for k, v in r.items()} for r in p.as_citizen_reports(only_pending=True)]
    if not rows:
        return {"accepted": 0, "rejected": 0, "message": "no pending reports"}
    acc, rej = st.ingest_reports(rows, f"portal:{s['email']}")
    p.mark_ingested([r["report_id"] for r in acc])
    st.audit("portal", "batch", "ingest", s["email"], "pending", "ingested", f"{len(acc)} accepted, {len(rej)} rejected")
    return {"accepted": len(acc), "rejected": len(rej), "rejections": [r["reason"] for r in rej]}
