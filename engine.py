"""
CEWS engine v6 - Credit Early-Warning Score.

One call to analyse() returns a single result object used by the dashboard, the AI facts and the Excel export.
Python owns every number, the score, the band, overrides and the proposed action.

Design rules
  * Missing is not zero: inputs are None when unavailable and carry a status (reported/derived/estimated/unavailable).
  * Earnings are shown three ways: reported EBIT; EBIT before identifiable exceptional items (used for scoring);
    and a sensitivity excluding all other income.
  * Missing indicators drop out and the remaining weights are rescaled; data coverage is reported. If the data cannot
    support a decision the action becomes 'Additional information required'.
  * Peer benchmark = median of the selected peers' scores.
"""
from statistics import mean, median

R, D, E, U = "reported", "derived", "estimated", "unavailable"
RANK = {R: 0, D: 1, E: 2, U: 3}

CONFIG = {
    "weights": {"distress": 0.30, "earnings": 0.25, "debt": 0.30, "wc": 0.15},
    "z": (2.6, 1.1), "m": (-2.22, -1.78), "accruals": (0.0, 0.10), "cfo_pat": (1.0, 0.5),
    "icr": (3.0, 1.5), "de": (2.0, 5.0),
    "wc_peer_danger_mult": 1.5, "wc_jump_danger": 0.30, "wc_min_days_change": 10, "wc_min_days_level": 30,
    "trend_jump": 15, "trend_penalty": 10,
    "bands": [(30, "Low"), (50, "Moderate"), (70, "High"), (1e9, "Critical")],
    "peer_gap": 10, "min_peers": 2, "override_min_events": 2,
    "min_coverage": 0.60,                 # share of the model's weight that must be available
    "near_zero_pat": 0.01,                # 3-yr PAT below 1% of 3-yr revenue: CFO/PAT not meaningful
    "beneish_max_neutral": 2,             # more neutralised indices than this: M-score not reliable
    "exc_flag_rev": 0.05, "exc_flag_pbt": 0.25,
}
PILLARS = {"distress": ["z"], "earnings": ["m", "accruals", "cfo_pat"], "debt": ["icr", "de"], "wc": ["rec", "inv"]}
IND_LABEL = {"z": "Altman Z″", "m": "Beneish M-score", "accruals": "Accruals / assets", "cfo_pat": "CFO / PAT (3-yr)",
             "icr": "Interest coverage", "de": "Debt / EBITDA", "rec": "Receivable days", "inv": "Inventory days"}
PILLAR_LABEL = {"distress": "Distress (Altman Z″)", "earnings": "Earnings quality", "debt": "Debt servicing",
                "wc": "Working capital"}
DECISION = {
    ("Low", "better"): "Proceed with routine renewal review; check need before any limit increase",
    ("Low", "inline"): "Proceed with routine renewal review",
    ("Low", "worse"): "Proceed with renewal review; monitor the weak area",
    ("Moderate", "better"): "Proceed with renewal review on normal terms",
    ("Moderate", "inline"): "Renewal review with standard covenants",
    ("Moderate", "worse"): "Renewal review with tighter covenants",
    ("High", "better"): "Renewal review with added covenants",
    ("High", "inline"): "Place on watch-list; cap sector exposure",
    ("High", "worse"): "Place on watch-list; reduce exposure",
    ("Critical", "better"): "Place on watch-list; no new lending",
    ("Critical", "inline"): "Escalate: no increase, review sector exposure",
    ("Critical", "worse"): "Escalate for exit or non-renewal review",
}
INSUFFICIENT = "Additional information required"
LIMIT_CHECK = ("Low", "better")
# which scored indicators each raw input feeds (used to say whether a missing input matters for the score)
FIELD_USE = {
    "revenue": ["m", "rec"], "cogs": ["m", "inv"], "sga": ["m"], "depreciation": ["m", "de"], "interest": ["icr"],
    "pbt": ["icr", "de", "z"], "pat": ["accruals", "cfo_pat"], "cfo": ["accruals", "cfo_pat", "m"], "other_income": [],
    "exceptional": ["icr", "de"], "ebit": ["icr", "de", "z"], "receivables": ["m", "rec"], "inventory": ["inv"],
    "ppe": ["m"], "investments": ["m"], "cash": [], "current_assets": ["z", "m"], "current_liabilities": ["z"],
    "total_assets": ["z", "m", "accruals"], "total_debt": ["de", "m"], "total_liabilities": ["z", "m"],
    "book_equity": ["z"], "retained_earnings": ["z"],
}
OPTIONAL_USE = {"other_income": "used only for the 'excluding all other income' sensitivity",
                "cash": "not used in scoring"}


FALLBACK_RULES = {
    "icr": ("no interest expense reported", "ratio undefined (no interest expense); scored 0 risk points by rule"),
    "de": ("EBITDA not positive", "ratio undefined (EBITDA before exceptional items not positive); scored 100 risk points by rule"),
    "cfo_pat": (None, "ratio not meaningful (3-year profit negative or near zero); scored by the cash-flow sign rule"),
}


def indicator_states(entry):
    """For each scored indicator: calculated / fallback / not assessed, with the reason and the scoring treatment."""
    i, sub, m = entry["ind"], entry["sub"], entry["ind"]["meta"]
    val_key = {"z": "z", "m": "m", "accruals": "accruals", "cfo_pat": "cfo_pat", "icr": "icr", "de": "de",
               "rec": "rec_days", "inv": "inv_days"}
    out = {}
    for k in [k for ks in PILLARS.values() for k in ks]:
        v, r = i.get(val_key[k]), sub.get(k)
        meta = m.get(val_key[k], {})
        if v is not None and r is not None:
            state, why = "calculated", ("estimated inputs" if meta.get("status") == E else "")
        elif r is not None:
            state = "fallback"
            why = FALLBACK_RULES.get(k, (None, "scored by a documented rule"))[1]
            if k == "cfo_pat":
                why += f" ({r:.0f} points: 3-year operating cash flow {'positive' if (i.get('cfo_cum3') or 0) > 0 else 'not positive'})"
        else:
            state = "not assessed"
            if k == "m" and i.get("beneish") and not i["beneish"]["reliable"]:
                why = f"Beneish M not reliable ({i['beneish']['reason']}); excluded and weights rescaled"
            else:
                why = (meta.get("basis") or "inputs unavailable") + "; excluded and weights rescaled"
        out[k] = {"state": state, "value": v, "risk": r, "why": why, "label": IND_LABEL[k]}
    return out


