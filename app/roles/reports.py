"""ROLE 3 - Citizen reports (Bangla / English / Banglish NLP).

Pipeline per report:
 1. normalise: Unicode NFKC, lower-case, Bangla digits -> ASCII, strip punctuation
 2. language check: Bengali script -> bn; Latin text with Banglish lexicon -> banglish
    (the source label is often wrong, e.g. Banglish labelled `en`); corrections are surfaced
 3. complaint concept: no_water / low_pressure / leak_burst / dirty_water / other (BN+EN+Banglish lexicon)
 4. DMA resolution, in order: valid dma_id_hint -> landmark field -> gazetteer alias found in text
    -> lat/lon inside a DMA polygon or within 1.2 km of a centroid -> otherwise review.
    Ambiguous text (e.g. "Mirpur" alone matches two DMAs) is flagged for review, never guessed.
 5. de-duplication: explicit duplicate_of links + near-duplicate text
    (TF-IDF char 2-4-gram cosine >= 0.6 within 3 h, same DMA) -> "unique posts";
    then incident clusters = same DMA + same concept + 3 h window.
Per-DMA output: raw vs unique counts, clusters, 6 h window, channel diversity and a credibility
score that discounts single-channel viral repetition (a viral post is not the truth).
"""
import re, unicodedata
import numpy as np, pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
BANGLISH = {"pani", "kom", "nei", "ase", "ashe", "matro", "khub", "pura", "raat", "rat", "jol", "chap",
            "fete", "geche", "gese", "bhai", "amader", "ekhane", "kono", "kichu", "nai", "korse", "hoy", "hocche"}
CONCEPTS = {
    "no_water": ["পানি নেই", "পানি আসে না", "পানি আসছে না", "পানি নাই", "no water", "water not coming", "dry", "pani nai",
                 "pani nei", "pani ase na", "pani ashe na", "line dry"],
    "low_pressure": ["চাপ কম", "চাপ খুব কম", "চাপ একদম কম", "low pressure", "pressure low", "trickle", "pani kom",
                     "chap kom", "weak flow", "kom pani"],
    "leak_burst": ["লিক", "পাইপ ফেটে", "পানি পড়ছে", "leak", "burst", "pipe fete", "pipe broken", "water gushing", "flooding road"],
    "dirty_water": ["ময়লা পানি", "দুর্গন্ধ", "dirty", "smell", "muddy", "ghola pani"],
}


def normalise(t):
    t = unicodedata.normalize("NFKC", str(t or "")).translate(BN_DIGITS).lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\sঀ-৿-]", " ", t)).strip()


def detect_language(text):
    bn = len(re.findall(r"[ঀ-৿]", text)); lat = len(re.findall(r"[a-zA-Z]", text))
    if bn and lat:
        return "mixed"
    if bn:
        return "bn"
    toks = set(normalise(text).split())
    return "banglish" if len(toks & BANGLISH) >= 1 else "en"


def concept(norm):
    hits = [c for c, kws in CONCEPTS.items() if any(k in norm for k in kws)]
    if "জলাবদ্ধতা না" in norm or "jolabaddhota na" in norm:  # "not waterlogging, no water"
        hits = [h for h in hits if h != "leak_burst"]
    for pref in ("leak_burst", "no_water", "low_pressure", "dirty_water"):
        if pref in hits:
            return pref
    return "other" if not any(w in norm for w in ("water", "pani", "পানি", "wasa")) else "water_service_other"


