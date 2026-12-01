"""
CEWS engine - Credit Early-Warning Score.

Input: per-company yearly financial statements (dict of lists, oldest year first).
Output: indicators, pillar sub-scores, CEWS, peer gap, decision, red flags, borrower questions.

All thresholds and weights live in CONFIG so they can be cited in the report and tuned in backtests.
"""
from statistics import mean, median

CONFIG = {
    "weights": {"distress": 0.30, "earnings": 0.25, "debt": 0.30, "wc": 0.15},
    # (safe value -> 0 risk, danger value -> 100 risk); linear in between
    "z":        (2.6, 1.1),     # Altman Z'' (non-manufacturing / emerging markets, no constant)
    "m":        (-2.22, -1.78), # Beneish 8-variable M-score
    "accruals": (0.0, 0.10),    # (PAT - CFO) / total assets   (Sloan)
    "cfo_pat":  (1.0, 0.5),     # 3-yr cumulative CFO / cumulative PAT
    "icr":      (3.0, 1.5),     # EBIT / interest
    "de":       (2.0, 5.0),     # total debt / EBITDA
    "wc_peer_danger_mult": 1.5, # days at 1.5x peer median = 100 risk
    "wc_jump_danger": 0.30,     # +30% YoY in days = 100 risk
    "wc_min_days_change": 10,   # ignore day jumps smaller than 10 days (materiality)
    "wc_min_days_level": 30,    # a cycle shorter than 30 days is not a working-capital risk
    "trend_jump": 15, "trend_penalty": 10,
    "bands": [(30, "Low"), (50, "Moderate"), (70, "High"), (101, "Critical")],
    "peer_gap": 10,
    # knock-out rule: 2+ company-specific high-severity flags lift the band to at least High
    "override_min_flags": 2,
}

DECISION = {
    ("Low", "better"): "Renew or increase limit",
    ("Low", "inline"): "Renew",
    ("Low", "worse"): "Renew, monitor the weak area",
    ("Moderate", "better"): "Renew on normal terms",
    ("Moderate", "inline"): "Renew with standard covenants",
    ("Moderate", "worse"): "Renew with tighter covenants",
    ("High", "better"): "Renew with covenants",
    ("High", "inline"): "Watch-list, cap sector exposure",
    ("High", "worse"): "Watch-list, reduce exposure",
    ("Critical", "better"): "Watch-list, no new lending",
    ("Critical", "inline"): "Do not increase; review sector",
    ("Critical", "worse"): "Exit / decline renewal",
}


def scale(x, safe, danger):
    """Map a value to 0-100 risk; works whichever direction is 'bad'."""
    if x is None:
        return None
    r = (x - safe) / (danger - safe)
    return round(max(0.0, min(1.0, r)) * 100, 1)


def sdiv(a, b):
    return None if (a is None or b in (None, 0)) else a / b


