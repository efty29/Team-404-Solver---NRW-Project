"""Operator console + citizen portal (Streamlit). Talks only to the API (API_URL).
Login routes admins to the control-room console and citizens to the complaint portal."""
import os, time, html
import pandas as pd
import requests
import streamlit as st
import altair as alt
import pydeck as pdk

API = os.getenv("API_URL", "http://127.0.0.1:8000").strip().rstrip("/")
st.set_page_config(page_title="NRW Command Platform", page_icon="💧", layout="wide")

CAT_COLOR = {"physical_loss_suspected": [229, 57, 53], "multi_cause": [251, 140, 0], "verification_needed": [142, 68, 173],
             "billing_metering_review": [30, 136, 229], "demand_surge": [192, 202, 51], "monitor": [120, 144, 156]}
CAT_LABEL = {"physical_loss_suspected": "Suspected loss", "multi_cause": "Multi-cause", "verification_needed": "Verify first",
             "billing_metering_review": "Billing/meter review", "demand_surge": "Demand surge", "monitor": "Monitor"}
CAT_ICON = {"physical_loss_suspected": "🚨", "multi_cause": "🔀", "verification_needed": "🔍",
            "billing_metering_review": "🧾", "demand_surge": "🌡️", "monitor": "✅"}
ROLE_COLOR = {"temporal": "#1e88e5", "hydraulic": "#00897b", "reports": "#8e44ad", "impact": "#f4511e"}


def hexc(rgb):
    return "#%02x%02x%02x" % tuple(rgb[:3])


# ------------------------------------------------------------------ styling & motion
st.markdown("""<style>
@keyframes fadeUp{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@keyframes shine{0%{background-position:0% 50%}50%{background-position:100% 50%}100%{background-position:0% 50%}}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(229,57,53,.55)}70%{box-shadow:0 0 0 10px rgba(229,57,53,0)}100%{box-shadow:0 0 0 0 rgba(229,57,53,0)}}
@keyframes flash{0%,100%{background:transparent}50%{background:rgba(255,213,79,.55)}}
@keyframes drop{0%{transform:translateY(-6px) scale(.9);opacity:.6}50%{transform:translateY(2px) scale(1.05);opacity:1}100%{transform:translateY(-6px) scale(.9);opacity:.6}}
@keyframes grow{from{width:0}}
.block-container{padding-top:1rem;max-width:1500px}
.hero{border-radius:18px;padding:18px 24px;color:white;margin-bottom:14px;animation:fadeUp .6s ease both;
 background:linear-gradient(120deg,#0d47a1,#1565c0,#00838f,#2e7d32,#0d47a1);background-size:300% 300%;animation:shine 14s ease infinite, fadeUp .6s ease both}
.hero h1{font-size:1.75rem;margin:0;color:white}.hero p{margin:.2rem 0 0 0;opacity:.9}
.drop{display:inline-block;animation:drop 2.4s ease-in-out infinite}
.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin:6px 0 12px 0}
.kpi{background:var(--secondary-background-color);border-radius:14px;padding:12px 14px;border-left:5px solid #1e88e5;animation:fadeUp .5s ease both}
.kpi:nth-child(2){animation-delay:.08s;border-color:#f4511e}.kpi:nth-child(3){animation-delay:.16s;border-color:#8e44ad}
.kpi:nth-child(4){animation-delay:.24s;border-color:#e53935}.kpi:nth-child(5){animation-delay:.32s;border-color:#43a047}
.kpi .l{font-size:.78rem;opacity:.75;text-transform:uppercase;letter-spacing:.04em}.kpi .v{font-size:1.45rem;font-weight:700}
.banner{padding:.6rem 1rem;border-radius:12px;background:#fff4e5;border-left:6px solid #f0a020;margin:.2rem 0 .8rem 0;color:#4a3000;animation:fadeUp .5s both}
.banner.red{background:#fdecea;border-left-color:#d93025;color:#5f1410}
.pill{display:inline-block;padding:3px 10px;border-radius:14px;font-size:.76rem;font-weight:700;color:white;margin:2px 4px 2px 0;white-space:nowrap}
.live{display:inline-block;width:10px;height:10px;border-radius:50%;background:#e53935;animation:pulse 1.6s infinite;margin-right:6px;vertical-align:middle}
table.q{width:100%;border-collapse:separate;border-spacing:0 6px;font-size:.86rem}
table.q th{text-align:left;font-size:.72rem;text-transform:uppercase;opacity:.7;padding:4px 8px}
table.q td{padding:9px 8px;background:var(--secondary-background-color);vertical-align:middle}
table.q tr td:first-child{border-radius:10px 0 0 10px;font-weight:800;font-size:1.05rem;text-align:center}
table.q tr td:last-child{border-radius:0 10px 10px 0}
table.q tr{animation:fadeUp .45s ease both}
table.q tr.flash td{animation:flash 1.1s ease-in-out 4}
table.q tr.dim td{opacity:.35}
.bar{height:8px;border-radius:6px;background:rgba(128,128,128,.25);overflow:hidden;min-width:70px}
.bar>div{height:100%;border-radius:6px;animation:grow 1s ease both}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:10px;margin:6px 0 10px 0}
.card{background:var(--secondary-background-color);border-radius:12px;padding:10px 12px;border-top:4px solid #1e88e5;font-size:.86rem;animation:fadeUp .45s both}
.card .t{font-size:.7rem;font-weight:800;text-transform:uppercase;letter-spacing:.05em;margin-bottom:3px}
.warn{border-top-color:#f0a020}.alt{border-top-color:#43a047}
.sec{font-weight:800;font-size:1.02rem;margin:10px 0 4px 0}
.chipline{display:flex;flex-wrap:wrap;gap:6px;margin:4px 0 8px 0}
.chip{padding:3px 10px;border-radius:12px;background:rgba(30,136,229,.12);font-size:.75rem;font-weight:600}
div.stButton>button, div.stDownloadButton>button, div.stFormSubmitButton>button{
 border-radius:12px;font-weight:700;border:0;color:white;background:linear-gradient(135deg,#1e88e5,#00acc1);
 box-shadow:0 3px 10px rgba(30,136,229,.35);transition:transform .15s, box-shadow .15s}
div.stButton>button:hover, div.stDownloadButton>button:hover, div.stFormSubmitButton>button:hover{transform:translateY(-2px);box-shadow:0 6px 16px rgba(30,136,229,.45);color:white}
.login{max-width:460px;margin:0 auto}
.stTabs [data-baseweb="tab"]{font-weight:700}
</style>""", unsafe_allow_html=True)


