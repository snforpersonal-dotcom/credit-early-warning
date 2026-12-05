"""Peer selection for live mode.

Ranks every non-financial Nifty 500 company by similarity to the borrower, using several signals so that one
missing source never decides the result:
  * same Yahoo industry (narrow business activity)          +4
  * shared business keyword in the company name             +2  (e.g. tubes/pipes, steel/ispat, cement)
  * same NSE industry (broad)                               +1
  * same Yahoo sector                                       +0.5
  * same fiscal-year end (so the same FY can be compared)    +0.5
  * size: minus 0.6 x |ln(market-cap ratio)|, capped at 3
If Yahoo cannot be reached for the borrower, the ranking falls back to keywords + NSE industry, never to
alphabetical order. Every chosen peer carries a plain-language reason and its similarity score.
"""
import math
import re

KEYWORD_GROUPS = {
    "steel": ["steel", "steels", "ispat", "iron", "sponge"],
    "pipes and tubes": ["tube", "tubes", "pipe", "pipes", "saw"],
    "aluminium and copper": ["aluminium", "aluminum", "copper", "zinc", "hindalco", "nalco"],
    "cement": ["cement", "cements"],
    "pharmaceuticals": ["pharma", "pharmaceuticals", "laboratories", "labs", "drugs", "lifesciences", "biocon"],
    "power": ["power", "energy", "thermal", "renewable", "renewables", "solar"],
    "automobiles": ["motors", "motor", "auto", "automotive", "tractors"],
    "tyres": ["tyre", "tyres", "rubber"],
    "chemicals": ["chemical", "chemicals", "fluoro", "fluorochemicals", "petrochemicals", "agrochemicals"],
    "cables and wires": ["cable", "cables", "wire", "wires"],
    "textiles": ["textile", "textiles", "fabrics", "fibre", "fibres", "yarn", "spinning"],
    "realty": ["realty", "estates", "properties", "developers"],
    "infrastructure": ["infra", "infrastructure", "constructions", "projects"],
    "telecom": ["telecom", "communications", "tele", "towers"],
    "food and beverages": ["foods", "food", "beverages", "breweries", "spirits", "distilleries", "sugar", "agro"],
    "hotels": ["hotel", "hotels", "hospitality", "resorts"],
    "media": ["media", "entertainment", "broadcasting", "films"],
    "software": ["technologies", "infotech", "software", "systems", "digital", "tech"],
    "hospitals": ["hospital", "hospitals", "healthcare", "medical", "diagnostics"],
    "paints": ["paints", "coatings"],
    "fertilisers": ["fertilisers", "fertilizers"],
    "oil and gas": ["oil", "gas", "petroleum", "refineries"],
    "logistics": ["logistics", "shipping", "ports", "transport"],
}
WORD2GROUP = {w: g for g, ws in KEYWORD_GROUPS.items() for w in ws}


def keyword_groups(name):
    words = re.findall(r"[a-z]+", str(name).lower())
    return {WORD2GROUP[w] for w in words if w in WORD2GROUP}


def shortlist(target_symbol, target_industry, target_name, universe, limit=80):
    """Candidates worth a Yahoo lookup: keyword matches (any NSE industry) first, then the same NSE industry.
    `universe` is a list of dicts with Symbol, Company Name, Industry (financials already removed)."""
    groups = keyword_groups(target_name)
    kw, same = [], []
    for r in universe:
        if r["Symbol"] == target_symbol:
            continue
        if groups & keyword_groups(r["Company Name"]):
            kw.append(r)
        elif r["Industry"] == target_industry:
            same.append(r)
    return (kw + same)[:limit]


def rank_peers(target, candidates, info, n=3):
    """target / candidates: dicts with Symbol, Company Name, Industry.
    info: {symbol: (yahoo_industry, market_cap_cr, fy_end, yahoo_sector)} with None for unknown values.
    Returns a ranked list of (symbol, score, reason, match level), closest business activity first."""
    t_ind, t_mc, t_fy, t_sec = info.get(target["Symbol"], (None, None, None, None))
    t_groups = keyword_groups(target["Company Name"])
    ranked = []
    for c in candidates:
        c_ind, c_mc, c_fy, c_sec = info.get(c["Symbol"], (None, None, None, None))
        score, bits = 0.0, []
        if t_ind and c_ind and t_ind == c_ind:
            score += 4; bits.append(f"same business activity ({c_ind})")
        shared = t_groups & keyword_groups(c["Company Name"])
        if shared:
            score += 2; bits.append(f"similar business ({', '.join(sorted(shared))})")
        if c["Industry"] == target["Industry"]:
            score += 1; bits.append(f"same NSE industry ({c['Industry']})")
        if t_sec and c_sec and t_sec == c_sec and not (t_ind and c_ind and t_ind == c_ind):
            score += 0.5; bits.append(f"same sector ({c_sec})")
        if t_fy and c_fy and t_fy == c_fy:
            score += 0.5
        if t_mc and c_mc:
            score -= min(3.0, 0.6 * abs(math.log(c_mc / t_mc)))
            bits.append(f"market cap ₹{c_mc:,.0f} cr vs ₹{t_mc:,.0f} cr")
        elif t_mc and not c_mc:
            score -= 1.0          # no Yahoo profile: statements are also likely to be missing
        if score <= 0:
            continue
        level = ("close match (same business activity)" if (t_ind and c_ind and t_ind == c_ind) else
                 "related business (shared business keyword)" if shared else "broad-sector match only")
        ranked.append((c["Symbol"], round(score, 2), "; ".join(bits), level))
    # closest business activity first; similarity score breaks ties within a level
    rank_lv = {"close match (same business activity)": 0, "related business (shared business keyword)": 1,
               "broad-sector match only": 2}
    ranked.sort(key=lambda x: (rank_lv[x[3]], -x[1], x[0]))
    if not t_ind and not t_mc:
        ranked = [(s, sc, r + " · Yahoo profile unavailable, chosen on name and NSE industry", lv) for s, sc, r, lv in ranked]
    return ranked