def input_coverage(res):
    """Exact numerator/denominator for the data-coverage tile."""
    d, cur = res["data"], res["cur"]
    st_ = d.get("status", {})
    last = lambda k: (st_.get(k) or [None])[-1]
    inds = [k for ks in PILLARS.values() for k in ks]
    computed = [k for k in inds if cur["sub"].get(k) is not None]
    unavailable = [k for k in st_ if last(k) == U]
    optional = [k for k in unavailable if not FIELD_USE.get(k)]
    required_missing = [k for k in unavailable if FIELD_USE.get(k)]
    estimated = [k for k in st_ if last(k) == E]
    states = indicator_states(cur)
    n_calc = sum(1 for v in states.values() if v["state"] == "calculated")
    n_fb = sum(1 for v in states.values() if v["state"] == "fallback")
    return {"states": states, "n_calculated": n_calc, "n_fallback": n_fb, "n_assessed": n_calc + n_fb,
            "n_not_assessed": len(inds) - n_calc - n_fb,
            "n_ind": len(inds), "n_computed": len(computed), "missing_ind": [k for k in inds if k not in computed],
            "optional": optional, "optional_why": {k: OPTIONAL_USE.get(k, "not used in scoring") for k in optional},
            "required_missing": required_missing, "estimated": estimated, "weighted": cur["coverage"]}


EVENT = {"exceptional": "earnings_vs_cash", "unverified_oi": "earnings_vs_cash", "profit_cash": "earnings_vs_cash",
         "accruals": "earnings_vs_cash", "cash_conv": "earnings_vs_cash",
         "negative_networth": "solvency", "distress": "solvency",
         "core_losses": "coverage", "icr": "coverage", "leverage": "coverage",
         "receivables": "working_capital", "inventory": "working_capital",
         "debt_growth": "debt_growth", "manipulation": "manipulation"}


# ---------------------------------------------------------------- helpers
def scale(x, safe, danger):
    if x is None:
        return None
    r = (x - safe) / (danger - safe)
    return max(0.0, min(1.0, r)) * 100


def band(score):
    for cut, name in CONFIG["bands"]:
        if score < cut:
            return name


def worst(*sts):
    return max(sts, key=lambda s: RANK.get(s, 3)) if sts else U


def V(d, k, i):
    if i < 0 or k not in d:
        return None
    v = d[k]
    return v[i] if i < len(v) else None


def S(d, k, i):
    st = d.get("status", {}).get(k)
    if st and 0 <= i < len(st):
        return st[i]
    return U if V(d, k, i) is None else R


def div(a, b):
    return None if (a is None or b is None or b == 0) else a / b


# ---------------------------------------------------------------- indicators
def days_measure(d, i, num, den):
    """Days on average balances when the prior year is available, else closing balance (labelled)."""
    n1, n0, dv = V(d, num, i), V(d, num, i - 1), V(d, den, i)
    if n1 is None or dv is None or dv <= 0:
        return None, "unavailable", worst(S(d, num, i), S(d, den, i))
    if n0 is not None:
        return (n1 + n0) / 2 / dv * 365, "average", worst(S(d, num, i), S(d, num, i - 1), S(d, den, i))
    return n1 / dv * 365, "closing (proxy)", worst(S(d, num, i), S(d, den, i))


def beneish(d, i):
    """Beneish (1999) 8-variable M-score with an audit trail of every index."""
    p = i - 1
    note, idx = [], {}

    def ratio(a, b):
        return div(a, b)

    def put(name, value, status, why=""):
        idx[name] = {"value": value, "status": status, "why": why}

    rev1, rev0 = V(d, "revenue", i), V(d, "revenue", p)
    rec1, rec0 = V(d, "receivables", i), V(d, "receivables", p)
    # DSRI
    if None in (rev1, rev0, rec1, rec0) or rev1 <= 0 or rev0 <= 0:
        put("DSRI", None, "missing", "receivables or sales unavailable")
    elif rec0 == 0 and rec1 == 0:
        put("DSRI", 1.0, "neutral", "no receivables reported in either year")
    elif rec0 == 0:
        put("DSRI", None, "missing", "prior-year receivables are zero")
    else:
        put("DSRI", (rec1 / rev1) / (rec0 / rev0), "computed")
    # GMI
    c1, c0 = V(d, "cogs", i), V(d, "cogs", p)
    gm1 = ratio(rev1 - c1, rev1) if None not in (rev1, c1) else None
    gm0 = ratio(rev0 - c0, rev0) if None not in (rev0, c0) else None
    if gm1 is None or gm0 is None:
        put("GMI", 1.0, "neutral", "cost of sales unavailable")
    elif gm1 <= 0 or gm0 <= 0:
        put("GMI", 1.0, "neutral", "gross margin not positive")
    else:
        put("GMI", gm0 / gm1, "computed" if worst(S(d, "cogs", i), S(d, "cogs", p)) != E else "computed (estimated COGS)")
    # AQI
    if worst(S(d, "current_assets", i), S(d, "current_assets", p)) in (E, U):
        put("AQI", 1.0, "neutral", "current assets not separately reported; soft assets cannot be isolated")
    else:
        def aq(j):
            ca, pp, inv, ta = V(d, "current_assets", j), V(d, "ppe", j), V(d, "investments", j), V(d, "total_assets", j)
            if None in (ca, pp, ta) or ta <= 0:
                return None
            return 1 - (ca + pp + (inv or 0.0)) / ta
        a1, a0 = aq(i), aq(p)
        if a1 is None or a0 is None or a0 <= 0:
            put("AQI", 1.0, "neutral", "asset-quality inputs incomplete or zero base")
        else:
            put("AQI", a1 / a0, "computed")
    # SGI
    put("SGI", rev1 / rev0 if (rev1 and rev0 and rev0 > 0) else None, "computed" if (rev1 and rev0) else "missing")
    # DEPI
    def dr(j):
        dep, pp = V(d, "depreciation", j), V(d, "ppe", j)
        return ratio(dep, dep + pp) if None not in (dep, pp) and dep + pp > 0 else None
    d1, d0 = dr(i), dr(p)
    if d1 is None or d0 is None or d1 == 0:
        put("DEPI", 1.0, "neutral", "depreciation or PPE unavailable or zero")
    else:
        put("DEPI", d0 / d1, "computed")
    # SGAI
    s1, s0 = V(d, "sga", i), V(d, "sga", p)
    if None in (s1, s0, rev1, rev0) or s0 <= 0 or s1 < 0:
        put("SGAI", 1.0, "neutral", "SG&A unavailable or zero in the prior year")
    else:
        put("SGAI", (s1 / rev1) / (s0 / rev0), "computed")
    # LVGI (adaptation: total liabilities instead of current liabilities + long-term debt)
    l1 = div(V(d, "total_liabilities", i), V(d, "total_assets", i))
    l0 = div(V(d, "total_liabilities", p), V(d, "total_assets", p))
    if l1 is None or l0 is None or l0 <= 0:
        put("LVGI", 1.0, "neutral", "liabilities or assets unavailable")
    else:
        put("LVGI", l1 / l0, "computed (adapted)")
        note.append("LVGI uses total liabilities / total assets (Beneish uses current liabilities + long-term debt).")
    # TATA (never neutralised)
    pat, cfo, ta = V(d, "pat", i), V(d, "cfo", i), V(d, "total_assets", i)
    if None in (pat, cfo, ta) or ta <= 0:
        put("TATA", None, "missing", "profit, operating cash flow or total assets unavailable")
    else:
        put("TATA", (pat - cfo) / ta, "computed (adapted)")
        note.append("TATA uses profit after tax (Beneish uses income from continuing operations).")
    if idx["AQI"]["status"] == "neutral" and "soft assets" in idx["AQI"]["why"]:
        note.append("AQI set to the neutral value 1.0: the condensed balance sheet does not separate current assets.")
    neutral = [k for k, v in idx.items() if v["status"] == "neutral"]
    missing = [k for k, v in idx.items() if v["status"] == "missing"]
    reliable = not missing and len(neutral) <= CONFIG["beneish_max_neutral"]
    m = None
    if not missing:
        x = {k: v["value"] for k, v in idx.items()}
        m = (-4.84 + 0.920 * x["DSRI"] + 0.528 * x["GMI"] + 0.404 * x["AQI"] + 0.892 * x["SGI"] + 0.115 * x["DEPI"]
             - 0.172 * x["SGAI"] + 4.679 * x["TATA"] - 0.327 * x["LVGI"])
    reason = ("" if reliable else
              (f"missing: {', '.join(missing)}" if missing else f"{len(neutral)} indices neutralised ({', '.join(neutral)})"))
    return {"M": m, "reliable": reliable, "indices": idx, "neutral": neutral, "missing": missing,
            "adaptations": note, "reason": reason}