def api(method, path, auth=False, **kw):
    headers = kw.pop("headers", {})
    if auth and st.session_state.get("token"):
        headers["authorization"] = "Bearer " + st.session_state["token"]
    try:
        r = requests.request(method, API + path, timeout=20, headers=headers, **kw)
        if r.status_code >= 400:
            try:
                return None, r.json().get("detail", r.text)
            except Exception:
                return None, r.text
        return (r.json() if "json" in r.headers.get("content-type", "") else r.text), None
    except requests.RequestException as e:
        return None, f"API unreachable at {API}: {e}"


def pill(text, rgb):
    return f'<span class="pill" style="background:{hexc(rgb)}">{html.escape(str(text))}</span>'


def conf_pill(c, band):
    col = {"high": [46, 125, 50], "medium": [245, 124, 0], "low": [198, 40, 40]}[band]
    return pill(f"confidence {c:.2f} · {band}", col)


def bar(v, color):
    v = max(0.0, min(1.0, float(v or 0)))
    return f'<div class="bar"><div style="width:{v*100:.0f}%;background:{color}"></div></div>'


def hero(title, sub):
    st.markdown(f'<div class="hero"><h1><span class="drop">💧</span> {title}</h1><p>{sub}</p></div>', unsafe_allow_html=True)


# ------------------------------------------------------------------ login
def login_page():
    hero("NRW Command Platform", "Water Loss & Leak Prioritization · Team 404 Solver · NeuraHack 2026")
    c1, c2, c3 = st.columns([1, 1.3, 1])
    with c2:
        t_admin, t_user = st.tabs(["🛡️ Admin / Control room", "👤 Citizen user"])
        for tab, role in ((t_admin, "admin"), (t_user, "user")):
            with tab:
                with st.form(f"login_{role}"):
                    email = st.text_input("Email", value="user@nrw.demo" if role == "user" else "", key=f"em_{role}")
                    pw = st.text_input("Password", type="password", key=f"pw_{role}")
                    if st.form_submit_button("Log in", use_container_width=True):
                        r, e = api("POST", "/auth/login", json={"email": email, "password": pw})
                        if e:
                            st.error(e)
                        elif r["role"] != role:
                            st.error(f"This account is a '{r['role']}' account - use the other tab.")
                        else:
                            st.session_state.update(token=r["token"], role=r["role"], name=r["name"], email=r["email"])
                            st.rerun()
                if role == "user":
                    st.info("Demo citizen login → **user@nrw.demo** / **User@2026**")
                else:
                    st.caption("Admin credentials are issued to control-room staff (see README / RUN_BN).")
        st.caption("Passwords are stored only as salted PBKDF2 hashes. The citizen portal never asks for names or phone numbers.")


def topbar():
    a, b = st.columns([6, 1])
    a.caption(f"Signed in as **{st.session_state['name']}** ({st.session_state['email']}) · role **{st.session_state['role']}**")
    if b.button("Log out", use_container_width=True):
        api("POST", "/auth/logout", auth=True)
        for k in ("token", "role", "name", "email"):
            st.session_state.pop(k, None)
        st.rerun()


# ------------------------------------------------------------------ citizen portal
def user_portal():
    hero("নাগরিক অভিযোগ পোর্টাল · Citizen Water Portal", "আপনার এলাকার পানির সমস্যা জানান — Report a water problem in your area")
    topbar()
    opts, e = api("GET", "/portal/options")
    if e:
        st.error(e); return
    left, right = st.columns([1.1, 1])
    with left:
        st.markdown('<div class="sec">📝 নতুন অভিযোগ · New report</div>', unsafe_allow_html=True)
        names = {a["dma_id"]: a["name"] for a in opts["areas"]}
        dma = st.selectbox("এলাকা / Area", list(names), format_func=lambda d: f"{names[d]} ({d})")
        lms = ["—"] + [l["landmark"] for l in opts["landmarks"] if l["dma_id"] == dma]
        lm = st.selectbox("কাছের স্থাপনা / Nearby landmark (optional)", lms)
        with st.form("report", clear_on_submit=True):
            issue = st.radio("সমস্যার ধরন / Problem", list(opts["issues"]), format_func=lambda k: opts["issues"][k], horizontal=False)
            text = st.text_area("বিস্তারিত / Details (বাংলা, English বা Banglish)", max_chars=600,
                                placeholder="যেমন: সকাল থেকে পানির চাপ খুব কম…  Do not write phone numbers.")
            loc = st.checkbox("Add map coordinates (optional)")
            lat = st.number_input("Latitude", value=23.75, format="%.5f") if loc else None
            lon = st.number_input("Longitude", value=90.37, format="%.5f") if loc else None
            if st.form_submit_button("📨 Submit report", use_container_width=True):
                body = {"issue": issue, "dma_id": dma, "landmark": None if lm == "—" else lm, "text": text, "lat": lat, "lon": lon}
                r, e2 = api("POST", "/portal/reports", auth=True, json=body)
                if e2:
                    st.error(e2)
                else:
                    st.success(f"✅ ধন্যবাদ! Report **{r['report_id']}** received — the control room will verify it.")
                    st.balloons()
    with right:
        st.markdown('<div class="sec">📋 আমার অভিযোগ · My reports</div>', unsafe_allow_html=True)
        mine, _ = api("GET", "/portal/reports/mine", auth=True)
        rows = (mine or {}).get("reports", [])
        if not rows:
            st.info("No reports yet.")
        for r in rows[:12]:
            col = [67, 160, 71] if r["status"] == "ingested" else [251, 140, 0]
            st.markdown(f'<div class="card" style="border-top-color:{hexc(col)}"><div class="t">{r["report_id"]} · {names.get(r["area"], r["area"])}</div>'
                        f'{html.escape(r["text"])}<br>{pill("received by control room" if r["status"] == "ingested" else "pending review", col)}'
                        f'<span style="opacity:.6;font-size:.75rem">submitted {r["submitted_at"]}</span></div>', unsafe_allow_html=True)
        st.caption("Your report helps the utility find leaks faster. Reports are verified before any crew is sent.")