def indicators(d, i):
    """All ratios for year index i (needs i-1 for M-score and YoY)."""
    g = lambda k, j=i: d[k][j]
    ta = g("total_assets")
    ebitda = g("ebit") + g("depreciation")
    out = {
        "year": d["years"][i],
        "revenue": g("revenue"), "pat": g("pat"), "cfo": g("cfo"),
        "debt": g("total_debt"), "ebitda": ebitda,
    }
    # Altman Z'' = 6.56 X1 + 3.26 X2 + 6.72 X3 + 1.05 X4
    x1 = (g("current_assets") - g("current_liabilities")) / ta
    x2 = g("retained_earnings") / ta
    x3 = g("ebit") / ta
    x4 = g("book_equity") / g("total_liabilities")
    out.update(z_x1=x1, z_x2=x2, z_x3=x3, z_x4=x4,
               z=6.56 * x1 + 3.26 * x2 + 6.72 * x3 + 1.05 * x4)
    out["accruals"] = (g("pat") - g("cfo")) / ta
    out["icr"] = sdiv(g("ebit"), g("interest"))
    out["debt_ebitda"] = sdiv(g("total_debt"), ebitda) if ebitda > 0 else None
    days = lambda num, den: (num / den * 365) if (den and den > 0 and num and num > 0) else None
    out["rec_days"] = days(g("receivables"), g("revenue"))
    out["inv_days"] = days(g("inventory"), g("cogs"))
    # 3-year cumulative cash conversion
    lo = max(0, i - 2)
    cp, cc = sum(d["pat"][lo:i + 1]), sum(d["cfo"][lo:i + 1])
    out["cfo_pat"] = cc / cp if cp > 0 else None
    out["pat_cum3"], out["cfo_cum3"] = cp, cc
    if i >= 1:
        p = i - 1
        h = lambda k: d[k][p]
        q = lambda a, b: (a / b) if (a is not None and b not in (None, 0)) else None
        idx = lambda v: v if (v is not None and v > 0) else 1.0   # undefined index -> neutral 1.0 (common practice)
        gm_t = q(g("revenue") - g("cogs"), g("revenue"))
        gm_p = q(h("revenue") - h("cogs"), h("revenue"))
        aq = lambda j: 1 - (d["current_assets"][j] + d["ppe"][j] + d["investments"][j]) / d["total_assets"][j]
        dep = lambda j: q(d["depreciation"][j], d["depreciation"][j] + d["ppe"][j])
        lev = lambda j: d["total_liabilities"][j] / d["total_assets"][j]
        m = {
            "DSRI": idx(q(q(g("receivables"), g("revenue")), q(h("receivables"), h("revenue")))),
            "GMI": idx(q(gm_p, gm_t)) if (gm_p and gm_t and gm_p > 0 and gm_t > 0) else 1.0,
            "AQI": idx(q(aq(i), aq(p))),
            "SGI": idx(q(g("revenue"), h("revenue"))),
            "DEPI": idx(q(dep(p), dep(i))),
            "SGAI": idx(q(q(g("sga"), g("revenue")), q(h("sga"), h("revenue")))),
            "LVGI": idx(q(lev(i), lev(p))),
            "TATA": out["accruals"],
        }
        m["M"] = (-4.84 + 0.920 * m["DSRI"] + 0.528 * m["GMI"] + 0.404 * m["AQI"] + 0.892 * m["SGI"]
                  + 0.115 * m["DEPI"] - 0.172 * m["SGAI"] + 4.679 * m["TATA"] - 0.327 * m["LVGI"])
        out["beneish"] = {k: round(v, 3) for k, v in m.items()}
        out["m"] = m["M"]
        out["rev_g"] = (g("revenue") / h("revenue") - 1) if h("revenue") > 0 else None
        out["pat_g"] = (g("pat") / h("pat") - 1) if h("pat") > 0 else None
        out["cfo_g"] = (g("cfo") / h("cfo") - 1) if h("cfo") > 0 else None
        out["debt_g"] = (g("total_debt") / h("total_debt") - 1) if h("total_debt") > 0 else None
        p_rec, p_inv = days(h("receivables"), h("revenue")), days(h("inventory"), h("cogs"))
        out["rec_days_chg"] = (out["rec_days"] / p_rec - 1) if (out["rec_days"] and p_rec) else None
        out["inv_days_chg"] = (out["inv_days"] / p_inv - 1) if (out["inv_days"] and p_inv) else None
    else:
        out["m"] = None
    return out


def cfo_pat_risk(ind):
    if ind["cfo_pat"] is not None:
        return scale(ind["cfo_pat"], *CONFIG["cfo_pat"])
    return 100.0 if ind["cfo_cum3"] <= 0 else 50.0   # losses: cash-positive = 50, cash-negative = 100


def material(days, chg):
    """True if a YoY change in days is also large in absolute days."""
    if not chg or days is None:
        return False
    prior = days / (1 + chg)
    return abs(days - prior) >= CONFIG["wc_min_days_change"]


