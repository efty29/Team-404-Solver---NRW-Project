"""Accounts (admin / citizen user) and the citizen complaint portal.

Security choices:
  * passwords stored only as PBKDF2-SHA256 hashes with a per-user random salt (200k iterations)
  * demo credentials come from environment variables, with documented demo defaults
  * sessions are random 32-byte tokens kept server-side with an 8 h expiry
  * the portal never asks for phone numbers or names (data minimisation); free text is PII-redacted
  * separate SQLite file (state/portal.sqlite) so a platform reset never deletes citizen submissions
"""
import os, sqlite3, hashlib, secrets, threading, time, csv, io
from datetime import datetime, timezone
from .core import STATE_DIR, iso, redact

PORTAL_DB = STATE_DIR / "portal.sqlite"
SESSION_TTL = 8 * 3600
ISSUES = {
    "no_water": ("পানি নেই / No water", "পানি আসছে না"),
    "low_pressure": ("পানির চাপ কম / Low pressure", "পানির চাপ খুব কম"),
    "leak_burst": ("পাইপ লিক বা ফাটা / Leak or burst", "পাইপ ফেটে পানি পড়ছে"),
    "dirty_water": ("ময়লা বা দুর্গন্ধযুক্ত পানি / Dirty water", "ময়লা পানি আসছে"),
    "other": ("অন্য সমস্যা / Other", "পানির সমস্যা"),
}
DEMO_USERS = [
    (os.getenv("ADMIN_EMAIL", "admin@nrw.gov.bd"), os.getenv("ADMIN_PASSWORD", "Admin@2026"), "admin", "Control Room Admin"),
    (os.getenv("USER_EMAIL", "user@nrw.demo"), os.getenv("USER_PASSWORD", "User@2026"), "user", "Demo Citizen"),
]


def _hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000).hex()


class Portal:
    def __init__(self):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(PORTAL_DB, check_same_thread=False)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS users(email TEXT PRIMARY KEY, name TEXT, role TEXT, salt TEXT, pw_hash TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS portal_reports(report_id TEXT PRIMARY KEY, submitted_by TEXT, submitted_at TEXT, ts TEXT,
            issue TEXT, area TEXT, dma_id_hint TEXT, landmark TEXT, text TEXT, language TEXT, lat REAL, lon REAL,
            status TEXT DEFAULT 'pending', ingested_at TEXT);
        """)
        for email, pw, role, name in DEMO_USERS:
            if not self.db.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                salt = secrets.token_hex(16)
                self.db.execute("INSERT INTO users VALUES(?,?,?,?,?,?)", (email.lower(), name, role, salt, _hash(pw, salt), iso(datetime.now(timezone.utc))))
        self.db.commit()
        self.sessions = {}

    # ---------------- auth
    def login(self, email, password):
        r = self.db.execute("SELECT email,name,role,salt,pw_hash FROM users WHERE email=?", ((email or "").strip().lower(),)).fetchone()
        if not r or not secrets.compare_digest(_hash(password or "", r[3]), r[4]):
            return None
        token = secrets.token_urlsafe(32)
        self.sessions[token] = {"email": r[0], "name": r[1], "role": r[2], "exp": time.time() + SESSION_TTL}
        return {"token": token, "email": r[0], "name": r[1], "role": r[2]}

    def whoami(self, token):
        s = self.sessions.get(token or "")
        if not s or s["exp"] < time.time():
            self.sessions.pop(token or "", None)
            return None
        return s

    def logout(self, token):
        self.sessions.pop(token or "", None)

    # ---------------- reports
    def submit(self, user, issue, area_dma, landmark, text, lat, lon, ops_ts):
        with self.lock:
            n = self.db.execute("SELECT COUNT(*) FROM portal_reports").fetchone()[0] + 1
            rid = f"RPT-U-{n:04d}"
            base = ISSUES[issue][1]
            body = redact((text or "").strip())[:1500]
            full = f"{base}। {body}" if body else base
            lang = "mixed" if any("a" <= c.lower() <= "z" for c in body) else "bn"
            self.db.execute("INSERT INTO portal_reports(report_id,submitted_by,submitted_at,ts,issue,area,dma_id_hint,landmark,text,language,lat,lon)"
                            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                            (rid, user["email"], iso(datetime.now(timezone.utc)), ops_ts, issue, area_dma, area_dma, landmark or None, full, lang, lat, lon))
            self.db.commit()
        return rid

    COLS = ["report_id", "submitted_by", "submitted_at", "ts", "issue", "area", "dma_id_hint", "landmark", "text", "language",
            "lat", "lon", "status", "ingested_at"]

    def list(self, email=None):
        q = f"SELECT {','.join(self.COLS)} FROM portal_reports" + (" WHERE submitted_by=?" if email else "") + " ORDER BY report_id DESC"
        return [dict(zip(self.COLS, r)) for r in self.db.execute(q, (email,) if email else ())]

    def as_citizen_reports(self, only_pending=False):
        """Rows in the exact citizen_reports schema, so the CSV can be uploaded through normal ingest."""
        rows = [r for r in self.list() if not only_pending or r["status"] == "pending"]
        return [{"report_id": r["report_id"], "ts": r["ts"], "channel": "app", "text": r["text"], "language": r["language"],
                 "landmark": r["landmark"] or "", "dma_id_hint": r["dma_id_hint"] or "",
                 "lat": "" if r["lat"] is None else r["lat"], "lon": "" if r["lon"] is None else r["lon"], "duplicate_of": ""} for r in rows]

    def csv_text(self):
        buf = io.StringIO()
        cols = ["report_id", "ts", "channel", "text", "language", "landmark", "dma_id_hint", "lat", "lon", "duplicate_of"]
        w = csv.DictWriter(buf, fieldnames=cols); w.writeheader(); w.writerows(self.as_citizen_reports())
        return buf.getvalue()

    def mark_ingested(self, ids):
        with self.lock:
            self.db.executemany("UPDATE portal_reports SET status='ingested', ingested_at=? WHERE report_id=?", [(iso(datetime.now(timezone.utc)), i) for i in ids])
            self.db.commit()


_P = None


def get_portal():
    global _P
    if _P is None:
        _P = Portal()
    return _P