# ------------------------------------------------------------------ admin console
def queue_table(items, hl):
    rows = []
    for k, i in enumerate(items):
        c = CAT_COLOR[i["category"]]
        cr = i.get("crew_recommendation") or {}
        cls = ("flash" if hl and i["category"] == hl else ("dim" if hl else ""))
        rows.append(
            f'<tr class="{cls}" style="animation-delay:{k*0.05:.2f}s">'
            f'<td style="border-left:6px solid {hexc(c)}">{i["rank"]}</td>'
            f'<td><b>{i["dma_name"]}</b><br><span style="opacity:.65;font-size:.75rem">{i["dma_id"]}</span></td>'
            f'<td>{pill(CAT_ICON[i["category"]] + " " + CAT_LABEL[i["category"]], c)}</td>'
            f'<td><b>{i["priority_score"]:.2f}</b>{bar(i["priority_score"], hexc(c))}</td>'
            f'<td>{i["confidence"]:.2f}{bar(i["confidence"], {"high": "#43a047", "medium": "#fb8c00", "low": "#e53935"}[i["confidence_band"]])}</td>'
            f'<td>{"<span class=live></span><b>review</b>" if i["review_required"] else "—"}</td>'
            f'<td style="font-size:.78rem">{html.escape((cr.get("crew_id") or "") + (" · " if cr.get("crew_id") else "") + cr.get("status", ""))}</td></tr>')
    return ('<table class="q"><tr><th>#</th><th>Area</th><th>Pattern</th><th>Priority</th><th>Confidence</th><th>Human review</th><th>Crew (recommendation)</th></tr>'
            + "".join(rows) + "</table>")


def build_map(q):
    mp, _ = api("GET", "/map")
    det = {}
    items = q["items"]
    pts = pd.DataFrame([{"dma": i["dma_id"], "name": i["dma_name"], "lat": i["lat"], "lon": i["lon"], "score": i["priority_score"],
                         "cat": CAT_LABEL[i["category"]], "conf": i["confidence"], "color": CAT_COLOR[i["category"]] + [215],
                         "halo": CAT_COLOR[i["category"]] + [60], "radius": 260 + 1400 * i["priority_score"],
                         "label": f"#{i['rank']} {i['dma_id'][4:]}"} for i in items])
    layers = []
    if mp and mp["boundaries"].get("features"):
        layers.append(pdk.Layer("GeoJsonLayer", mp["boundaries"], stroked=True, filled=True, get_fill_color=[30, 136, 229, 40],
                                get_line_color=[13, 71, 161], line_width_min_pixels=2))
    layers.append(pdk.Layer("ScatterplotLayer", pts, get_position="[lon, lat]", get_fill_color="halo", get_radius="radius * 1.35", pickable=False))
    layers.append(pdk.Layer("ScatterplotLayer", pts, get_position="[lon, lat]", get_fill_color="color", get_radius="radius",
                            stroked=True, get_line_color=[255, 255, 255], line_width_min_pixels=2, pickable=True))
    # evidence markers: active pressure events and open leak-type work orders (red rings), critical sites
    ev = []
    for i in items:
        hyd = i.get("roles", {}).get("hydraulic", {}).get("signals", {})
        for n, p in enumerate(hyd.get("pressure_events", []) or []):
            ev.append({"lat": i["lat"] + 0.004 * (n + 1), "lon": i["lon"] - 0.005, "what": f"Pressure event {p}", "c": [229, 57, 53, 230]})
        for n, w in enumerate(hyd.get("open_work_orders", []) or []):
            ev.append({"lat": i["lat"] - 0.004 * (n + 1), "lon": i["lon"] + 0.005, "what": f"Open work order {w}", "c": [251, 140, 0, 230]})
    if ev:
        layers.append(pdk.Layer("ScatterplotLayer", pd.DataFrame(ev), get_position="[lon, lat]", get_fill_color=[0, 0, 0, 0],
                                get_line_color="c", stroked=True, filled=False, line_width_min_pixels=3, get_radius=230, pickable=True))
    if mp:
        sites = pd.DataFrame(mp["sites"])
        if len(sites):
            sites["c"] = sites["site_type"].map({"hospital": [216, 27, 96, 240], "clinic": [236, 64, 122, 240], "school": [57, 73, 171, 240]})
            sites["what"] = sites["name"] + " (" + sites["site_type"] + ")"
            layers.append(pdk.Layer("ScatterplotLayer", sites, get_position="[lon, lat]", get_fill_color="c", get_radius=110, pickable=True))
    layers.append(pdk.Layer("TextLayer", pts, get_position="[lon, lat]", get_text="label", get_size=11, get_color=[20, 20, 20, 230],
                            get_pixel_offset=[0, -18], font_weight=700, background=True, get_background_color=[255, 255, 255, 200]))
    return pdk.Deck(layers=layers, initial_view_state=pdk.ViewState(latitude=23.775, longitude=90.39, zoom=11.2, pitch=35),
                    map_style="light", tooltip={"text": "{label}{what}\n{cat}\npriority {score} · conf {conf}"})