def wc_risk(days, chg, peer_days):
    peer_days = [p for p in peer_days if p]
    if days is None:
        return None          # no receivables/inventory reported (e.g. telecom, services): not scored
    if days < CONFIG["wc_min_days_level"]:
        return 0.0
    if peer_days:
        med = median(peer_days)
        r_peer = scale(days, med, med * CONFIG["wc_peer_danger_mult"])
    else:
        r_peer = 0.0
    r_jump = scale(chg, 0, CONFIG["wc_jump_danger"]) if material(days, chg) else 0.0
    return max(r_peer, r_jump)


def band(score):
    for cut, name in CONFIG["bands"]:
        if score < cut:
            return name


def pillar_scores(ind, peer_inds):
    sub = {
        "z": scale(ind["z"], *CONFIG["z"]),
        "m": scale(ind["m"], *CONFIG["m"]) if ind["m"] is not None else None,
        "accruals": scale(ind["accruals"], *CONFIG["accruals"]),
        "cfo_pat": cfo_pat_risk(ind),
        "icr": scale(ind["icr"], *CONFIG["icr"]) if ind["icr"] is not None else 0.0,
        "de": scale(ind["debt_ebitda"], *CONFIG["de"]) if ind["debt_ebitda"] is not None else 100.0,
        "rec": wc_risk(ind["rec_days"], ind.get("rec_days_chg"), [p["rec_days"] for p in peer_inds]),
        "inv": wc_risk(ind["inv_days"], ind.get("inv_days_chg"), [p["inv_days"] for p in peer_inds]),
    }
    avg = lambda *k: round(mean([sub[x] for x in k if sub[x] is not None] or [0.0]), 1)
    pillars = {
        "distress": sub["z"],
        "earnings": avg("m", "accruals", "cfo_pat"),
        "debt": avg("icr", "de"),
        "wc": avg("rec", "inv"),
    }
    w = CONFIG["weights"]
    raw = round(sum(pillars[k] * w[k] for k in w), 1)
    return sub, pillars, raw


def score_company(name, data, peer_names):
    """Score every year (from year index 1) for one company against its peers."""
    years = data[name]["years"]
    hist = []
    for i in range(1, len(years)):
        ind = indicators(data[name], i)
        y = years[i]
        # align peers by fiscal-year label, not position (sources can cover different years)
        peer_inds = [indicators(data[p], data[p]["years"].index(y)) for p in peer_names if y in data[p]["years"]]
        sub, pillars, raw = pillar_scores(ind, peer_inds)
        hist.append({"year": years[i], "ind": ind, "sub": sub, "pillars": pillars, "raw": raw})
    for j, h in enumerate(hist):
        pen = 0
        if j > 0 and h["raw"] - hist[j - 1]["raw"] > CONFIG["trend_jump"]:
            pen = CONFIG["trend_penalty"]
        h["penalty"] = pen
        h["cews"] = round(min(100.0, h["raw"] + pen), 1)
        h["band"] = band(h["cews"])
    return hist


def peer_position(gap):
    t = CONFIG["peer_gap"]
    return "better" if gap < -t else ("worse" if gap > t else "inline")


def pct(x):
    return f"{x * 100:+.0f}%"