def indicators(d, i):
    """All measures for year index i. Values are None when inputs are unavailable; 'meta' carries status and basis."""
    v = lambda k, j=i: V(d, k, j)
    s = lambda k, j=i: S(d, k, j)
    out, meta = {"year": d["years"][i]}, {}
    rev, pat, cfo, ta = v("revenue"), v("pat"), v("cfo"), v("total_assets")
    intr, dep, debt = v("interest"), v("depreciation"), v("total_debt")
    ebit1, oi, exc = v("ebit"), v("other_income"), v("exceptional")
    out.update(revenue=rev, pat=pat, cfo=cfo, debt=debt, interest=intr, depreciation=dep, book_equity=v("book_equity"),
               other_income=oi, exceptional=exc, pbt=v("pbt"))
    # ---- three earnings measures
    exc_known = exc is not None
    ebit2 = (ebit1 - exc) if (ebit1 is not None and exc_known) else ebit1
    ebit3 = (ebit1 - oi) if (ebit1 is not None and oi is not None) else None
    out.update(ebit_reported=ebit1, ebit_pre_exc=ebit2, ebit_ex_oi=ebit3)
    meta["ebit_pre_exc"] = {"status": worst(s("ebit"), s("exceptional")) if exc_known else s("ebit"),
                            "basis": ("before identified exceptional items" if exc_known
                                      else "reported (exceptional items not identifiable in this source)")}
    meta["exceptional"] = {"status": s("exceptional"), "basis": d.get("exceptional_method", "")}
    for tag, e in (("reported", ebit1), ("pre_exc", ebit2), ("ex_oi", ebit3)):
        ebitda = (e + dep) if (e is not None and dep is not None) else None
        out[f"ebitda_{tag}"] = ebitda
        if intr is None or e is None:
            out[f"icr_{tag}"], meta[f"icr_{tag}"] = None, {"status": U, "basis": "interest or EBIT unavailable"}
        elif intr == 0:
            out[f"icr_{tag}"], meta[f"icr_{tag}"] = None, {"status": s("interest"), "basis": "no interest expense reported"}
        else:
            out[f"icr_{tag}"], meta[f"icr_{tag}"] = e / intr, {"status": worst(s("interest"), s("ebit")), "basis": ""}
        if debt is None or ebitda is None:
            out[f"de_{tag}"], meta[f"de_{tag}"] = None, {"status": U, "basis": "debt or EBITDA unavailable"}
        elif debt == 0:
            out[f"de_{tag}"], meta[f"de_{tag}"] = 0.0, {"status": s("total_debt"), "basis": "no debt reported"}
        elif ebitda <= 0:
            out[f"de_{tag}"], meta[f"de_{tag}"] = None, {"status": D, "basis": "EBITDA not positive"}
        else:
            out[f"de_{tag}"], meta[f"de_{tag}"] = debt / ebitda, {"status": worst(s("total_debt"), s("ebit")), "basis": ""}
    out["icr"], out["de"] = out["icr_pre_exc"], out["de_pre_exc"]
    meta["icr"], meta["de"] = meta["icr_pre_exc"], meta["de_pre_exc"]
    out["pbt_pre_exc"] = (ebit2 - intr) if (ebit2 is not None and intr is not None) else None
    out["oi_share"] = div(oi, rev)
    out["exc_share"] = div(exc, rev)
    # ---- Altman Z''
    ca, cl, re_, be, tl = v("current_assets"), v("current_liabilities"), v("retained_earnings"), v("book_equity"), v("total_liabilities")
    if None in (ca, cl, re_, ebit1, be, tl, ta) or ta <= 0 or tl == 0:
        out["z"] = None
        meta["z"] = {"status": U, "basis": "inputs unavailable"}
        out.update(z_x1=None, z_x2=None, z_x3=None, z_x4=None)
    else:
        x1, x2, x3, x4 = (ca - cl) / ta, re_ / ta, ebit1 / ta, be / tl
        out.update(z_x1=x1, z_x2=x2, z_x3=x3, z_x4=x4, z=6.56 * x1 + 3.26 * x2 + 6.72 * x3 + 1.05 * x4)
        stz = worst(s("current_assets"), s("current_liabilities"), s("retained_earnings"), s("ebit"), s("book_equity"))
        meta["z"] = {"status": stz, "basis": "Estimated: broader balance-sheet lines approximate current assets, "
                     "current liabilities or retained earnings" if stz == E else ""}
    # ---- accruals and cash conversion
    out["accruals"] = (pat - cfo) / ta if None not in (pat, cfo, ta) and ta > 0 else None
    meta["accruals"] = {"status": worst(s("pat"), s("cfo"), s("total_assets")), "basis": ""}
    lo = max(0, i - 2)
    win = range(lo, i + 1)
    pats, cfos, revs = [V(d, "pat", j) for j in win], [V(d, "cfo", j) for j in win], [V(d, "revenue", j) for j in win]
    if None in pats or None in cfos:
        out.update(cfo_pat=None, pat_cum3=None, cfo_cum3=None)
        meta["cfo_pat"] = {"status": U, "basis": "profit or cash flow missing in the 3-year window"}
    else:
        cp, cc, cr = sum(pats), sum(cfos), sum(r for r in revs if r)
        out.update(pat_cum3=cp, cfo_cum3=cc)
        if cp <= 0 or (cr and cp < CONFIG["near_zero_pat"] * cr):
            out["cfo_pat"] = None
            meta["cfo_pat"] = {"status": D, "basis": "not meaningful: 3-year profit negative or close to zero",
                               "guard": True}
        else:
            out["cfo_pat"] = cc / cp
            meta["cfo_pat"] = {"status": D, "basis": f"{len(pats)}-year cumulative"}
    # ---- working capital days
    for k, num, den in (("rec", "receivables", "revenue"), ("inv", "inventory", "cogs")):
        val, basis, stt = days_measure(d, i, num, den)
        out[f"{k}_days"] = val
        meta[f"{k}_days"] = {"status": U if val is None else stt, "basis": basis}
        # like-for-like change: same basis in both years
        prev_val, prev_basis, _ = days_measure(d, i - 1, num, den) if i >= 1 else (None, "", U)
        if val is not None and prev_val is not None and prev_val > 0:
            if basis != prev_basis:      # fall back to closing balances for both years
                c1 = div(V(d, num, i), V(d, den, i)); c0 = div(V(d, num, i - 1), V(d, den, i - 1))
                val_c, prev_c = (c1 * 365 if c1 is not None else None), (c0 * 365 if c0 is not None else None)
                out[f"{k}_days_chg"] = (val_c / prev_c - 1) if (val_c and prev_c) else None
                out[f"{k}_days_prev"] = prev_c
                out[f"{k}_days_cmp"] = val_c
                meta[f"{k}_days_chg"] = {"basis": "closing balances (prior average not available)"}
            else:
                out[f"{k}_days_chg"] = val / prev_val - 1
                out[f"{k}_days_prev"] = prev_val
                out[f"{k}_days_cmp"] = val
                meta[f"{k}_days_chg"] = {"basis": basis}
        else:
            out[f"{k}_days_chg"] = out[f"{k}_days_prev"] = out[f"{k}_days_cmp"] = None
            meta[f"{k}_days_chg"] = {"basis": "unavailable"}
    # ---- growth (only when last year's value is positive)
    def gr(k):
        a, b = V(d, k, i), V(d, k, i - 1)
        return (a / b - 1) if (a is not None and b is not None and b > 0 and i >= 1) else None
    out.update(rev_g=gr("revenue"), pat_g=gr("pat"), cfo_g=gr("cfo"), debt_g=gr("total_debt"))
    # ---- persistent losses before exceptional items
    cnt, n = 0, 0
    for j in win:
        e1, x, it = V(d, "ebit", j), V(d, "exceptional", j), V(d, "interest", j)
        if e1 is None or it is None:
            continue
        n += 1
        if (e1 - (x or 0.0)) - it < 0:
            cnt += 1
    out["loss_years"], out["loss_window"] = cnt, n
    # ---- Beneish
    if i >= 1:
        b = beneish(d, i)
        out["beneish"], out["m"] = b, (b["M"] if b["reliable"] else None)
        out["m_raw"] = b["M"]
        meta["m"] = {"status": D if b["reliable"] else U,
                     "basis": "" if b["reliable"] else f"M-score not reliable ({b['reason']})"}
    else:
        out["beneish"], out["m"], out["m_raw"] = None, None, None
        meta["m"] = {"status": U, "basis": "needs the prior year"}
    out["meta"] = meta
    return out