def evidence_cards(it):
    cards = []
    for e in it["evidence"]:
        role = e[1:e.index("]")] if e.startswith("[") else "info"
        txt = e[e.index("]") + 2:] if e.startswith("[") else e
        cards.append(f'<div class="card" style="border-top-color:{ROLE_COLOR.get(role, "#607d8b")}"><div class="t" style="color:{ROLE_COLOR.get(role, "#607d8b")}">{role}</div>{html.escape(txt)}</div>')
    return '<div class="cards">' + "".join(cards) + "</div>"


def small_cards(lines, cls, title):
    return '<div class="cards">' + "".join(f'<div class="card {cls}"><div class="t">{title}</div>{html.escape(x)}</div>' for x in lines) + "</div>"


def admin_console():
    q, err = api("GET", "/queue")
    hero("NRW Command Platform — Control Room", "Ranked, explained, confidence-aware leak & loss priorities · decision support only")
    topbar()
    if err:
        st.error(err); return
    n_rev = sum(i["review_required"] for i in q["items"])
    cs, _ = api("GET", "/cases")
    n_open = sum(c["status"] not in ("resolved", "closed") for c in (cs or {}).get("cases", []))
    st.markdown(f'''<div class="kpis">
      <div class="kpi"><div class="l">Ops clock (UTC)</div><div class="v">{q["as_of"][5:16].replace("T", " ")}</div></div>
      <div class="kpi"><div class="l">Ingest status</div><div class="v">{"🟢 OK" if q["global_ingest_status"] == "ok" else "🟠 " + q["global_ingest_status"].upper()}</div></div>
      <div class="kpi"><div class="l">Ranking mode</div><div class="v">{q["mode"]}</div></div>
      <div class="kpi"><div class="l">Needs human review</div><div class="v"><span class="live"></span>{n_rev}</div></div>
      <div class="kpi"><div class="l">Open cases</div><div class="v">{n_open}</div></div></div>''', unsafe_allow_html=True)
    if q.get("banner"):
        red = q["mode"] in ("fallback", "cached_snapshot") or "DATABASE" in q["banner"]
        st.markdown(f'<div class="banner {"red" if red else ""}">⚠️ {html.escape(q["banner"])}</div>', unsafe_allow_html=True)

    tabs = st.tabs(["🚦 Priority queue", "🔎 DMA detail", "🗂️ Cases & audit", "📥 Citizen portal", "🎬 Scenarios & ingest", "🩺 System & resilience"])
    with tabs[0]:
        tab_queue(q)
    with tabs[1]:
        tab_detail(q)
    with tabs[2]:
        tab_cases()
    with tabs[3]:
        tab_portal()
    with tabs[4]:
        tab_scenarios()
    with tabs[5]:
        tab_system()