def red_flags(cur, peer_curs):
    """Rule-based flags; each says whether peers share the problem."""
    i, pi = cur["ind"], [p["ind"] for p in peer_curs]
    med = lambda k: median([p[k] for p in pi if p.get(k) is not None]) if any(p.get(k) is not None for p in pi) else None
    flags = []
    pm = lambda k, d=2, suf="": (f"Peer median {med(k):.{d}f}{suf}" if med(k) is not None else "")
    lt = lambda k, x: med(k) is not None and med(k) < x
    gt = lambda k, x: med(k) is not None and med(k) > x

    def add(sev, key, text, peer_text, shared):
        flags.append({"severity": sev, "key": key, "text": text,
                      "peer": peer_text, "scope": "Shared with peers" if shared else "Company-specific"})

    if i.get("pat_g") is not None and i["pat_g"] > 0 and i.get("cfo_g") is not None and i["cfo_g"] < -0.15:
        pc = [p.get("cfo_g") for p in pi if p.get("cfo_g") is not None]
        pp = [p.get("pat_g") for p in pi if p.get("pat_g") is not None]
        shared = bool(pc) and median(pc) < -0.15 and bool(pp) and median(pp) > 0
        add("high", "profit_cash", f"Profit {pct(i['pat_g'])} but operating cash flow {pct(i['cfo_g'])}",
            f"Peer median CFO change {pct(median(pc))}" if pc else "", shared)
    if i["cfo_pat"] is not None and i["cfo_pat"] < 0.8:
        m = med("cfo_pat")
        add("high" if i["cfo_pat"] < 0.5 else "medium", "cash_conv",
            f"Only {i['cfo_pat']:.2f}x of 3-year profit converted to cash",
            f"Peer median {m:.2f}x" if m else "", m is not None and m < 0.8)
    if (i.get("rec_days_chg") or 0) > 0.20 and material(i["rec_days"], i["rec_days_chg"]):
        m = med("rec_days")
        add("high", "receivables", f"Receivable days up {pct(i['rec_days_chg'])} to {i['rec_days']:.0f}",
            pm("rec_days", 0, " days"), m is not None and i["rec_days"] <= m * 1.2)
    if (i.get("inv_days_chg") or 0) > 0.20 and material(i["inv_days"], i["inv_days_chg"]):
        m = med("inv_days")
        add("medium", "inventory", f"Inventory days up {pct(i['inv_days_chg'])} to {i['inv_days']:.0f}",
            pm("inv_days", 0, " days"), m is not None and i["inv_days"] <= m * 1.2)
    if i["icr"] is not None and i["icr"] < 3.0:
        m = med("icr")
        add("high" if i["icr"] < 1.5 else "medium", "icr", f"Interest coverage {i['icr']:.1f}x, below 3.0x comfort",
            f"Peer median {m:.1f}x" if m else "", m is not None and m < 3.0)
    if i["debt_ebitda"] is None or i["debt_ebitda"] > 4.0:
        m = med("debt_ebitda")
        txt = "EBITDA negative; debt cannot be serviced from operations" if i["debt_ebitda"] is None \
            else f"Debt/EBITDA {i['debt_ebitda']:.1f}x, above 4.0x"
        add("high", "leverage", txt, f"Peer median {m:.1f}x" if m else "", m is not None and m > 4.0)
    if i.get("debt_g") is not None and i["debt_g"] > 0.20 and i.get("rev_g") is not None and i["rev_g"] < 0.05:
        add("medium", "debt_growth", f"Borrowings {pct(i['debt_g'])} while revenue {pct(i['rev_g'])}", "", False)
    if i["z"] < 1.1:
        add("high", "distress", f"Altman Z'' {i['z']:.2f}: distress zone (<1.1)", pm("z"), lt("z", 1.1))
    elif i["z"] < 2.6:
        add("low", "distress", f"Altman Z'' {i['z']:.2f}: grey zone (1.1-2.6)", pm("z"), lt("z", 2.6))
    if i["m"] is not None and i["m"] > -1.78:
        add("high", "manipulation", f"Beneish M {i['m']:.2f}: above -1.78 manipulation threshold",
            pm("m"), gt("m", -1.78))
    if i["accruals"] > 0.05:
        add("medium", "accruals", f"Accruals {i['accruals'] * 100:.1f}% of assets: profit ahead of cash", "", False)
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(flags, key=lambda f: order[f["severity"]])