# ---------------------------------------------------------------- scoring
def wc_risk(days, chg, prev, peer_days):
    if days is None:
        return None
    if days < CONFIG["wc_min_days_level"]:
        return 0.0
    peer_days = [p for p in peer_days if p is not None]
    r_peer = scale(days, median(peer_days), median(peer_days) * CONFIG["wc_peer_danger_mult"]) \
        if peer_days and median(peer_days) > 0 else 0.0
    material = chg is not None and prev is not None and abs(days - prev) >= CONFIG["wc_min_days_change"]
    r_jump = scale(chg, 0, CONFIG["wc_jump_danger"]) if material else 0.0
    return max(r_peer, r_jump)


def sub_scores(ind, peer_inds):
    m = ind["meta"]
    icr_sub = (scale(ind["icr"], *CONFIG["icr"]) if ind["icr"] is not None
               else (0.0 if m["icr"]["basis"] == "no interest expense reported" else None))
    de_sub = (scale(ind["de"], *CONFIG["de"]) if ind["de"] is not None
              else (100.0 if m["de"]["basis"] == "EBITDA not positive" else None))
    if ind["cfo_pat"] is not None:
        cp = scale(ind["cfo_pat"], *CONFIG["cfo_pat"])
    elif m["cfo_pat"].get("guard"):
        cp = 50.0 if ind["cfo_cum3"] > 0 else 100.0
    else:
        cp = None
    return {
        "z": scale(ind["z"], *CONFIG["z"]),
        "m": scale(ind["m"], *CONFIG["m"]),
        "accruals": scale(ind["accruals"], *CONFIG["accruals"]),
        "cfo_pat": cp, "icr": icr_sub, "de": de_sub,
        "rec": wc_risk(ind["rec_days"], ind["rec_days_chg"], ind["rec_days_prev"], [p["rec_days"] for p in peer_inds]),
        "inv": wc_risk(ind["inv_days"], ind["inv_days_chg"], ind["inv_days_prev"], [p["inv_days"] for p in peer_inds]),
    }


def combine(sub, weights=None, exclude=()):
    """Pillar scores, effective weights (rescaled for missing data), base score and coverage."""
    w = dict(weights or CONFIG["weights"])
    pillars, avail = {}, {}
    for p, inds in PILLARS.items():
        have = [k for k in inds if sub.get(k) is not None]
        avail[p] = have
        pillars[p] = mean(sub[k] for k in have) if (have and p not in exclude) else None
    live = {p: w[p] for p in w if pillars[p] is not None}
    tot = sum(live.values())
    eff_p = {p: (live[p] / tot if (tot and p in live) else 0.0) for p in w}
    eff_i = {k: (eff_p[p] / len(avail[p]) if pillars[p] is not None else 0.0) for p, inds in PILLARS.items() for k in inds}
    base = sum(eff_p[p] * pillars[p] for p in live) if tot else None
    coverage = sum(w[p] / len(PILLARS[p]) for p in PILLARS for k in PILLARS[p]
                   if sub.get(k) is not None and p not in exclude) / sum(w.values())
    signature = tuple(sorted(k for k in sub if sub[k] is not None))
    return {"pillars": pillars, "eff_pillar_w": eff_p, "eff_ind_w": eff_i, "base": base, "coverage": coverage,
            "signature": signature}


def score_company(name, data, peer_names, weights=None, exclude=()):
    d = data[name]
    years = d["years"]
    hist = []
    for i in range(1, len(years)):
        ind = indicators(d, i)
        y = years[i]
        peer_inds = [indicators(data[p], data[p]["years"].index(y)) for p in peer_names if y in data[p]["years"]]
        sub = sub_scores(ind, peer_inds)
        c = combine(sub, weights, exclude)
        hist.append({"year": y, "ind": ind, "sub": sub, **c,
                     "earn_method": d.get("exceptional_method") if ind["exceptional"] is not None else "none"})
    for j, h in enumerate(hist):
        h["penalty"], h["comparable"], h["penalty_note"] = 0, None, ""
        if h["base"] is None:
            h["score"], h["band_base"] = None, None
            continue
        if j > 0 and hist[j - 1]["base"] is not None:
            prev = hist[j - 1]
            comp = prev["signature"] == h["signature"] and prev["earn_method"] == h["earn_method"]
            h["comparable"] = comp
            if not comp:
                h["penalty_note"] = "prior year not comparable (different data availability or earnings basis)"
            elif h["base"] - prev["base"] > CONFIG["trend_jump"]:
                h["penalty"] = CONFIG["trend_penalty"]
                h["penalty_note"] = f"unpenalised score rose {h['base'] - prev['base']:.1f} points (> {CONFIG['trend_jump']})"
        h["score"] = min(100.0, h["base"] + h["penalty"])
        h["band_base"] = band(h["score"])
    return hist