def tab_queue(q):
    st.markdown('<div class="sec">Filter & highlight by pattern — click a pattern to flash its rows</div>', unsafe_allow_html=True)
    counts = {k: sum(i["category"] == k for i in q["items"]) for k in CAT_LABEL}
    cols = st.columns(len(CAT_LABEL) + 1)
    for c, (k, v) in zip(cols, CAT_LABEL.items()):
        if c.button(f"{CAT_ICON[k]} {v} ({counts[k]})", key=f"hl_{k}", use_container_width=True):
            st.session_state["hl"] = (k, time.time())
    if cols[-1].button("✖ Clear", use_container_width=True):
        st.session_state.pop("hl", None)
    # per-button colours
    css = "".join(f'div[class*="st-key-hl_{k}"] button{{background:linear-gradient(135deg,{hexc(v)},{hexc([min(255, x + 50) for x in v])})!important}}'
                  for k, v in CAT_COLOR.items())
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)
    hl = st.session_state.get("hl")
    hl_cat = hl[0] if hl and time.time() - hl[1] < 8 else None
    left, right = st.columns([1.35, 1])
    with left:
        st.markdown('<div class="sec">Ranked queue</div>', unsafe_allow_html=True)
        st.markdown(queue_table(q["items"], hl_cat), unsafe_allow_html=True)
        if hl_cat and counts[hl_cat] == 0:
            st.info(f"No DMA is currently in '{CAT_LABEL[hl_cat]}'. Replay a scenario (A/B/D) to see one.")
    with right:
        st.markdown('<div class="sec">Live map</div>', unsafe_allow_html=True)
        st.pydeck_chart(build_map(q), height=470)
        st.markdown(" ".join(pill(CAT_ICON[k] + " " + v, CAT_COLOR[k]) for k, v in CAT_LABEL.items())
                    + '<br><span style="font-size:.78rem;opacity:.8">Bubble size = priority · red rings = pressure events · orange rings = open work orders · '
                      'pink/indigo dots = hospital/clinic/school</span>', unsafe_allow_html=True)

    st.divider()
    sel = st.selectbox("🔎 Explain a queue item", [f"#{i['rank']} {i['dma_id']} — {i['dma_name']}" for i in q["items"]], key="sel_q")
    it = q["items"][int(sel.split()[0][1:]) - 1]
    st.markdown(f"### #{it['rank']} {it['dma_name']} ({it['dma_id']})<br>" + pill(CAT_ICON[it["category"]] + " " + CAT_LABEL[it["category"]], CAT_COLOR[it["category"]])
                + conf_pill(it["confidence"], it["confidence_band"]) + (pill("HUMAN REVIEW REQUIRED", [198, 40, 40]) if it["review_required"] else ""),
                unsafe_allow_html=True)
    lk, im = it.get("likelihood") or 0, it.get("impact") or 0
    st.markdown(f'''<div class="cards">
      <div class="card"><div class="t">Headline</div><b>{html.escape(it["headline"])}</b></div>
      <div class="card alt"><div class="t">Next step</div>{html.escape(it["next_step"])}</div>
      <div class="card warn"><div class="t">Priority formula</div><b>{it["priority_score"]:.2f}</b> = likelihood {lk:.2f} × (0.6 + 0.4 × impact {im:.2f})</div></div>''',
                unsafe_allow_html=True)
    a, b = st.columns([1, 1])
    with a:
        fdf = pd.DataFrame([f for f in it.get("factors", []) if f["factor"] != "impact_multiplier"])
        if len(fdf):
            fdf["role"] = fdf["factor"].str.replace("_evidence", "")
            st.markdown('<div class="sec">How each AI role contributed</div>', unsafe_allow_html=True)
            st.altair_chart(alt.Chart(fdf).mark_bar(cornerRadiusEnd=6).encode(
                x=alt.X("contribution:Q", title="contribution to likelihood"), y=alt.Y("role:N", sort="-x", title=None),
                color=alt.Color("role:N", scale=alt.Scale(domain=list(ROLE_COLOR), range=list(ROLE_COLOR.values())), legend=None),
                tooltip=["role", "score", "role_confidence", "weight", "contribution"]).properties(height=150), width="stretch")
    with b:
        st.markdown('<div class="sec">Policies applied</div><div class="chipline">' + "".join(f'<span class="chip">{p}</span>' for p in it["policies_fired"]) + "</div>",
                    unsafe_allow_html=True)
        cr = it.get("crew_recommendation")
        if cr:
            st.markdown(f'<div class="card alt"><div class="t">Crew recommendation (human confirms)</div><b>{cr.get("crew_id") or "—"}</b> · {html.escape(cr["status"])}</div>', unsafe_allow_html=True)
        if it.get("alert_bn"):
            st.markdown(f'<div class="card" style="border-top-color:#8e44ad"><div class="t">বাংলা alert draft (human sends)</div>{html.escape(it["alert_bn"])}</div>', unsafe_allow_html=True)
    st.markdown('<div class="sec">Evidence</div>' + evidence_cards(it), unsafe_allow_html=True)
    if it["caveats"]:
        st.markdown('<div class="sec">⚠️ Caveats & data quality</div>' + small_cards(it["caveats"], "warn", "caveat"), unsafe_allow_html=True)
    if it.get("alternatives"):
        st.markdown('<div class="sec">Alternatives considered</div>' + small_cards(it["alternatives"], "alt", "considered"), unsafe_allow_html=True)
    with st.form(f"open_case_{it['dma_id']}"):
        actor = st.text_input("Your operator name", value=st.session_state.get("actor", st.session_state.get("email", "op.duty").split("@")[0]))
        if st.form_submit_button("📂 Open case for this DMA"):
            st.session_state["actor"] = actor
            res, e = api("POST", "/cases", json={"dma_id": it["dma_id"], "actor": actor})
            if e:
                st.error(e)
            else:
                st.success(f"Opened {res['case_id']} (owner {res['owner']}) — see the Cases tab")


