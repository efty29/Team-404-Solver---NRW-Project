"""Case workflow: create -> assign -> acknowledge -> in_progress -> resolved -> closed, with escalate at any
open stage. Every transition writes an audit row (who, when, from, to, note). Guardrails:
  * assignment needs a named owner (accountability)
  * a case whose queue item is review_required cannot be sent to a field crew unless a named reviewer
    confirms the human review (review_ack) - the platform never auto-dispatches
  * no transition changes billing, service or valves; it only records operator decisions
"""
from .core import iso, METRICS

TRANSITIONS = {
    "new": {"assign", "escalate", "close"},
    "assigned": {"acknowledge", "escalate", "reassign"},
    "acknowledged": {"start", "escalate", "reassign"},
    "in_progress": {"resolve", "escalate"},
    "escalated": {"assign", "reassign", "resolve"},
    "resolved": {"close", "reopen"},
    "closed": {"reopen"},
}
TARGET = {"assign": "assigned", "reassign": "assigned", "acknowledge": "acknowledged", "start": "in_progress",
          "resolve": "resolved", "close": "closed", "escalate": "escalated", "reopen": "assigned"}
COLS = ["case_id", "dma_id", "title", "priority_rank", "status", "owner", "assigned_to", "next_step", "linked_wo",
        "created_at", "updated_at", "confidence", "review_required"]


class CaseError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg); self.code = code


def _db_ok(state):
    if state.faults.get("db_down"):
        raise CaseError("Database unavailable - platform is in READ-ONLY mode (cached snapshot). Case changes are blocked, not lost; retry when DB recovers.", 503)


def list_cases(state):
    rows = state.db.execute(f"SELECT {','.join(COLS)} FROM cases ORDER BY case_id").fetchall()
    return [dict(zip(COLS, r)) for r in rows]


def get_case(state, case_id):
    r = state.db.execute(f"SELECT {','.join(COLS)} FROM cases WHERE case_id=?", (case_id,)).fetchone()
    if not r:
        raise CaseError(f"case {case_id} not found", 404)
    c = dict(zip(COLS, r))
    c["audit"] = [dict(zip(["ts", "action", "actor", "from_status", "to_status", "note"], a)) for a in state.db.execute(
        "SELECT ts,action,actor,from_status,to_status,note FROM audit WHERE entity='case' AND entity_id=? ORDER BY id", (case_id,))]
    return c


def create_case(state, dma_id, actor, queue_item=None, title=None, linked_wo=None):
    _db_ok(state)
    if not actor:
        raise CaseError("actor (operator name) is required")
    if dma_id not in state.known:
        raise CaseError(f"unknown DMA {dma_id}")
    with state.lock:
        open_ = state.db.execute("SELECT case_id FROM cases WHERE dma_id=? AND status NOT IN ('resolved','closed')", (dma_id,)).fetchone()
        if open_:
            raise CaseError(f"DMA already has open case {open_[0]}", 409)
        n = state.db.execute("SELECT COUNT(*) FROM cases").fetchone()[0] + 1
        cid = f"CASE-{n:04d}"
        qi = queue_item or {}
        if linked_wo is None:
            wo = state.work_orders
            w = wo[(wo["dma_id"] == dma_id) & (wo["status"] != "closed")]
            linked_wo = w["wo_id"].iloc[0] if len(w) else None
        now = iso(state.as_of)
        state.db.execute("INSERT INTO cases VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (cid, dma_id, title or f"{qi.get('headline', 'Case')} - {state.dma.loc[dma_id, 'name']}", qi.get("rank"),
                          "new", actor, None, qi.get("next_step"), linked_wo, now, now, qi.get("confidence"),
                          int(bool(qi.get("review_required", True)))))
        state.db.commit()
    state.audit("case", cid, "create", actor, None, "new",
                f"opened from queue rank {qi.get('rank')} (confidence {qi.get('confidence')}, review_required={qi.get('review_required')})")
    METRICS.inc("nrw_case_transitions_total", {"action": "create"})
    state.version += 1
    return get_case(state, cid)


