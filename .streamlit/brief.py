"""
'Recommendation explained': a plain-language paragraph for the analyst that explains the action at the top.

Structure (same for the rule-based text and the AI prompt):
  1. the action and the score in one line
  2. the main problem in everyday words, with the company's number and the peers' number
  3. how the signals connect (a possible explanation, never stated as fact)
  4. what is still healthy, so the analyst sees the balance
  5. what to check before deciding
"""
from statistics import median

LABEL = {"distress": "balance-sheet strength", "earnings": "earnings quality", "debt": "debt servicing",
         "wc": "working capital"}


def _med(res, k):
    v = [res["peer_now"][p].get(k) for p in res["peers"] if res["peer_now"][p].get(k) is not None]
    return median(v) if v else None


def _prev_days(days, chg):
    return days / (1 + chg) if chg not in (None, -1) else None


def _pct(x):
    return f"{abs(x) * 100:.0f}%"


def problem_sentence(key, i, res):
    m = lambda k: _med(res, k)
    if key == "receivables":
        prev = _prev_days(i["rec_days"], i.get("rec_days_chg"))
        pm = m("rec_days")
        s = f"The borrower is taking about {i['rec_days'] - prev:.0f} days longer to collect customer payments " \
            f"({prev:.0f} days last year, {i['rec_days']:.0f} now)"
        return s + (f", while its peers collect in about {pm:.0f} days." if pm else ".")
    if key == "inventory":
        prev = _prev_days(i["inv_days"], i.get("inv_days_chg"))
        pm = m("inv_days")
        s = f"Stock is staying in the warehouse about {i['inv_days'] - prev:.0f} days longer ({prev:.0f} to {i['inv_days']:.0f} days)"
        return s + (f"; peers hold about {pm:.0f} days." if pm else ".")
    if key == "profit_cash":
        return f"Reported profit rose {_pct(i['pat_g'])} this year, but cash generated from operations fell {_pct(i['cfo_g'])}."
    if key == "cash_conv":
        pm = m("cfo_pat")
        return f"Over the last three years only {i['cfo_pat']:.2f} rupees of cash came in for every rupee of reported profit" + \
            (f" (peers: {pm:.2f})." if pm else ".")
    if key == "icr":
        pm = m("icr")
        return f"Operating profit covers interest only {i['icr']:.1f} times" + (f" (peers: {pm:.1f} times)" if pm else "") + \
            ", so a modest fall in earnings would strain interest payments."
    if key == "leverage":
        pm = m("debt_ebitda")
        if i["debt_ebitda"] is None:
            return "Operating earnings are negative, so debt cannot currently be serviced from the business itself."
        return f"Debt equals {i['debt_ebitda']:.1f} years of operating earnings (EBITDA)" + (f", against {pm:.1f} for peers." if pm else ".")
    if key == "debt_growth":
        return f"Borrowings grew {_pct(i['debt_g'])} while revenue grew only {i['rev_g'] * 100:.0f}%."
    if key == "distress":
        pm = m("z")
        weak = min(("working capital", i["z_x1"] * 6.56), ("retained earnings", i["z_x2"] * 3.26),
                   ("operating profit", i["z_x3"] * 6.72), ("equity cushion", i["z_x4"] * 1.05), key=lambda t: t[1])[0]
        extra = " Short-term liabilities are larger than short-term assets." if i["z_x1"] < 0 else ""
        return f"The Altman Z″ score is {i['z']:.2f}, " + ("inside the distress zone (below 1.1)" if i["z"] < 1.1 else "in the grey zone (1.1 to 2.6)") + \
            (f", while peers sit at {pm:.2f}" if pm else "") + f". The weakest part is {weak}.{extra}"
    if key == "manipulation":
        return f"The Beneish M-score is {i['m']:.2f}, above the −1.78 level often seen in companies that overstated earnings."
    if key == "accruals":
        return f"Accruals are {i['accruals'] * 100:.1f}% of assets: a large part of profit is booked but not yet received in cash."
    return ""


