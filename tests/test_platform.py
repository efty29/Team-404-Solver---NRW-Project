"""API-level tests. Run: pytest -q"""
import os, tempfile, pathlib
os.environ["STATE_DIR"] = tempfile.mkdtemp(prefix="nrw_test_")
import pytest
from fastapi.testclient import TestClient
from app.main import app

ROOT = pathlib.Path(__file__).resolve().parents[1]
DP = ROOT / "data" / "Data_Pack"
c = TestClient(app)


@pytest.fixture(autouse=True)
def fresh():
    c.post("/reset")
    yield
    c.post("/admin/faults", json={"model_down": False, "db_down": False, "role_down": "none"})


def item(dma):
    return next(i for i in c.get("/queue").json()["items"] if i["dma_id"] == dma)


def test_health_ready_metrics():
    assert c.get("/health").json()["status"] == "ok"
    assert c.get("/ready").json()["db"] == "ok"
    assert "nrw_http_requests_total" in c.get("/metrics").text or c.get("/metrics").status_code == 200


def test_queue_has_explicit_factors_and_no_auto_dispatch():
    q = c.get("/queue").json()
    top = q["items"][0]
    assert top["dma_id"] == "DMA-GUL-014"
    assert top["factors"] and top["evidence"] and "P10_no_auto_dispatch" in top["policies_fired"]


def test_invalid_ingest_rejected_and_logged():
    r = c.post("/ingest/dma_metrics", files={"file": ("invalid.csv", (DP / "samples/invalid_ingest.csv").read_bytes())}).json()
    assert r["accepted"] == 0 and r["rejected"] == 6
    assert len(c.get("/ingest/rejections").json()["rejections"]) >= 6


def test_ground_truth_not_used():
    """Changing the ground_truth_tag must not change the ranking."""
    before = item("DMA-GUL-014")["priority_score"]
    csv = (DP / "samples/dma_metrics.csv").read_text().replace("physical_leak_onset", "")
    c.post("/ingest/dma_metrics", files={"file": ("m.csv", csv)})
    assert item("DMA-GUL-014")["priority_score"] == before


def test_scenario_a_billing():
    c.post("/scenarios/A/replay")
    assert item("DMA-JTR-002")["category"] == "billing_metering_review"


def test_scenario_b_report_flood():
    c.post("/scenarios/B/replay")
    it = item("DMA-DHN-003")
    assert it["category"] == "verification_needed" and it["review_required"] and it["confidence"] <= 0.55
    sig = it["roles"]["reports"]["signals"]
    assert sig["unique_posts"] < sig["in_window"]


def test_scenario_c_stale():
    c.post("/scenarios/C/replay")
    assert item("DMA-GUL-014")["confidence"] <= 0.6 and item("DMA-MDP-007")["confidence"] <= 0.5
    assert c.get("/queue").json()["global_ingest_status"] == "degraded"


def test_scenario_d_multicause():
    c.post("/scenarios/D/replay")
    assert item("DMA-MDP-007")["category"] == "multi_cause"


def test_scenario_e_closure_and_audit():
    r = c.post("/scenarios/E/replay").json()
    assert "CASE-0001" in str(r["log"])
    case = c.get("/cases/CASE-0001").json()
    assert case["status"] == "resolved" and case["owner"].startswith("coordinator")
    assert any(a["action"] == "resolve" for a in case["audit"])


def test_case_workflow_and_review_guard():
    c.post("/scenarios/B/replay")
    cid = c.post("/cases", json={"dma_id": "DMA-DHN-003", "actor": "op.test"}).json()["case_id"]
    r = c.post(f"/cases/{cid}/transition", json={"action": "assign", "actor": "op.test", "assignee": "CREW-N1"})
    assert r.status_code == 409  # low-confidence item cannot be field-dispatched without human review
    r = c.post(f"/cases/{cid}/transition", json={"action": "assign", "actor": "op.test", "assignee": "CREW-N1", "review_ack": True, "reviewer": "eng.x"})
    assert r.json()["status"] == "assigned"
    for a in ("acknowledge", "start"):
        assert c.post(f"/cases/{cid}/transition", json={"action": a, "actor": "crew"}).status_code == 200
    assert c.post(f"/cases/{cid}/transition", json={"action": "resolve", "actor": "crew"}).status_code == 400  # note required
    assert c.post(f"/cases/{cid}/transition", json={"action": "escalate", "actor": "crew", "note": "needs excavation"}).json()["status"] == "escalated"
    assert len(c.get(f"/cases/{cid}").json()["audit"]) >= 5


def test_fault_model_down_fallback():
    c.post("/admin/faults", json={"model_down": True})
    q = c.get("/queue").json()
    assert q["mode"] == "fallback" and all(i["review_required"] for i in q["items"])


def test_fault_role_down():
    c.post("/admin/faults", json={"role_down": "reports"})
    q = c.get("/queue").json()
    assert "reports" in q["role_gaps"] and len(q["items"]) == 8


def test_fault_db_down_read_only():
    c.get("/queue")
    c.post("/admin/faults", json={"db_down": True})
    q = c.get("/queue").json()
    assert q["read_only"] and q["mode"] == "cached_snapshot"
    assert c.post("/cases", json={"dma_id": "DMA-MDP-007", "actor": "op.test"}).status_code == 503


def test_ambiguous_location_flagged_for_review():
    csv = ("report_id,ts,channel,text,language,landmark,dma_id_hint,lat,lon,duplicate_of\n"
           "RPT-T-1,2025-12-01T18:10:00Z,social,Mirpur e pani nai,en,,,,,\n")
    c.post("/ingest/citizen_reports", files={"file": ("r.csv", csv)})
    rv = c.get("/reports/review").json()["needs_review"]
    assert any(r["report_id"] == "RPT-T-1" for r in rv)


def test_login_roles_and_portal_flow():
    assert c.post("/auth/login", json={"email": "admin@nrw.gov.bd", "password": "nope"}).status_code == 401
    ut = c.post("/auth/login", json={"email": "user@nrw.demo", "password": "User@2026"}).json()["token"]
    at = c.post("/auth/login", json={"email": "admin@nrw.gov.bd", "password": "Admin@2026"}).json()["token"]
    U, A = {"authorization": f"Bearer {ut}"}, {"authorization": f"Bearer {at}"}
    r = c.post("/portal/reports", headers=U, json={"issue": "low_pressure", "dma_id": "DMA-UTT-011", "text": "pani kom, 01712345678"})
    assert r.status_code == 200
    assert c.get("/admin/portal/reports", headers=U).status_code == 403  # citizens cannot see the inbox
    csv = c.get("/admin/portal/reports.csv", headers=A).text
    assert "report_id,ts,channel" in csv and "01712345678" not in csv  # schema-compatible, phone redacted
    assert c.post("/admin/portal/ingest", headers=A).json()["accepted"] >= 1