def tab_detail(q):
    dsel = st.selectbox("DMA", [i["dma_id"] for i in q["items"]], format_func=lambda d: f"{d} — {next(i['dma_name'] for i in q['items'] if i['dma_id'] == d)}")
    det, e = api("GET", f"/dma/{dsel}")
    if e:
        st.error(e); return
    it = det["item"]
    m = det["master"]
    sen = det.get("sensor") or {}
    st.markdown(f'''<div class="kpis">
      <div class="kpi"><div class="l">Pattern</div><div class="v" style="font-size:1.05rem">{CAT_ICON[it["category"]]} {CAT_LABEL[it["category"]]}</div></div>
      <div class="kpi"><div class="l">Priority</div><div class="v">{it["priority_score"]:.2f}</div></div>
      <div class="kpi"><div class="l">Confidence</div><div class="v">{it["confidence"]:.2f} <span style="font-size:.8rem">{it["confidence_band"]}</span></div></div>
      <div class="kpi"><div class="l">Population</div><div class="v">{m["population_est"]:,}</div></div>
      <div class="kpi"><div class="l">Pressure feed</div><div class="v" style="font-size:1.05rem">{str(sen.get("feed_status", "-")).upper()}</div></div></div>''', unsafe_allow_html=True)
    # --- donut + impact bars
    c1, c2 = st.columns(2)
    with c1:
        st.markdown('<div class="sec">Role score breakdown (donut)</div>', unsafe_allow_html=True)
        rd = pd.DataFrame([{"role": k, "score": max(v["score"], 0.001), "confidence": v["confidence"]} for k, v in it["roles"].items()])
        if len(rd):
            st.altair_chart(alt.Chart(rd).mark_arc(innerRadius=55, cornerRadius=4).encode(
                theta="score:Q", color=alt.Color("role:N", scale=alt.Scale(domain=list(ROLE_COLOR), range=list(ROLE_COLOR.values()))),
                tooltip=["role", "score", "confidence"]).properties(height=250), width="stretch")
    with c2:
        st.markdown('<div class="sec">Impact components (bar)</div>', unsafe_allow_html=True)
        comp = it["roles"].get("impact", {}).get("signals", {}).get("components", {})
        if comp:
            cd = pd.DataFrame([{"component": k.replace("_", " "), "score": v} for k, v in comp.items()])
            st.altair_chart(alt.Chart(cd).mark_bar(cornerRadiusEnd=6).encode(
                x=alt.X("score:Q", scale=alt.Scale(domain=[0, 1])), y=alt.Y("component:N", sort="-x", title=None),
                color=alt.Color("component:N", legend=None, scale=alt.Scale(scheme="tableau10")), tooltip=["component", "score"]).properties(height=250), width="stretch")
    # --- time series
    s = pd.DataFrame(det["series"]); s["date"] = pd.to_datetime(s["ts"])
    s["kind"] = s["source"].map(lambda x: "generated history" if x == "generated" else "observed")
    long = s.melt(id_vars=["date", "kind", "flags"], value_vars=["consumption", "inflow", "apparent_loss"], var_name="series", value_name="kL/day")
    c3, c4 = st.columns(2)
    with c3:
        st.markdown('<div class="sec">Daily volumes (kL/day)</div>', unsafe_allow_html=True)
        st.altair_chart(alt.Chart(long).mark_line(point=True, interpolate="monotone").encode(
            x="date:T", y="kL/day:Q", color="series:N", tooltip=["date:T", "series", "kL/day", "flags", "kind"]).properties(height=260), width="stretch")
    with c4:
        st.markdown('<div class="sec">Night flow (kL/h) · red = flagged · shaded = generated history</div>', unsafe_allow_html=True)
        gen = s[s["kind"] == "generated history"]
        band = alt.Chart(pd.DataFrame([{"a": gen["date"].min(), "b": gen["date"].max()}])).mark_rect(opacity=.08, color="#1e88e5").encode(x=alt.X("a:T", title="date"), x2="b:T") if len(gen) else None
        line = alt.Chart(s).mark_area(line={"color": "#1e88e5"}, opacity=.25, interpolate="monotone", color="#1e88e5").encode(
            x="date:T", y=alt.Y("night_flow:Q", scale=alt.Scale(zero=False)))
        dots = alt.Chart(s).mark_circle(size=60).encode(x="date:T", y="night_flow:Q",
                                                         color=alt.condition(alt.datum.flags == "ok", alt.value("#1e88e5"), alt.value("#e53935")),
                                                         tooltip=["date:T", "night_flow", "flags", "kind"])
        st.altair_chart(((band + line + dots) if band is not None else (line + dots)).properties(height=260), width="stretch")
    c5, c6 = st.columns(2)
    with c5:
        st.markdown('<div class="sec">Work orders</div>', unsafe_allow_html=True)
        st.dataframe(pd.DataFrame(det["work_orders"]), hide_index=True, width="stretch")
        st.markdown('<div class="sec">Critical sites</div>', unsafe_allow_html=True)
        st.dataframe(pd.DataFrame(det["critical_sites"]), hide_index=True, width="stretch")
    with c6:
        st.markdown('<div class="sec">Citizen reports (resolved & de-duplicated)</div>', unsafe_allow_html=True)
        if det["reports"]:
            for r in det["reports"]:
                col = [120, 144, 156] if r["is_duplicate"] else [142, 68, 173]
                st.markdown(f'<div class="card" style="border-top-color:{hexc(col)}"><div class="t">{r["report_id"]} · {r["channel"]} · {r["ts"][11:16]} UTC</div>'
                            f'{html.escape(r["text"])}<br>{pill(r["concept"].replace("_", " "), [30, 136, 229])}{pill("lang: " + str(r["language_detected"]), [0, 137, 123])}'
                            f'{pill("duplicate of " + r["duplicate_group"], col) if r["is_duplicate"] else pill("unique", col)}'
                            f'<span style="font-size:.72rem;opacity:.7">located by {html.escape(str(r["resolved_by"]))}</span></div>', unsafe_allow_html=True)
        else:
            st.caption("No reports for this DMA.")