def transition(state, case_id, action, actor, note="", assignee=None, owner=None, review_ack=False, reviewer=None):
    _db_ok(state)
    if not actor:
        raise CaseError("actor (operator name) is required")
    c = get_case(state, case_id)
    if action not in TRANSITIONS.get(c["status"], set()):
        raise CaseError(f"'{action}' not allowed from status '{c['status']}' (allowed: {sorted(TRANSITIONS.get(c['status'], []))})", 409)
    new_owner, new_assignee = c["owner"], c["assigned_to"]
    if action in ("assign", "reassign", "reopen"):
        if not assignee and action != "reopen":
            raise CaseError("assignee (crew or role) is required to assign")
        is_field = assignee and assignee.upper().startswith("CREW-")
        if is_field and c["review_required"] and not (review_ack and reviewer):
            raise CaseError("This case is flagged review_required (low confidence / unverified). A named reviewer must confirm "
                            "human review (review_ack=true, reviewer=...) before a field crew is assigned. No auto-dispatch.", 409)
        new_assignee = assignee or new_assignee
        new_owner = owner or new_owner
        if is_field and review_ack:
            note = (note + f" | human review confirmed by {reviewer}").strip(" |")
    if action == "resolve" and not note:
        raise CaseError("resolution note is required")
    if action == "escalate" and not note:
        raise CaseError("escalation reason is required")
    to = TARGET[action]
    with state.lock:
        state.db.execute("UPDATE cases SET status=?, owner=?, assigned_to=?, updated_at=? WHERE case_id=?",
                         (to, new_owner, new_assignee, iso(state.as_of), case_id))
        state.db.commit()
    state.audit("case", case_id, action, actor, c["status"], to, note + (f" | assignee={new_assignee}" if action in ("assign", "reassign") else ""))
    METRICS.inc("nrw_case_transitions_total", {"action": action})
    state.version += 1
    return get_case(state, case_id)


def sync_work_order(state, update, actor="system:wo-sync"):
    """Scenario E: merge a work-order update by wo_id (status/closed_at/resolution/notes), preserve
    the original owner/assignee role, audit the change and resolve the linked case."""
    _db_ok(state)
    wid = update["wo_id"]
    wo = state.work_orders
    if wid not in set(wo["wo_id"]):
        raise CaseError(f"unknown work order {wid}", 404)
    i = wo.index[wo["wo_id"] == wid][0]
    before = wo.loc[i].to_dict()
    for k in ("status", "closed_at", "resolution_code", "notes"):
        if update.get(k) is not None:
            wo.at[i, k] = update[k]
    if update.get("status") == "closed":
        wo.at[i, "sla_hours_remaining"] = None
    state.work_orders = wo
    state.audit("work_order", wid, "merge_update", actor, before["status"], update.get("status"),
                f"resolution={update.get('resolution_code')}; owner role preserved={before.get('assignee_role')}; note: {update.get('notes')}")
    out = {"work_order": wid, "from": before["status"], "to": update.get("status"), "owner_preserved": before.get("assignee_role")}
    linked = state.db.execute("SELECT case_id, status FROM cases WHERE linked_wo=? AND status NOT IN ('resolved','closed')", (wid,)).fetchall()
    for cid, st in linked:
        if update.get("status") == "closed":
            with state.lock:
                state.db.execute("UPDATE cases SET status='resolved', updated_at=? WHERE case_id=?", (iso(state.as_of), cid))
                state.db.commit()
            state.audit("case", cid, "resolve", actor, st, "resolved",
                        f"linked {wid} closed at {update.get('closed_at')} ({update.get('resolution_code')}): {update.get('notes')}; owner unchanged")
            out.setdefault("cases_resolved", []).append(cid)
    state.version += 1
    return out