def _point_in_poly(lon, lat, ring):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]; xj, yj = ring[j]
        if ((yi > lat) != (yj > lat)) and (lon < (xj - xi) * (lat - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def haversine_m(lat1, lon1, lat2, lon2):
    R = 6371000.0
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dp, dl = p2 - p1, np.radians(lon2 - lon1)
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * R * np.arcsin(np.sqrt(a))


def build_alias_index(gaz):
    idx = []
    for _, g in gaz.iterrows():
        for a in [g["landmark"]] + str(g["aliases"]).split("|"):
            a_n = normalise(a)
            if a_n:
                idx.append((a_n, g["dma_id"], g["landmark"]))
    return sorted(idx, key=lambda x: -len(x[0]))


AMBIGUOUS_TOKENS = {"mirpur": ["DMA-MDP-007", "DMA-MDP-019"], "মিরপুর": ["DMA-MDP-007", "DMA-MDP-019"]}


def resolve_dma(r, state, alias_idx):
    if r.get("dma_id_hint") in state.known:
        return r["dma_id_hint"], "dma_id_hint", None
    if r.get("landmark"):
        ln = normalise(r["landmark"])
        for a, d, lm in alias_idx:
            if a == ln:
                return d, f"landmark field '{r['landmark']}' -> {lm}", None
    norm = normalise(r.get("text"))
    found = {}
    for a, d, lm in alias_idx:
        if re.search(r"(^|\s)" + re.escape(a) + r"($|\s)", norm) or (len(a) > 6 and a in norm):
            found.setdefault(d, lm)
    if len(found) == 1:
        d, lm = next(iter(found.items()))
        return d, f"text alias -> {lm}", None
    if len(found) > 1:
        return None, "ambiguous", f"text matches several DMAs {sorted(found)}"
    for tok, cands in AMBIGUOUS_TOKENS.items():
        if tok in norm:
            return None, "ambiguous", f"'{tok}' alone could be {cands}; needs review"
    lat, lon = r.get("lat"), r.get("lon")
    if lat == lat and lon == lon and lat is not None and lon is not None:
        for f in state.geojson.get("features", []):
            if _point_in_poly(lon, lat, f["geometry"]["coordinates"][0]):
                return f["properties"]["dma_id"], "lat/lon inside DMA polygon", None
        d = haversine_m(lat, lon, state.dma["centroid_lat"].values, state.dma["centroid_lon"].values)
        if d.min() < 1200:
            return state.dma.index[int(d.argmin())], f"lat/lon nearest centroid ({d.min():.0f} m)", None
    return None, "unresolved", "no hint, landmark, alias or location"


def run(state, as_of, window_h=6):
    now = pd.Timestamp(as_of)
    rep = state.reports.copy()
    out = {d: {"role": "reports", "dma_id": d, "score": 0.0, "confidence": 0.7, "patterns": [], "evidence": [],
               "caveats": [], "signals": {"raw": 0, "unique_posts": 0, "clusters": 0, "in_window": 0}} for d in state.dma.index}
    review, details = [], []
    if rep.empty:
        return out, review, details
    rep = rep[rep["t"] <= now].reset_index(drop=True)
    alias_idx = build_alias_index(state.gazetteer)
    rep["norm"] = rep["text"].map(normalise)
    rep["lang_detected"] = rep["text"].map(detect_language)
    rep["concept"] = rep["norm"].map(concept)
    res = [resolve_dma(r, state, alias_idx) for r in rep.to_dict("records")]
    rep["dma"] = [x[0] for x in res]; rep["resolved_by"] = [x[1] for x in res]; rep["review_reason"] = [x[2] for x in res]

    # near-duplicate detection (union-find)
    parent = list(range(len(rep)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]; i = parent[i]
        return i
    id_pos = {rid: i for i, rid in enumerate(rep["report_id"])}
    for i, d in enumerate(rep["duplicate_of"]):
        if d in id_pos:
            parent[find(i)] = find(id_pos[d])
    if len(rep) > 1:
        X = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4)).fit_transform(rep["norm"])
        S = cosine_similarity(X)
        tt = rep["t"].values.astype("datetime64[s]").astype(np.int64)
        for i in range(len(rep)):
            for j in range(i + 1, len(rep)):
                if S[i, j] >= 0.6 and abs(tt[i] - tt[j]) <= 3 * 3600 and rep["dma"][i] == rep["dma"][j]:
                    parent[find(j)] = find(i)
    rep["post_group"] = [rep["report_id"][find(i)] for i in range(len(rep))]
    rep["is_duplicate"] = rep["report_id"] != rep["post_group"]

    for _, r in rep.iterrows():
        details.append({k: (None if (isinstance(v, float) and v != v) else v) for k, v in dict(
            report_id=r["report_id"], ts=r["ts"], channel=r["channel"], text=r["text"], language_label=r["language"],
            language_detected=r["lang_detected"], concept=r["concept"], dma=r["dma"], resolved_by=r["resolved_by"],
            duplicate_group=r["post_group"], is_duplicate=bool(r["is_duplicate"]), review=r["review_reason"]).items()})
        if isinstance(r["review_reason"], str):
            review.append({"report_id": r["report_id"], "text": r["text"], "reason": r["review_reason"]})

    for dma, g in rep[rep["dma"].notna()].groupby("dma"):
        win = g[g["t"] > now - pd.Timedelta(hours=window_h)]
        uniq = win.drop_duplicates("post_group")
        # incident clusters: same concept within 3h windows
        clusters = 0
        for c, gc in uniq.groupby("concept"):
            ts = gc["t"].sort_values().tolist(); start = None
            for t in ts:
                if start is None or (t - start) > pd.Timedelta(hours=3):
                    clusters += 1; start = t
        chans = sorted(win["channel"].unique().tolist())
        dup_ratio = 1 - len(uniq) / len(win) if len(win) else 0.0
        social_only = len(chans) == 1 and chans[0] == "social"
        cred = 0.55 + 0.15 * min(len(chans) - 1, 2) - 0.25 * dup_ratio - (0.15 if social_only else 0)
        cred = float(np.clip(cred, 0.2, 0.9))
        volume = float(np.clip(np.log1p(len(uniq)) / np.log1p(8), 0, 1))
        score = volume * (0.5 + 0.5 * cred) if len(win) else 0.0
        sig = {"raw": int(len(g)), "in_window": int(len(win)), "unique_posts": int(len(uniq)), "clusters": int(clusters),
               "duplicates_removed": int(len(win) - len(uniq)), "channels": chans, "duplicate_ratio": round(dup_ratio, 2),
               "concepts": win["concept"].value_counts().to_dict(),
               "language_relabelled": int((win["lang_detected"] != win["language"]).sum()), "window_hours": window_h,
               "first": win["ts"].min() if len(win) else None, "last": win["ts"].max() if len(win) else None}
        ev = []
        if len(win):
            ev.append(f"{len(win)} reports in last {window_h} h -> {len(uniq)} unique after de-duplication "
                      f"({sig['duplicates_removed']} duplicates), {clusters} incident cluster(s); channels: {', '.join(chans)}")
            top = win["concept"].value_counts().index[0]
            ev.append(f"Dominant complaint: {top.replace('_', ' ')}")
        cav = []
        if social_only and len(win) >= 3:
            cav.append("All reports from social media - possible viral repetition; credibility discounted")
        if dup_ratio >= 0.4:
            cav.append(f"{dup_ratio:.0%} of reports are duplicates")
        out[dma].update(score=score, confidence=cred, evidence=ev, caveats=cav, signals=sig,
                        patterns=(["report_cluster"] if len(uniq) >= 2 else []))
    return out, review, details