def tab_cases():
    cs, e = api("GET", "/cases")
    if e:
        st.error(e); return
    if cs["read_only"]:
        st.error("Database down — READ-ONLY mode. Case actions are blocked until recovery.")
    cdf = pd.DataFrame(cs["cases"])
    if len(cdf):
        stc = {"new": "#607d8b", "assigned": "#1e88e5", "acknowledged": "#00897b", "in_progress": "#fb8c00", "escalated": "#e53935", "resolved": "#43a047", "closed": "#2e7d32"}
        st.markdown('<div class="cards">' + "".join(
            f'<div class="card" style="border-top-color:{stc.get(r.status, "#999")}"><div class="t">{r.case_id} · {r.dma_id}</div><b>{html.escape(str(r.title))}</b><br>'
            f'{pill(r.status, [int(stc.get(r.status, "#999999")[i:i + 2], 16) for i in (1, 3, 5)])}<span style="font-size:.78rem">owner {r.owner} · assigned {r.assigned_to or "—"}</span></div>'
            for r in cdf.itertuples()) + "</div>", unsafe_allow_html=True)
        cid = st.selectbox("Work on case", cdf["case_id"].tolist(), index=len(cdf) - 1)
        c, _ = api("GET", f"/cases/{cid}")
        l, r = st.columns([1, 1])
        with l:
            st.markdown(f'<div class="card"><div class="t">{cid}</div><b>{html.escape(c["title"])}</b><br>status <b>{c["status"]}</b> · owner <b>{c["owner"]}</b> · '
                        f'assigned <b>{c["assigned_to"] or "—"}</b> · linked WO <b>{c["linked_wo"] or "—"}</b></div>', unsafe_allow_html=True)
            if c["review_required"]:
                st.warning("Review-required case: a named reviewer must confirm before a field crew is assigned.")
            with st.form("tr"):
                action = st.selectbox("Action", ["assign", "acknowledge", "start", "resolve", "escalate", "close", "reassign", "reopen"])
                actor = st.text_input("Actor (you)", value=st.session_state.get("actor", "op.duty"))
                assignee = st.text_input("Assignee (e.g. CREW-N1 or meter_audit_team)", value="")
                owner = st.text_input("Owner (optional)", value="")
                note = st.text_area("Note / resolution / escalation reason (tip: 'False positive: …' to document one)", value="")
                ack = st.checkbox("I confirm human review of the evidence")
                reviewer = st.text_input("Reviewer name", value="")
                if st.form_submit_button("Apply action"):
                    body = {"action": action, "actor": actor, "note": note, "assignee": assignee or None, "owner": owner or None,
                            "review_ack": ack, "reviewer": reviewer or None}
                    res, e2 = api("POST", f"/cases/{cid}/transition", json=body)
                    if e2:
                        st.error(e2)
                    else:
                        st.success(f"{cid} → {res['status']}")
        with r:
            st.markdown('<div class="sec">Audit trail</div>', unsafe_allow_html=True)
            for a in c["audit"]:
                st.markdown(f'<div class="card alt"><div class="t">{a["ts"]} · {a["action"]} · {a["actor"]}</div>{a["from_status"]} → <b>{a["to_status"]}</b><br>'
                            f'<span style="font-size:.8rem">{html.escape(str(a["note"] or ""))}</span></div>', unsafe_allow_html=True)
    au, _ = api("GET", "/audit", params={"fmt": "csv", "limit": 5000})
    if au:
        st.download_button("⬇️ Export full audit log (CSV)", au, file_name="audit.csv", mime="text/csv")


def tab_portal():
    st.markdown('<div class="sec">📥 Citizen portal inbox — reports submitted by users through the portal</div>', unsafe_allow_html=True)
    pr, e = api("GET", "/admin/portal/reports", auth=True)
    if e:
        st.error(e); return
    rows = pr["reports"]
    pend = sum(r["status"] == "pending" for r in rows)
    st.markdown(f'''<div class="kpis" style="grid-template-columns:repeat(3,1fr)">
      <div class="kpi"><div class="l">Total submissions</div><div class="v">{len(rows)}</div></div>
      <div class="kpi"><div class="l">Pending</div><div class="v"><span class="live"></span>{pend}</div></div>
      <div class="kpi"><div class="l">Ingested into ranking</div><div class="v">{len(rows) - pend}</div></div></div>''', unsafe_allow_html=True)
    a, b = st.columns(2)
    csv_text, _ = api("GET", "/admin/portal/reports.csv", auth=True)
    if csv_text:
        a.download_button("⬇️ Download as citizen_reports CSV", csv_text, file_name="portal_citizen_reports.csv", mime="text/csv", use_container_width=True)
    if b.button("⚡ Ingest pending reports into the platform", use_container_width=True, disabled=pend == 0):
        r, e2 = api("POST", "/admin/portal/ingest", auth=True)
        if e2:
            st.error(e2)
        else:
            st.success(f"Ingested {r['accepted']} report(s), rejected {r['rejected']} — the ranking has been refreshed.")
            st.rerun()
    st.caption("The CSV uses the exact citizen_reports schema, so it can also be uploaded on the Scenarios & ingest tab. "
               "Both paths go through the same validation, NLP de-duplication and fusion.")
    if rows:
        st.dataframe(pd.DataFrame(rows)[["report_id", "status", "area", "issue", "landmark", "text", "language", "ts", "submitted_at", "submitted_by"]],
                     hide_index=True, width="stretch")
    else:
        st.info("No submissions yet — log in as the demo citizen (user@nrw.demo) to file one.")


