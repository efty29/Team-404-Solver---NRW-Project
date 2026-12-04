"""Shared config, structured JSON logging (with PII redaction), time helpers, metrics registry."""
import json, logging, os, re, sys, time, threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_PACK = Path(os.getenv("DATA_PACK", ROOT / "data" / "Data_Pack"))
STATE_DIR = Path(os.getenv("STATE_DIR", ROOT / "state"))
STATE_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = STATE_DIR / "nrw.sqlite"
LOG_PATH = STATE_DIR / "app.log"

# Simulated "operations clock": the data pack describes the evening of 2025-12-01 (UTC).
BASE_AS_OF = os.getenv("AS_OF", "2025-12-01T18:30:00Z")
POLICY_VERSION = "fusion-policy-1.3.0"
MODEL_VERSION = "roles-1.2.0 (temporal: robust-z+CUSUM+IsolationForest; reports: tfidf-char+concepts; hydraulic: hybrid; impact: MCDA)"

# ---------------------------------------------------------------- time helpers
def parse_ts(s):
    """Parse ISO-8601 UTC timestamps ('Z'). Returns aware datetime or raises ValueError."""
    if s is None or (isinstance(s, float) and s != s):
        raise ValueError("missing timestamp")
    s = str(s).strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$", s):
        raise ValueError(f"invalid timestamp '{s}'")
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt is not None else None


def to_local_str(dt):
    """Bangladesh local time (UTC+6) for operator display."""
    from datetime import timedelta
    return (dt + timedelta(hours=6)).strftime("%d %b %H:%M") + " BST"


# ---------------------------------------------------------------- logging with PII redaction
PII_PATTERNS = [
    (re.compile(r"(?:\+?88)?01[3-9]\d{8}"), "[PHONE]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[EMAIL]"),
    (re.compile(r"\b\d{10,17}\b"), "[ID-NUMBER]"),
]


def redact(text):
    if not isinstance(text, str):
        return text
    for p, r in PII_PATTERNS:
        text = p.sub(r, text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, rec):
        d = {"ts": iso(datetime.now(timezone.utc)), "level": rec.levelname, "logger": rec.name, "msg": redact(rec.getMessage())}
        extra = getattr(rec, "extra_fields", None)
        if extra:
            d.update({k: redact(v) if isinstance(v, str) else v for k, v in extra.items()})
        return json.dumps(d, ensure_ascii=False, default=str)


def get_logger(name):
    lg = logging.getLogger(name)
    if not lg.handlers:
        lg.setLevel(logging.INFO)
        h = logging.StreamHandler(sys.stdout); h.setFormatter(JsonFormatter()); lg.addHandler(h)
        fh = logging.FileHandler(LOG_PATH, encoding="utf-8"); fh.setFormatter(JsonFormatter()); lg.addHandler(fh)
        lg.propagate = False
    return lg


def log_event(logger, msg, **fields):
    logger.info(msg, extra={"extra_fields": fields})


# ---------------------------------------------------------------- tiny Prometheus-style metrics registry
class Metrics:
    BUCKETS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5]

    def __init__(self):
        self.lock = threading.Lock()
        self.counters = {}
        self.hist = {}
        self.gauges = {}

    def inc(self, name, labels=None, v=1):
        key = (name, tuple(sorted((labels or {}).items())))
        with self.lock:
            self.counters[key] = self.counters.get(key, 0) + v

    def gauge(self, name, v, labels=None):
        with self.lock:
            self.gauges[(name, tuple(sorted((labels or {}).items())))] = v

    def observe(self, name, v, labels=None):
        key = (name, tuple(sorted((labels or {}).items())))
        with self.lock:
            h = self.hist.setdefault(key, {"buckets": [0] * len(self.BUCKETS), "sum": 0.0, "count": 0})
            for i, b in enumerate(self.BUCKETS):
                if v <= b:
                    h["buckets"][i] += 1
            h["sum"] += v; h["count"] += 1

    @staticmethod
    def _lbl(lbls, extra=None):
        items = list(lbls) + (list(extra.items()) if extra else [])
        return "{" + ",".join(f'{k}="{v}"' for k, v in items) + "}" if items else ""

    def render(self):
        out = []
        with self.lock:
            for (n, l), v in sorted(self.counters.items()):
                out.append(f"{n}{self._lbl(l)} {v}")
            for (n, l), v in sorted(self.gauges.items()):
                out.append(f"{n}{self._lbl(l)} {v}")
            for (n, l), h in sorted(self.hist.items()):
                for b, c in zip(self.BUCKETS, h["buckets"]):
                    out.append(f"{n}_bucket{self._lbl(l, {'le': b})} {c}")
                out.append(f"{n}_bucket{self._lbl(l, {'le': '+Inf'})} {h['count']}")
                out.append(f"{n}_sum{self._lbl(l)} {round(h['sum'], 6)}")
                out.append(f"{n}_count{self._lbl(l)} {h['count']}")
        return "\n".join(out) + "\n"


METRICS = Metrics()
STARTED_AT = time.time()
