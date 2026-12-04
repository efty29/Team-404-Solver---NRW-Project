"""Schema-validated ingest for every Data_Pack source.

* CSV rows are coerced to the JSON-schema types (numbers, null, pipe-separated flags -> array)
  and validated with the provided JSON Schemas (Data_Pack/schemas/*.schema.json).
* Extra semantic checks: timestamps must parse as UTC ISO-8601, dma_id must exist in dma_master.
* Rejected rows are never silently dropped: each one is returned with its reason and logged.
Known data-pack quirks handled here:
  - data_quality_flags is a string in CSV ("ok", "stale|estimated") but an array in the schema
  - work_orders.assignee_role is written as the literal string "null"
  - empty CSV cells -> null; reports may lack lat/lon/dma_id_hint
"""
import csv, io, json
from pathlib import Path
import jsonschema
from .core import DATA_PACK, parse_ts, get_logger, log_event, METRICS

log = get_logger("ingest")
SCHEMA_DIR = DATA_PACK / "schemas"
FLAG_ENUM = {"ok", "estimated", "stale", "interpolated", "billing_batch"}
_SCHEMAS = {}


def schema(name):
    if name not in _SCHEMAS:
        _SCHEMAS[name] = json.loads((SCHEMA_DIR / f"{name}.schema.json").read_text(encoding="utf-8"))
    return _SCHEMAS[name]


NUMERIC = {
    "dma_master": {"centroid_lat": float, "centroid_lon": float, "population_est": int, "pipe_km_est": float},
    "dma_metrics": {"metered_consumption_kl": float, "night_flow_kl_h": float, "inflow_kl": float},
    "citizen_reports": {"lat": float, "lon": float},
    "work_orders": {"sla_hours_remaining": float},
    "pressure_events": {"pressure_kpa": float},
    "critical_sites": {"lat": float, "lon": float},
    "crews": {"max_jobs_per_shift": int},
    "landmark_gazetteer": {"lat": float, "lon": float},
}
TS_FIELDS = {
    "dma_metrics": ["ts"], "citizen_reports": ["ts"], "work_orders": ["opened_at", "closed_at"],
    "pressure_events": ["ts_start", "ts_end"], "crews": ["shift_start", "shift_end"],
    "work_order_update": ["closed_at"], "pressure_feed_status": [],
}
DMA_FIELDS = {"dma_metrics": "dma_id", "work_orders": "dma_id", "pressure_events": "dma_id",
              "critical_sites": "dma_id", "landmark_gazetteer": "dma_id"}


def _coerce(name, row):
    out = {}
    for k, v in row.items():
        if k is None:
            continue
        v = v.strip() if isinstance(v, str) else v
        if v == "" or v is None or (isinstance(v, str) and v.lower() == "null"):
            out[k] = None
            continue
        conv = NUMERIC.get(name, {}).get(k)
        if conv is not None:
            try:
                f = float(v)
                out[k] = int(f) if conv is int and f.is_integer() else (f if conv is float else v)
            except ValueError:
                out[k] = v  # leave as string -> schema validation will reject it
        else:
            out[k] = v
    if name == "dma_metrics":
        f = out.get("data_quality_flags")
        out["data_quality_flags"] = [t.strip() for t in str(f).split("|") if t.strip()] if f else None
        if out["data_quality_flags"] is None:
            out.pop("data_quality_flags")  # required -> schema error
    return out


def validate_row(name, row, known_dmas=None, coerce=True):
    """Return (clean_row, None) or (None, reason)."""
    r = _coerce(name, row) if coerce else dict(row)
    # schema validation (drop None for optional non-nullable fields so 'required' catches true gaps)
    payload = {k: v for k, v in r.items() if v is not None or k in ("ts_end", "closed_at", "duplicate_of", "dma_id_hint",
                                                                      "landmark", "lat", "lon", "assignee_role",
                                                                      "resolution_code", "notes", "parent_dma_id",
                                                                      "ground_truth_tag", "base_zone_code")}
    try:
        jsonschema.validate(payload, schema(name))
    except jsonschema.ValidationError as e:
        path = ".".join(str(p) for p in e.path) or "row"
        return None, f"schema: {path}: {e.message[:160]}"
    for f in TS_FIELDS.get(name, []):
        if r.get(f) is not None:
            try:
                parse_ts(r[f])
            except ValueError as e:
                return None, f"timestamp: {f}: {e}"
    dfield = DMA_FIELDS.get(name)
    if dfield and known_dmas is not None and r.get(dfield) not in known_dmas:
        return None, f"unknown dma_id '{r.get(dfield)}' (not in dma_master)"
    if name == "citizen_reports" and r.get("dma_id_hint") and known_dmas is not None and r["dma_id_hint"] not in known_dmas:
        r["dma_id_hint"] = None  # bad hint is not fatal; resolver will map landmark/text instead
    return r, None


def load_rows(name, rows, known_dmas=None, source="file"):
    accepted, rejected = [], []
    for i, row in enumerate(rows, start=2):  # line 1 = header
        clean, reason = validate_row(name, row, known_dmas)
        if clean is None:
            rejected.append({"source": source, "entity": name, "line": i, "reason": reason, "row": row})
            log_event(log, "ingest_row_rejected", entity=name, source=source, line=i, reason=reason)
            METRICS.inc("nrw_ingest_rows_total", {"entity": name, "result": "rejected"})
        else:
            accepted.append(clean)
            METRICS.inc("nrw_ingest_rows_total", {"entity": name, "result": "accepted"})
    log_event(log, "ingest_batch", entity=name, source=source, accepted=len(accepted), rejected=len(rejected))
    return accepted, rejected


def read_csv(path_or_text):
    if isinstance(path_or_text, Path) or (isinstance(path_or_text, str) and "\n" not in path_or_text
                                           and len(path_or_text) < 400 and Path(path_or_text).exists()):
        text = Path(path_or_text).read_text(encoding="utf-8-sig")
    else:
        text = path_or_text
    return list(csv.DictReader(io.StringIO(text)))


def load_csv(name, path_or_text, known_dmas=None, source=None):
    return load_rows(name, read_csv(path_or_text), known_dmas, source or str(path_or_text)[-60:])


def load_json_doc(name, doc, known_dmas=None, source="json"):
    """Validate a whole JSON document (scenario files)."""
    try:
        jsonschema.validate(doc, schema(name))
    except jsonschema.ValidationError as e:
        log_event(log, "ingest_doc_rejected", entity=name, source=source, reason=e.message[:200])
        METRICS.inc("nrw_ingest_docs_total", {"entity": name, "result": "rejected"})
        return None, f"schema: {e.message[:200]}"
    METRICS.inc("nrw_ingest_docs_total", {"entity": name, "result": "accepted"})
    return doc, None