# ---------------------------------------------------------------- flags
def pct(x):
    return f"{x * 100:+.0f}%"


def cr(x):
    if x is None:
        return "n/a"
    return f"−₹{abs(x):,.0f} cr" if x < 0 else f"₹{x:,.0f} cr"


def _flag_tests(i_own):
    """For each warning: (usable(ind), breach(ind)) applied with the SAME threshold to the borrower and every peer.
    `i_own` fixes thresholds that depend on the borrower's own level (e.g. coverage below 1.5x vs below 3.0x)."""
    def big(i, x):
        rev, pbt = i.get("revenue") or 0, i.get("pbt")
        return x is not None and rev > 0 and abs(x) > CONFIG["exc_flag_rev"] * rev and \
            (pbt is None or abs(x) > CONFIG["exc_flag_pbt"] * abs(pbt or 1))
    icr_lim = 1.5 if (i_own.get("icr") is not None and i_own["icr"] < 1.5) else 3.0
    z_lim = 1.1 if (i_own.get("z") is not None and i_own["z"] < 1.1) else 2.6
    wc = lambda k: (lambda i: i.get(f"{k}_days_cmp") is not None and i.get(f"{k}_days_chg") is not None
                    and i.get(f"{k}_days_prev") is not None,
                    lambda i: i[f"{k}_days_chg"] > 0.20 and abs(i[f"{k}_days_cmp"] - i[f"{k}_days_prev"]) >= CONFIG["wc_min_days_change"]
                    and i[f"{k}_days_cmp"] >= CONFIG["wc_min_days_level"])
    return {
        "exceptional": (lambda i: i.get("exceptional") is not None and (i.get("revenue") or 0) > 0,
                        lambda i: big(i, i["exceptional"]) and i["exceptional"] > 0),
        "unverified_oi": (lambda i: i.get("other_income") is not None and (i.get("revenue") or 0) > 0,
                          lambda i: i.get("exceptional") is None and big(i, i["other_income"]) and i["other_income"] > 0),
        "negative_networth": (lambda i: i.get("book_equity") is not None, lambda i: i["book_equity"] < 0),
        "core_losses": (lambda i: (i.get("loss_window") or 0) >= 3, lambda i: i["loss_years"] >= 3),
        "profit_cash": (lambda i: i.get("pat_g") is not None and i.get("cfo_g") is not None,
                        lambda i: i["pat_g"] > 0 and i["cfo_g"] < -0.15),
        "cash_conv": (lambda i: i.get("cfo_pat") is not None, lambda i: i["cfo_pat"] < 0.8),
        "receivables": wc("rec"),
        "inventory": wc("inv"),
        "icr": (lambda i: i.get("icr") is not None, lambda i: i["icr"] < icr_lim),
        "leverage": (lambda i: i.get("de") is not None or i["meta"]["de"]["basis"] == "EBITDA not positive",
                     lambda i: i.get("de") is None or i["de"] > 4.0),
        "debt_growth": (lambda i: i.get("debt_g") is not None and i.get("rev_g") is not None,
                        lambda i: i["debt_g"] > 0.20 and i["rev_g"] < 0.05),
        "distress": (lambda i: i.get("z") is not None, lambda i: i["z"] < z_lim),
        "manipulation": (lambda i: i.get("m") is not None, lambda i: i["m"] > -1.78),
        "accruals": (lambda i: i.get("accruals") is not None, lambda i: i["accruals"] > 0.05),
    }


def peer_check(key, i_own, peer_inds, n_selected):
    """How many selected peers can be assessed on this warning's indicator for the same period, and how many breach
    the same threshold. peer_inds: {peer: indicator dict or None (no data for the period)}."""
    usable, breach = _flag_tests(i_own)[key]
    assessed = [p for p, i in peer_inds.items() if i is not None and usable(i)]
    breached = [p for p in assessed if breach(peer_inds[p])]
    n_a, n_b = len(assessed), len(breached)
    unavailable = max(0, n_selected - n_a)
    u_txt = f"; {unavailable} peer{'s' if unavailable != 1 else ''} unavailable" if unavailable else ""
    if n_selected == 0:
        text, scope = "No peers selected", "Peer comparison unavailable"
    elif n_a == 0:
        text, scope = "Peer comparison unavailable", "Peer comparison unavailable"
    elif n_b == 0:
        text = f"0 of {n_a} assessed peer{'s' if n_a != 1 else ''} breach{'es' if n_a == 1 else ''} this threshold{u_txt}"
        scope = "Only company in the selected group with this warning" if unavailable == 0 else "Not seen in the assessed peers"
    else:
        text = f"{n_b} of {n_a} assessed peer{'s' if n_a != 1 else ''} also breach{'es' if n_b == 1 else ''}{u_txt}"
        scope = "Shared with most assessed peers" if 2 * n_b >= n_a else "Shared with some assessed peers"
    return {"selected": n_selected, "assessed": n_a, "breach": n_b, "unavailable": unavailable,
            "assessed_peers": assessed, "breached_by": breached, "text": text, "scope": scope,
            # escalation treats a warning as borrower-specific unless at least half the assessed peers share it
            "company_specific": not (n_a > 0 and 2 * n_b >= n_a)}