LINKS = [
    ({"receivables", "profit_cash"}, "Slower collections could help explain the cash shortfall."),
    ({"receivables", "cash_conv"}, "Slower collections could help explain why profit is not turning into cash."),
    ({"inventory", "profit_cash"}, "Cash tied up in extra stock could be part of the gap."),
    ({"debt_growth", "profit_cash"}, "New borrowing appears to be filling the cash gap."),
    ({"debt_growth", "cash_conv"}, "New borrowing appears to be filling the gap between profit and cash."),
    ({"leverage", "icr"}, "High debt and thin interest cover together leave little room if earnings dip."),
]

CHECKS = {
    "receivables": "request the receivables ageing statement and check how much of the year-end balance has since been collected",
    "inventory": "ask for an inventory ageing and any write-down provisions",
    "profit_cash": "obtain a reconciliation from reported profit to operating cash flow",
    "cash_conv": "obtain a three-year bridge from profit to operating cash flow",
    "icr": "stress-test interest cover assuming 20% lower operating profit",
    "leverage": "review the debt maturity profile and refinancing plan for the next 24 months",
    "debt_growth": "ask what the new borrowings funded",
    "distress": "review short-term debt and payables due within 12 months and confirm committed funding lines",
    "manipulation": "review changes in accounting policies and the auditor's report for qualifications",
    "accruals": "identify the non-cash income items behind this year's profit",
}


def strengths(i, res):
    s = []
    if i.get("cfo_pat") is not None and i["cfo_pat"] >= 1.0:
        s.append(f"cash generation is healthy ({i['cfo_pat']:.2f} rupees of cash per rupee of profit over three years)")
    if i.get("icr") is not None and i["icr"] >= 3.0:
        s.append(f"interest is covered {i['icr']:.1f} times")
    if i.get("debt_ebitda") is not None and i["debt_ebitda"] <= 2.5:
        s.append(f"debt is a moderate {i['debt_ebitda']:.1f} times EBITDA")
    if i.get("z", 0) >= 2.6:
        s.append(f"the balance sheet is in Altman's safe zone (Z″ {i['z']:.2f})")
    if i.get("m") is not None and i["m"] <= -2.22:
        s.append("the Beneish M-score shows no sign of earnings manipulation")
    return s[:2]


def recommendation_brief(res, name=None):
    """Returns dict(text, checks) built only from numbers already on screen."""
    name = name or res["company"]
    cur = res["history"][-1]
    i = cur["ind"]
    pos = {"better": "better than", "inline": "in line with", "worse": "worse than"}[res["position"]]
    head = f"{name} scores {res['cews']:.0f} ({res['band'].lower()} risk), {pos} its peers " \
           f"(peer average {res['peer_avg']:.0f})."
    main = [f for f in res["flags"] if f["severity"] in ("high", "medium")] or res["flags"]
    keys = [f["key"] for f in main]
    body, shown = [], []
    if main:
        # show the main problem, plus a second one that connects to it when possible
        shown = [keys[0]]
        partner = next((k for need, _ in LINKS for k in keys[1:] if {keys[0], k} == need), None)
        if partner is None and len(keys) > 1:
            partner = keys[1]
        if partner:
            shown.append(partner)
        for k in shown:
            body.append(problem_sentence(k, i, res))
        scopes = {f["scope"] for f in main if f["key"] in shown}
        if scopes == {"Company-specific"}:
            body.append("Its peers do not show the same pattern, so this looks specific to the borrower rather than the sector.")
        elif scopes == {"Shared with peers"}:
            body.append("Peers show a similar pattern, so this is partly a sector-wide pressure.")
        else:
            body.append("Part of this is specific to the borrower and part is also seen at its peers.")
        for need, text in LINKS:
            if need <= set(shown):
                body.append(text)
                break
    else:
        top = max(cur["pillars"], key=cur["pillars"].get)
        body.append("No warning signs crossed their thresholds this year; " +
                    (f"the area to keep watching is {LABEL[top]}." if cur["pillars"][top] >= 10
                     else "all four risk areas are within comfort levels."))
    good = strengths(i, res)
    if good and main:
        body.append("On the positive side, " + " and ".join(good) + ".")
    checks = [CHECKS[k] for k in dict.fromkeys(shown + keys) if k in CHECKS][:3]
    if checks:
        body.append("Before renewal, " + checks[0] + (", and " + checks[1] if len(checks) > 1 else "") + ".")
    else:
        body.append("Renew on standard terms with the usual annual review.")
    return {"text": head + " " + " ".join(body), "checks": checks}