QUESTIONS = {
    "profit_cash": "Reconcile reported profit with operating cash flow: which working-capital items absorbed the cash?",
    "cash_conv": "Provide a 3-year bridge from profit to operating cash flow.",
    "receivables": "Share the receivables ageing schedule: how much is overdue beyond 180 days, and from which customers?",
    "inventory": "Explain the inventory build-up: is it slow-moving or obsolete stock, or planned stocking?",
    "icr": "How will interest be serviced if EBIT falls a further 20%?",
    "leverage": "Share the debt maturity profile and refinancing plan for the next 24 months.",
    "debt_growth": "What did the new borrowings fund, given revenue has not grown?",
    "distress": "Provide 12-month cash-flow projections and any promoter support commitments.",
    "manipulation": "Explain changes in revenue recognition, capitalisation or depreciation policies.",
    "accruals": "Which non-cash income items (unbilled revenue, other income) drove profit this year?",
}


def ai_note_demo(name, cur, prev, gap, pos, flags, peers):
    """Template stand-in for the AI note in the demo. The live version sends the same facts to the AI model."""
    lead = {"better": "better than its peers", "inline": "in line with its peers", "worse": "worse than its peers"}[pos]
    s = [f"{name} scores {cur['cews']:.0f} ({cur['band'].lower()} risk on the score alone), {lead} (gap {gap:+.0f} vs {', '.join(peers)})."]
    if prev:
        d = cur["cews"] - prev["cews"]
        s.append(f"The score has {'worsened' if d > 0 else 'improved'} by {abs(d):.0f} points since {prev['year']}.")
    top = max(cur["pillars"], key=cur["pillars"].get)
    names = {"distress": "balance-sheet distress", "earnings": "earnings quality", "debt": "debt servicing", "wc": "working-capital stress"}
    s.append(f"The biggest driver is {names[top]} (pillar risk {cur['pillars'][top]:.0f}).")
    own = [f for f in flags if f["scope"] == "Company-specific" and f["severity"] != "low"]
    sec = [f for f in flags if f["scope"] == "Shared with peers" and f["severity"] != "low"]
    if own:
        s.append("Company-specific concerns: " + "; ".join(f["text"].lower() for f in own[:3]) + ".")
    if sec:
        s.append("Shared with peers (sector issue): " + "; ".join(f["text"].lower() for f in sec[:2]) + ".")
    if not own and not sec:
        s.append("No material red flags; cash conversion and debt servicing are within comfort levels.")
    return " ".join(s)


def analyse(name, data, peers):
    hist = score_company(name, data, peers)
    peer_hist = {}
    for p in peers:
        others = [x for x in [name] + peers if x != p]
        peer_hist[p] = score_company(p, data, others)
    cur, prev = hist[-1], (hist[-2] if len(hist) > 1 else None)
    pick = lambda h: next((x for x in h if x["year"] == cur["year"]), h[-1])
    peer_cur = [pick(peer_hist[p]) for p in peers]
    peer_avg = mean(p["cews"] for p in peer_cur)
    gap = round(cur["cews"] - peer_avg, 1)
    pos = peer_position(gap)
    flags = red_flags(cur, peer_cur)
    band_final, override = cur["band"], None
    n_high = sum(1 for f in flags if f["severity"] == "high" and f["scope"] == "Company-specific")
    if n_high >= CONFIG["override_min_flags"] and band_final in ("Low", "Moderate"):
        band_final = "High"
        override = f"Band raised from {cur['band']} to High: {n_high} company-specific high-severity red flags"
    seen, qs = set(), []
    for f in flags:
        if f["severity"] != "low" and f["key"] not in seen:
            seen.add(f["key"]); qs.append(QUESTIONS[f["key"]])
    return {
        "company": name, "sector": data[name]["sector"], "peers": peers,
        "history": hist, "peer_history": peer_hist,
        "peer_now": {p: pc["ind"] for p, pc in zip(peers, peer_cur)},
        "cews": cur["cews"], "band_score": cur["band"], "band": band_final, "override": override,
        "peer_avg": round(peer_avg, 1),
        "gap": gap, "position": pos, "action": DECISION[(band_final, pos)],
        "flags": flags, "questions": qs[:5],
        "note": ai_note_demo(name, cur, prev, gap, pos, flags, peers),
    }