def red_flags(cur, peer_inds, d_has_exc, n_selected=None):
    """peer_inds: {peer: indicator dict or None}. Each flag carries a traceable peer check (see peer_check)."""
    if isinstance(peer_inds, list):                      # backwards compatible: list of peer cur dicts
        peer_inds = {f"peer {k + 1}": p["ind"] for k, p in enumerate(peer_inds)}
    n_selected = len(peer_inds) if n_selected is None else n_selected
    i = cur["ind"]
    pi = [p for p in peer_inds.values() if p is not None]
    vals = lambda k: [p.get(k) for p in pi if p.get(k) is not None]
    med = lambda k: median(vals(k)) if vals(k) else None
    flags = []

    def add(sev, key, text, peer_text):
        pc = peer_check(key, i, peer_inds, n_selected)
        flags.append({"severity": sev, "key": key, "event": EVENT[key], "text": text, "peer": peer_text,
                      "peer_check": pc, "scope": pc["scope"], "company_specific": pc["company_specific"]})

    rev = i["revenue"] or 0
    exc, oi, pbt = i["exceptional"], i["other_income"], i["pbt"]
    big = lambda x: x is not None and rev > 0 and abs(x) > CONFIG["exc_flag_rev"] * rev and (pbt is None or abs(x) > CONFIG["exc_flag_pbt"] * abs(pbt or 1))
    if big(exc) and exc > 0:
        add("high", "exceptional", f"Identified exceptional gain of {cr(exc)} ({exc / rev * 100:.0f}% of revenue); "
            f"before it, profit before tax is {cr(i['pbt_pre_exc'])}", "")
    elif not d_has_exc and big(oi) and oi > 0:
        add("medium", "unverified_oi", f"Other income of {cr(oi)} ({oi / rev * 100:.0f}% of revenue) cannot be "
            "classified as recurring or exceptional from this data", "")
    if i["book_equity"] is not None and i["book_equity"] < 0:
        add("high", "negative_networth", f"Net worth is negative ({cr(i['book_equity'])})", "")
    if i["loss_window"] >= 3 and i["loss_years"] >= 3:
        add("high", "core_losses", "Loss before identified exceptional items in each of the last 3 years", "")
    if i["pat_g"] is not None and i["pat_g"] > 0 and i["cfo_g"] is not None and i["cfo_g"] < -0.15:
        pc = vals("cfo_g")
        add("high", "profit_cash", f"Profit {pct(i['pat_g'])} but operating cash flow {pct(i['cfo_g'])}",
            f"Peer median CFO change {pct(median(pc))}" if pc else "")
    if i["cfo_pat"] is not None and i["cfo_pat"] < 0.8:
        m = med("cfo_pat")
        add("high" if i["cfo_pat"] < 0.5 else "medium", "cash_conv", f"Only {i['cfo_pat']:.2f}× of 3-year profit "
            "converted to cash", f"Peer median {m:.2f}×" if m is not None else "")
    for k, key, sev, word in (("rec", "receivables", "high", "Receivable"), ("inv", "inventory", "medium", "Inventory")):
        days, chg, prev = i[f"{k}_days_cmp"], i[f"{k}_days_chg"], i[f"{k}_days_prev"]
        if days is not None and chg is not None and chg > 0.20 and abs(days - prev) >= CONFIG["wc_min_days_change"] \
                and days >= CONFIG["wc_min_days_level"]:
            pch = vals(f"{k}_days_chg")
            pmed = median(pch) if pch else None
            add(sev, key, f"{word} days up from {prev:.0f} to {days:.0f}",
                f"Peer median change {pct(pmed)}" if pmed is not None else "")
    if i["icr"] is not None and i["icr"] < 3.0:
        m = med("icr")
        add("high" if i["icr"] < 1.5 else "medium", "icr", f"Interest coverage {i['icr']:.1f}× before identified "
            "exceptional items (comfort 3.0×)" if i["icr"] >= 1.5 else
            f"Interest coverage {i['icr']:.1f}× before identified exceptional items (below the 1.5× danger level)",
            f"Peer median {m:.1f}×" if m is not None else "")
    de_basis = i["meta"]["de"]["basis"]
    if (i["de"] is not None and i["de"] > 4.0) or de_basis == "EBITDA not positive":
        m = med("de")
        txt = "EBITDA before exceptional items is not positive" if i["de"] is None else f"Debt/EBITDA {i['de']:.1f}× (above 4.0×)"
        add("high", "leverage", txt, f"Peer median {m:.1f}×" if m is not None else "")
    if i["debt_g"] is not None and i["debt_g"] > 0.20 and i["rev_g"] is not None and i["rev_g"] < 0.05:
        add("medium", "debt_growth", f"Borrowings {pct(i['debt_g'])} while revenue {pct(i['rev_g'])}", "")
    if i["z"] is not None:
        est = " (estimated)" if i["meta"]["z"]["status"] == E else ""
        mz = med("z")
        if i["z"] < 1.1:
            add("high", "distress", f"Altman Z″ {i['z']:.2f}{est}: distress zone (below 1.1)",
                f"Peer median {mz:.2f}" if mz is not None else "")
        elif i["z"] < 2.6:
            add("low", "distress", f"Altman Z″ {i['z']:.2f}{est}: grey zone (1.1 to 2.6)",
                f"Peer median {mz:.2f}" if mz is not None else "")
    if i["m"] is not None and i["m"] > -1.78:
        mm = med("m")
        add("high", "manipulation", f"Beneish M {i['m']:.2f}: above the −1.78 warning level",
            f"Peer median {mm:.2f}" if mm is not None else "")
    if i["accruals"] is not None and i["accruals"] > 0.05:
        add("medium", "accruals", f"Accruals {i['accruals'] * 100:.1f}% of assets: profit ahead of cash", "")
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(flags, key=lambda f: order[f["severity"]])


QUESTIONS = {
    "exceptional": "How much of the exceptional gain was received in cash, and what payments or obligations linked to it are still due?",
    "unverified_oi": "Which items make up this year's other income, and which of them will recur next year?",
    "negative_networth": "What is the plan and timeline to restore positive net worth (equity raise or promoter support)?",
    "core_losses": "When does the business expect to break even before exceptional items, and on what assumptions?",
    "profit_cash": "Reconcile reported profit with operating cash flow: which working-capital items absorbed the cash?",
    "cash_conv": "Provide a three-year bridge from profit to operating cash flow.",
    "receivables": "Provide an updated receivables ageing: how much of the year-end balance has since been collected?",
    "inventory": "Is the additional inventory slow-moving or obsolete stock, or planned stocking?",
    "icr": "How will interest be paid if operating profit falls by a further 20%?",
    "leverage": "Share the debt maturity schedule for the next 24 months and the refinancing plan for each large maturity.",
    "debt_growth": "What did the new borrowings fund, and what is the maturity and refinancing schedule for them?",
    "distress": "Provide 12-month cash-flow projections and any committed funding or promoter support.",
    "manipulation": "Have revenue-recognition, capitalisation or depreciation policies changed this year?",
    "accruals": "Which non-cash income items drove this year's profit?",
}