def tab_scenarios():
    sc, _ = api("GET", "/scenarios")
    st.markdown('<div class="sec">Applied so far: ' + (", ".join(sc["applied"]) or "none (baseline)") + "</div>", unsafe_allow_html=True)
    colors = {"A": "#1e88e5", "B": "#8e44ad", "C": "#fb8c00", "D": "#e53935", "E": "#43a047", "H": "#546e7a"}
    css = "".join(f'div[class*="st-key-rp{k}"] button{{background:linear-gradient(135deg,{v},#263238)!important}}' for k, v in colors.items())
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)
    for sid, desc in sc["scenarios"].items():
        c1, c2 = st.columns([1, 6])
        if c1.button(f"▶ Replay {sid}", key=f"rp{sid}", use_container_width=True):
            res, e = api("POST", f"/scenarios/{sid}/replay")
            if e:
                st.error(e)
            else:
                st.session_state["last_replay"] = res
                st.rerun()
        c2.markdown(f'<div class="card" style="border-top-color:{colors[sid]};margin:0"><b>Scenario {sid}</b> — {html.escape(desc)}</div>', unsafe_allow_html=True)
    if st.button("↺ Reset to baseline (clears cases/audit)", key="reset"):
        api("POST", "/reset"); st.session_state.pop("last_replay", None); st.rerun()
    lr = st.session_state.get("last_replay")
    if lr:
        st.success(f"Scenario {lr['scenario']} replayed — ops clock now {lr['as_of']}")
        st.markdown(small_cards(lr["log"], "alt", "replay log"), unsafe_allow_html=True)
        if lr["changes"]:
            st.markdown('<div class="sec">What changed in the queue</div>', unsafe_allow_html=True)
            st.dataframe(pd.DataFrame([{"DMA": c["dma_id"], "rank": f"{c['before'].get('rank')} → {c['after']['rank']}",
                                        "priority": f"{c['before'].get('priority_score')} → {c['after']['priority_score']}",
                                        "confidence": f"{c['before'].get('confidence')} → {c['after']['confidence']}",
                                        "pattern": f"{CAT_LABEL.get(c['before'].get('category'), '-')} → {CAT_LABEL[c['after']['category']]}",
                                        "review": f"{c['before'].get('review_required')} → {c['after']['review_required']}"} for c in lr["changes"]]),
                         hide_index=True, width="stretch")
    st.divider()
    st.markdown('<div class="sec">Ingest a file (schema-validated)</div>', unsafe_allow_html=True)
    ent = st.selectbox("Entity", ["dma_metrics", "citizen_reports", "work_orders", "pressure_events"])
    up = st.file_uploader("CSV or JSON", type=["csv", "json"])
    if up and st.button("Upload & validate"):
        res, e = api("POST", f"/ingest/{ent}", files={"file": (up.name, up.getvalue())})
        if e:
            st.error(e)
        else:
            st.info(f"Accepted {res['accepted']}, rejected {res['rejected']}")
            if res["rejections"]:
                st.dataframe(pd.DataFrame(res["rejections"]), hide_index=True)
    rj, _ = api("GET", "/ingest/rejections")
    st.markdown('<div class="sec">Rejected rows log</div>', unsafe_allow_html=True)
    st.dataframe(pd.DataFrame(rj["rejections"]) if rj and rj["rejections"] else pd.DataFrame(columns=["none yet"]), hide_index=True, width="stretch")
    rv, _ = api("GET", "/reports/review")
    st.markdown('<div class="sec">Citizen reports needing human review (ambiguous / unresolved location)</div>', unsafe_allow_html=True)
    st.dataframe(pd.DataFrame(rv["needs_review"]) if rv and rv["needs_review"] else pd.DataFrame(columns=["none"]), hide_index=True, width="stretch")


def tab_system():
    ready, _ = api("GET", "/ready")
    l, r = st.columns([1, 1])
    with l:
        st.markdown('<div class="sec">Health</div>', unsafe_allow_html=True)
        h, _ = api("GET", "/health")
        if h and ready:
            st.markdown(f'''<div class="kpis" style="grid-template-columns:repeat(3,1fr)">
              <div class="kpi"><div class="l">API</div><div class="v">🟢 {h["status"].upper()}</div></div>
              <div class="kpi"><div class="l">Database</div><div class="v">{"🟢" if ready["db"] == "ok" else "🔴"} {ready["db"].split()[0].upper()}</div></div>
              <div class="kpi"><div class="l">Uptime (s)</div><div class="v">{h["uptime_s"]:.0f}</div></div></div>''', unsafe_allow_html=True)
            st.markdown('<div class="sec">Sensor feeds</div>', unsafe_allow_html=True)
            st.dataframe(pd.DataFrame([x for x in ready["sensors"] if x.get("sensor_id")]), hide_index=True, width="stretch")
            with st.expander("Raw /ready"):
                st.json(ready)
        else:
            st.error("API not healthy")
    with r:
        st.markdown('<div class="sec">Fault injection (resilience demo)</div>', unsafe_allow_html=True)
        f, _ = api("GET", "/admin/faults")
        md = st.toggle("Model layer down → fallback ranker", value=f["model_down"])
        dbd = st.toggle("Database down → cached snapshot, read-only", value=f["db_down"])
        rd = st.selectbox("One role down → fuse the rest", ["none", "temporal", "hydraulic", "reports", "impact"],
                          index=["none", "temporal", "hydraulic", "reports", "impact"].index(f["role_down"] or "none"))
        if st.button("Apply faults"):
            api("POST", "/admin/faults", json={"model_down": md, "db_down": dbd, "role_down": rd}); st.rerun()
        pol, _ = api("GET", "/policy")
        with st.expander("Fusion policy & weights"):
            st.json(pol)
    st.markdown('<div class="sec">Metrics (Prometheus format)</div>', unsafe_allow_html=True)
    m, _ = api("GET", "/metrics")
    st.code("\n".join(x for x in (m or "").splitlines() if not x.startswith("nrw_http_request_seconds_bucket"))[:6000], language=None)
    st.markdown('<div class="sec">Recent events</div>', unsafe_allow_html=True)
    ev, _ = api("GET", "/events")
    st.dataframe(pd.DataFrame(ev["events"]) if ev else pd.DataFrame(), hide_index=True, width="stretch")
    st.markdown('<div class="sec">Structured logs (PII redacted)</div>', unsafe_allow_html=True)
    lg, _ = api("GET", "/logs", params={"n": 60})
    st.code("\n".join(lg["lines"]) if lg else "", language="json")


# ------------------------------------------------------------------ router
if not st.session_state.get("token"):
    login_page()
else:
    me, e = api("GET", "/auth/me", auth=True)
    if e:  # expired session or API restarted
        for k in ("token", "role", "name", "email"):
            st.session_state.pop(k, None)
        st.warning("Session expired — please log in again.")
        login_page()
    elif me["role"] == "admin":
        admin_console()
    else:
        user_portal()
st.markdown('<div style="text-align:center;opacity:.55;font-size:.75rem;margin-top:24px">Decision support only · suspected patterns need verification · '
            'never changes billing, service or valves · never auto-dispatches crews · Team 404 Solver</div>', unsafe_allow_html=True)