# ---------------------------------------------------------------- the decision
def _core(name, data, peers, weights=None, exclude=()):
    """Everything that depends on the chosen peers. Returns a result dict without the extras."""
    d = data[name]
    hist = score_company(name, data, peers, weights, exclude)
    cur = hist[-1]
    prev = next((h for h in reversed(hist[:-1]) if h["score"] is not None), None)
    y = cur["year"]
    eligible = [p for p in peers if y in data[p]["years"]]
    ineligible = [(p, f"no {y} data") for p in peers if p not in eligible]
    peer_hist = {p: score_company(p, data, [x for x in [name] + eligible if x != p], weights, exclude) for p in eligible}
    pick = lambda h: next((x for x in h if x["year"] == y), None)
    peer_cur = {p: pick(peer_hist[p]) for p in eligible}
    peer_scores = {p: pc["score"] for p, pc in peer_cur.items() if pc and pc["score"] is not None}
    adequate = len(peer_scores) >= CONFIG["min_peers"]
    peer_med = median(peer_scores.values()) if peer_scores else None
    peer_inds = {p: (peer_cur[p]["ind"] if peer_cur.get(p) else None) for p in eligible}
    peer_inds.update({p: None for p, _ in ineligible})
    flags = red_flags(cur, peer_inds, cur["ind"]["exceptional"] is not None, n_selected=len(peers))
    # ---- override: distinct events, not raw flag counts
    band_base = cur["band_base"]
    band_final, override = band_base, []
    events = sorted({f["event"] for f in flags if f["severity"] == "high" and f["company_specific"]})
    ci = cur["ind"]
    if band_final in ("Low", "Moderate") and len(events) >= CONFIG["override_min_events"]:
        band_final = "High"
        override.append(f"raised to High: {len(events)} independent high-severity company-specific events "
                        f"({', '.join(e.replace('_', ' ') for e in events)})")
    if ci["book_equity"] is not None and ci["book_equity"] < 0:
        if ci["icr"] is not None and ci["icr"] < 1.0 and band_final != "Critical":
            band_final = "Critical"
            override.append("raised to Critical: negative net worth and interest coverage below 1.0×")
        elif band_final in ("Low", "Moderate"):
            band_final = "High"
            override.append("raised to High: negative net worth")
    # ---- data sufficiency
    missing_items = []
    if cur["pillars"]["debt"] is None:
        missing_items.append("interest expense, EBIT and debt (debt-servicing pillar)")
    if cur["coverage"] < CONFIG["min_coverage"]:
        miss = [IND_LABEL[k] for k in cur["sub"] if cur["sub"][k] is None]
        missing_items.append(f"data coverage {cur['coverage'] * 100:.0f}% (below {CONFIG['min_coverage'] * 100:.0f}%); "
                             f"missing: {', '.join(miss)}")
    gap = (cur["score"] - peer_med) if (adequate and cur["score"] is not None) else None
    position = None if gap is None else ("better" if gap < -CONFIG["peer_gap"] else "worse" if gap > CONFIG["peer_gap"] else "inline")
    action_key = None
    if missing_items or band_final is None:
        action = INSUFFICIENT
        action_note = "; ".join(missing_items) or "score cannot be computed"
    elif not adequate:
        action_key = (band_final, "inline")
        action = DECISION[action_key]
        action_note = "Absolute review: fewer than two selected peers with comparable data, so no peer adjustment"
    else:
        action_key = (band_final, position)
        action = DECISION[action_key]
        action_note = ""
    seen, qs = set(), []
    for f in flags:
        if f["severity"] != "low" and f["key"] not in seen:
            seen.add(f["key"]); qs.append({"key": f["key"], "q": QUESTIONS[f["key"]]})
    return {
        "company": name, "data": d, "year": y, "peers": eligible, "ineligible_peers": ineligible,
        "history": hist, "cur": cur, "prev": prev, "peer_history": peer_hist, "peer_cur": peer_cur,
        "peer_scores": peer_scores, "peer_median": peer_med, "peer_adequate": adequate, "gap": gap,
        "position": position, "flags": flags, "band_base": band_base, "band": band_final, "override": override,
        "action": action, "action_key": action_key, "action_note": action_note, "questions": qs, "events": events,
        "missing_items": missing_items,
    }


def score_change(cur, prev):
    """Pillar contributions in the prior and current year; reconciles to the change in the displayed score."""
    if prev is None or cur["score"] is None or prev["score"] is None:
        return None
    rows = []
    for p in PILLARS:
        c1 = (cur["eff_pillar_w"][p] * cur["pillars"][p]) if cur["pillars"][p] is not None else 0.0
        c0 = (prev["eff_pillar_w"][p] * prev["pillars"][p]) if prev["pillars"][p] is not None else 0.0
        w_changed = abs(cur["eff_pillar_w"][p] - prev["eff_pillar_w"][p]) > 1e-9
        rows.append({"pillar": p, "prev": c0, "cur": c1, "change": c1 - c0,
                     "prev_w": prev["eff_pillar_w"][p], "cur_w": cur["eff_pillar_w"][p], "weight_changed": w_changed,
                     "prev_score": prev["pillars"][p], "cur_score": cur["pillars"][p]})
    pen = cur["penalty"] - prev["penalty"]
    total = cur["score"] - prev["score"]
    cap = total - (sum(r["change"] for r in rows) + pen)     # non-zero only when the 100 cap binds
    return {"rows": rows, "penalty_change": pen, "total": total, "cap_effect": cap,
            "availability_changed": cur["signature"] != prev["signature"],
            "prev_year": prev["year"], "cur_year": cur["year"]}


def _fall_to(e, target_ebit):
    """EBIT fall (as a fraction of base EBIT) needed to reach target_ebit; None if not reachable by a fall."""
    if e is None or e <= 0 or target_ebit is None or target_ebit >= e:
        return None
    return (e - target_ebit) / e


def stress(res, cut):
    """EBIT (before identified exceptional items) falls by `cut` (0-0.30); interest, debt, depreciation and the
    peers are held at reported values. Recomputes the indicators EBIT feeds directly (interest coverage,
    Debt/EBITDA, Altman X3) and an indicative CEWS with the other pillars held. Historical figures are untouched."""
    cur = res["cur"]
    i = cur["ind"]
    e, it, dep, debt = i["ebit_pre_exc"], i["interest"], i["depreciation"], i["debt"]
    if e is None:
        return None
    drop = abs(e) * cut
    es = e - drop
    icr0 = (e / it) if it else None
    icr1 = (es / it) if it else None
    eb0 = (e + dep) if dep is not None else None
    eb1 = (es + dep) if dep is not None else None
    de0 = (debt / eb0) if (debt is not None and eb0 and eb0 > 0) else None
    de1 = (debt / eb1) if (debt is not None and eb1 and eb1 > 0) else None
    crossed = []
    for lim, label in ((3.0, "interest coverage falls below the 3.0× comfort level"),
                       (1.5, "interest coverage falls below the 1.5× danger level"),
                       (1.0, "interest coverage falls below 1.0× (interest no longer covered)")):
        if icr0 is not None and icr1 is not None and icr0 >= lim > icr1:
            crossed.append(label)
    for lim, label in ((4.0, "Debt/EBITDA rises above the 4.0× warning level"),
                       (5.0, "Debt/EBITDA rises above the 5.0× danger level")):
        if de0 is not None and de0 <= lim and (de1 is None or de1 > lim):
            crossed.append(label)
    # break-even falls: how far EBIT can fall before each line is crossed
    be = {}
    if it:
        for lim in (3.0, 1.5, 1.0):
            be[f"icr_{lim}"] = _fall_to(e, lim * it) if (icr0 is not None and icr0 > lim) else None
    if debt is not None and dep is not None:
        for lim in (4.0, 5.0):
            be[f"de_{lim}"] = _fall_to(e, debt / lim - dep) if (de0 is not None and de0 < lim) else None
    # ---- indicative CEWS: re-score only what EBIT feeds directly
    sub = dict(cur["sub"])
    m = i["meta"]
    if i["icr"] is not None and it:
        sub["icr"] = scale(icr1, *CONFIG["icr"])
    if sub.get("de") is not None or m["de"]["basis"] == "EBITDA not positive":
        sub["de"] = scale(de1, *CONFIG["de"]) if de1 is not None else (100.0 if (eb1 is not None and eb1 <= 0) else sub.get("de"))
    z1 = None
    ta = (res["data"].get("total_assets") or [None])[-1]
    if i["z"] is not None and ta:
        z1 = i["z"] - 6.72 * drop / ta
        if sub.get("z") is not None:
            sub["z"] = scale(z1, *CONFIG["z"])
    comb = combine(sub, res.get("weights"))
    w = cur["eff_pillar_w"]
    base1 = sum((comb["pillars"][p] or 0) * w[p] for p in w)
    score1 = min(100.0, base1 + (cur["penalty"] or 0))
    band1 = band(score1)
    band_f, why = band1, []
    events = set(res["events"])
    if icr1 is not None and icr1 < 1.5:
        events.add("coverage")
    if de1 is None and eb1 is not None and eb1 <= 0:
        events.add("coverage")
    if band_f in ("Low", "Moderate") and len(events) >= CONFIG["override_min_events"]:
        band_f = "High"
        why.append(f"raised to High: {len(events)} independent high-severity events")
    if i["book_equity"] is not None and i["book_equity"] < 0:
        if icr1 is not None and icr1 < 1.0 and band_f != "Critical":
            band_f = "Critical"; why.append("raised to Critical: negative net worth and coverage below 1.0×")
        elif band_f in ("Low", "Moderate"):
            band_f = "High"; why.append("raised to High: negative net worth")
    action1 = res["action"]
    if res["action"] != INSUFFICIENT:
        if res["peer_adequate"] and res["peer_median"] is not None:
            gap1 = score1 - res["peer_median"]
            pos1 = "better" if gap1 < -CONFIG["peer_gap"] else "worse" if gap1 > CONFIG["peer_gap"] else "inline"
        else:
            pos1 = "inline"
        action1 = DECISION[(band_f, pos1)]
    pil0, pil1 = cur["pillars"], comb["pillars"]
    moves = {p: (pil0[p], pil1[p]) for p in ("distress", "debt") if pil0.get(p) is not None and pil1.get(p) is not None}
    return {"cut": cut, "ebit": e, "ebit_s": es, "interest": it, "icr": icr0, "icr_s": icr1, "de": de0, "de_s": de1,
            "z": i["z"], "z_s": z1, "z_estimated": m["z"]["status"] == E, "crossed": crossed, "breakeven": be,
            "score": cur["score"], "score_s": score1, "band": res["band"], "band_s": band_f, "override_s": why,
            "action": res["action"], "action_s": action1, "pillar_moves": moves}


def stress_text(sr):
    """Plain-language reading of a stress result. Every number comes from `sr`."""
    if sr is None:
        return []
    x = lambda v: "n/a" if v is None else f"{v:.1f}×".replace("-", "−")
    out = []
    c = round(sr["cut"] * 100)
    if c == 0:
        out.append("Move the slider to test a fall in operating earnings. At 0% the figures equal the base case.")
    else:
        out.append(f"A {c}% fall in EBIT takes interest coverage from {x(sr['icr'])} to {x(sr['icr_s'])}"
                   + (f" and Debt/EBITDA from {x(sr['de'])} to {x(sr['de_s'])}." if sr["de"] is not None else "."))
        out.append(("This crosses a review line: " + "; ".join(sr["crossed"]) + ".") if sr["crossed"]
                   else "No review line is crossed at this level.")
        mv = sr["pillar_moves"]
        bits = [f"{'debt servicing' if p == 'debt' else 'distress (Altman Z″)'} {a:.0f} → {b:.0f}" for p, (a, b) in mv.items()
                if abs(b - a) >= 0.05]
        out.append(f"Indicative CEWS: {sr['score']:.1f} → {sr['score_s']:.1f} ({sr['band']} → {sr['band_s']})"
                   + (f"; pillar risk {', '.join(bits)}." if bits else "; pillar scores unchanged."))
        if sr["action_s"] != sr["action"]:
            out.append(f"The proposed action would change from '{sr['action']}' to '{sr['action_s']}'. Peers are held "
                       "at reported values, so this reads as a fall specific to this borrower.")
        else:
            out.append(f"The proposed action stays '{sr['action']}'.")
    be = sr["breakeven"]
    head = []
    for k, lab in (("icr_3.0", "interest coverage reaches 3.0×"), ("icr_1.5", "interest coverage reaches 1.5×"),
                   ("icr_1.0", "interest coverage reaches 1.0×"), ("de_4.0", "Debt/EBITDA reaches 4.0×"),
                   ("de_5.0", "Debt/EBITDA reaches 5.0×")):
        v = be.get(k)
        if v is not None:
            head.append(f"{lab} after a {v * 100:.0f}% fall")
    if head:
        out.append("Headroom before each line is crossed: " + "; ".join(head) + ".")
    elif sr["icr"] is not None and sr["icr"] < 1.0:
        out.append("Headroom: none. Interest is already not covered by operating earnings.")
    return out


def analyse(name, data, peers, weights=None, exclude=(), extras=True, peer_reasons=None, peer_levels=None):
    if data[name].get("is_financial"):
        raise ValueError("Banks, NBFCs and insurers are outside this model's scope (they need NPA, capital-adequacy "
                         "and liquidity measures rather than Altman, Beneish and coverage ratios).")
    res = _core(name, data, peers, weights, exclude)
    res["weights"] = dict(weights or CONFIG["weights"])
    res["_peer_data"] = {p: data[p] for p in res["peers"]}
    res["all_names"] = list(data)
    res["peer_reasons"] = peer_reasons or {}
    lv = {p: (peer_levels or {}).get(p, "not checked") for p in res["peers"]}
    res["peer_levels"] = lv
    broad = [p for p, v in lv.items() if v == "broad-sector match only"]
    res["peer_match_note"] = ("broad-sector peers only" if lv and len(broad) == len(lv) else
                              f"{len(broad)} of {len(lv)} peers are broad-sector matches only" if broad else "")
    res["change"] = score_change(res["cur"], res["prev"])
    if not extras:
        return res
    # Altman estimated? show whether the action depends on it
    zmeta = res["cur"]["ind"]["meta"]["z"]
    res["z_check"] = None
    if zmeta["status"] == E and "distress" not in exclude:
        alt = _core(name, data, res["peers"], weights, exclude=("distress",))
        res["z_check"] = {"action": alt["action"], "score": alt["cur"]["score"], "band": alt["band"],
                          "changes": alt["action"] != res["action"]}
    # leave-one-out peer test
    res["loo"] = []
    if len(res["peers"]) == 3:
        for p in res["peers"]:
            alt = _core(name, data, [x for x in res["peers"] if x != p], weights, exclude)
            res["loo"].append({"dropped": p, "action": alt["action"], "gap": alt["gap"], "median": alt["peer_median"],
                               "band": alt["band"], "stable": alt["action"] == res["action"]})
    return res
