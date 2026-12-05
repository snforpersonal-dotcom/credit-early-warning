"""
Credit note, borrower question and traceable evidence.

Python owns the score, band, override and action. The narrative layer only chooses evidence and explains it.

  evidence_catalogue(res)  -> every number the note may use, each with company, period, metric, value and unit
  rule_note(res)           -> verified rule-based headline, 70-110 word note and one question (always available)
  ai_note(res, key)        -> AI version; accepted only if validate() passes, otherwise the rule-based note
"""
import json
import re
from statistics import median

from engine import QUESTIONS, PILLAR_LABEL, E

DIRECTIONS = {"up", "down", "flat"}


def _cr(x):
    if x is None:
        return "n/a"
    return f"−₹{abs(x):,.0f} cr" if x < 0 else f"₹{x:,.0f} cr"


class Ev:
    """Evidence catalogue with stable ids."""

    def __init__(self):
        self.items, self.used = {}, []

    def add(self, key, company, period, metric, value, unit, direction=None, status="", basis=""):
        if value is None:
            return None
        self.items[key] = {"id": key, "company": company, "period": period, "metric": metric, "value": value,
                           "unit": unit, "direction": direction, "status": status, "basis": basis}
        return key

    def use(self, *keys):
        for k in keys:
            if k in self.items and k not in self.used:
                self.used.append(k)

    def fmt(self, key, dp=None):
        if key not in self.items:
            return "n/a"
        it = self.items[key]
        v, u = it["value"], it["unit"]
        if u == "days":
            return f"{v:.0f} days"
        if u == "x":
            return f"{v:.{1 if dp is None else dp}f}×".replace("-", "−")
        if u == "%":
            return f"{v:+.0f}%" if it["direction"] else f"{v:.0f}%"
        if u == "₹ cr":
            return _cr(v)
        if u == "score":
            return f"{v:.0f}"
        return f"{v:.2f}"


def evidence_catalogue(res):
    ev = Ev()
    co, y = res["data"]["name"], res["year"]
    i = res["cur"]["ind"]
    prev = res["prev"]
    py = prev["year"] if prev else None
    pi = prev["ind"] if prev else {}
    peers = {p: res["peer_cur"][p]["ind"] for p in res["peers"] if res["peer_cur"].get(p)}
    pmed = lambda k: median([v[k] for v in peers.values() if v.get(k) is not None]) if any(v.get(k) is not None for v in peers.values()) else None
    st = lambda k: i["meta"].get(k, {}).get("status", "")
    ev.add("score", co, y, "CEWS", res["cur"]["score"], "score")
    if prev and prev["score"] is not None:
        ev.add("score_prev", co, py, "CEWS", prev["score"], "score")
    ev.add("peer_median_score", "selected peers (median)", y, "CEWS", res["peer_median"], "score")
    for k, unit in (("rec_days", "days"), ("inv_days", "days")):
        if i.get(f"{k}_cmp") is not None and i.get(f"{k}_prev") is not None:
            ch = i[f"{k}_cmp"] - i[f"{k}_prev"]
            dirn = "up" if ch > 0.5 else "down" if ch < -0.5 else "flat"
            ev.add(f"{k}_now", co, y, k.replace("_", " "), i[f"{k}_cmp"], "days", dirn, basis=i["meta"][f"{k}_chg"]["basis"])
            ev.add(f"{k}_before", co, py, k.replace("_", " "), i[f"{k}_prev"], "days", basis=i["meta"][f"{k}_chg"]["basis"])
            pch = [v[f"{k}_cmp"] - v[f"{k}_prev"] for v in peers.values() if v.get(f"{k}_cmp") is not None and v.get(f"{k}_prev") is not None]
            if pch:
                m = median(pch)
                ev.add(f"{k}_peer_change", "selected peers (median)", y, f"change in {k.replace('_', ' ')}", m, "days",
                       "up" if m > 0.5 else "down" if m < -0.5 else "flat")
        elif i.get(k) is not None:
            ev.add(f"{k}_now", co, y, k.replace("_", " "), i[k], "days", basis=i["meta"][k]["basis"])
    for k, label in (("icr", "interest coverage before identified exceptional items"), ("de", "debt / EBITDA before identified exceptional items"),
                     ("icr_reported", "reported interest coverage"), ("cfo_pat", "3-year CFO / PAT")):
        if i.get(k) is not None:
            ev.add(k, co, y, label, i[k], "x", status=st(k))
            m = pmed(k)
            if m is not None:
                ev.add(f"{k}_peer", "selected peers (median)", y, label, m, "x")
    for k, label in (("pat", "profit after tax"), ("cfo", "operating cash flow"), ("exceptional", "identified exceptional items"),
                     ("pbt", "profit before tax"), ("pbt_pre_exc", "profit before tax before identified exceptional items"),
                     ("book_equity", "net worth"), ("pat_cum3", "3-year profit after tax"), ("cfo_cum3", "3-year operating cash flow"),
                     ("other_income", "other income")):
        if i.get(k) is not None:
            ev.add(k, co, y, label, i[k], "₹ cr", status=i["meta"].get(k, {}).get("status", ""))
    if pi:
        for k, label in (("pat", "profit after tax"), ("cfo", "operating cash flow")):
            if pi.get(k) is not None:
                ev.add(f"{k}_before", co, py, label, pi[k], "₹ cr")
    for k, label in (("pat_g", "change in profit after tax"), ("cfo_g", "change in operating cash flow"),
                     ("rev_g", "change in revenue"), ("debt_g", "change in borrowings")):
        if i.get(k) is not None:
            ev.add(k, co, y, label, i[k] * 100, "%", "up" if i[k] > 0 else "down" if i[k] < 0 else "flat")
    pc = [v["cfo_g"] for v in peers.values() if v.get("cfo_g") is not None]
    if pc:
        m = median(pc) * 100
        ev.add("cfo_g_peer", "selected peers (median)", y, "change in operating cash flow", m, "%", "up" if m > 0 else "down")
    if i.get("z") is not None:
        ev.add("z", co, y, "Altman Z″" + (" (estimated)" if st("z") == E else ""), i["z"], "index", status=st("z"))
        m = pmed("z")
        if m is not None:
            ev.add("z_peer", "selected peers (median)", y, "Altman Z″", m, "index")
    if i.get("m") is not None:
        ev.add("m", co, y, "Beneish M-score", i["m"], "index")
    if i.get("accruals") is not None:
        ev.add("accruals", co, y, "accruals / total assets", i["accruals"] * 100, "%")
    for key, val, metric in (("cut_z_distress", 1.1, "Altman Z″ distress threshold"), ("cut_z_safe", 2.6, "Altman Z″ safe threshold"),
                             ("cut_icr", 3.0, "interest coverage comfort level")):
        ev.add(key, "model threshold", "", metric, val, "x" if key == "cut_icr" else "index")
    for p, sc in res["cur"]["pillars"].items():
        if sc is not None:
            ev.add(f"pillar_{p}", co, y, f"{PILLAR_LABEL[p]} pillar risk (0-100)", sc, "score")
    ev.add("loss_years", co, y, "years with a loss before exceptional items (of last 3)", i.get("loss_years"), "years")
    return ev


# ---------------------------------------------------------------- rule-based note
def _healthy_bits(ev, i):
    """Candidate counter-signals as (evidence_key, text); the caller marks the ones it uses."""
    bits = []
    if i.get("icr") is not None and i["icr"] >= 3.0:
        bits.append(("icr", f"interest coverage is {ev.fmt('icr')}"))
    if i.get("cfo_pat") is not None and i["cfo_pat"] >= 1.0:
        bits.append(("cfo_pat", f"three-year operating cash flow is {ev.fmt('cfo_pat', 2)} profit"))
    if i.get("de") is not None and i["de"] <= 2.5:
        bits.append(("de", f"debt is {ev.fmt('de')} EBITDA"))
    if i.get("cfo") is not None and i["cfo"] > 0 and not bits:
        bits.append(("cfo", f"operating cash flow was positive at {ev.fmt('cfo')}"))
    return bits


def _rose_fell(ev, key):
    it = ev.items[key]
    v = it["value"]
    return f"{'rose' if v > 0 else 'fell' if v < 0 else 'was unchanged'} {abs(v):.0f}%"


def rule_note(res):
    ev = evidence_catalogue(res)
    i, y = res["cur"]["ind"], res["year"]
    py = res["prev"]["year"] if res["prev"] else "the prior year"
    action = res["action"]
    flags = [f for f in res["flags"] if f["severity"] in ("high", "medium")]
    keys = [f["key"] for f in flags]
    own = [f for f in flags if f["scope"] == "Company-specific"]
    main = (own or flags or [None])[0]
    s, question_key = [], None
    peers_txt = "the selected peers"

    if action == "Additional information required":
        s.append(f"The data available for {y} cannot support a renewal decision: {res['action_note']}.")
        s.append("The score below is shown for reference only and should not be relied on until the missing items are supplied.")
        q = "Please provide audited financial statements for the latest year, including the notes on borrowings, interest and other income."
        return _finish(ev, res, s, q, "missing")

    if main is None:
        bits = _healthy_bits(ev, i)
        for k_, _ in bits:
            ev.use(k_)
        s.append(f"No medium or high warning thresholds were crossed in {y}" + (": " + ", ".join(t for _, t in bits) + "." if bits else "."))
        if res["peer_median"] is not None:
            ev.use("score", "peer_median_score")
            s.append(f"The company scores {ev.fmt('score')} on CEWS against a median of {ev.fmt('peer_median_score')} for {peers_txt}"
                     + (f", and {ev.fmt('score_prev')} in {py}." if "score_prev" in ev.items and not ev.use("score_prev") else "."))
        low = [f for f in res["flags"] if f["severity"] == "low"]
        if low and low[0]["key"] == "distress":
            ev.use("z")
            est = i["meta"]["z"]["status"] == E
            ev.use("cut_z_distress", "cut_z_safe")
            s.append(f"The weak area is Altman Z″ at {i['z']:.2f}{' (estimated)' if est else ''}, in the grey zone between 1.1 and 2.6.")
            if est and res.get("z_check"):
                zc = res["z_check"]
                s.append("Because it rests on approximated balance-sheet lines, excluding it would give "
                         f"'{zc['action']}'" + (", so it is worth confirming." if zc["changes"] else "."))
        else:
            top = max((p for p in res["cur"]["pillars"] if res["cur"]["pillars"][p] is not None), key=lambda p: res["cur"]["pillars"][p])
            lab = PILLAR_LABEL[top]
            ev.use(f"pillar_{top}")
            s.append(f"The area to keep under review is {lab[0].lower() + lab[1:]}, the highest of the four pillar risk scores "
                     f"at {res['cur']['pillars'][top]:.0f} out of 100.")
        s.append("Routine monitoring at the next annual review is reasonable.")
        q = ("Have there been any material changes since the year-end, such as new borrowing, loss of a large customer or "
             "one-off items, that the annual accounts do not yet show?")
        if low and low[0]["key"] == "distress" and i["meta"]["z"]["status"] == E and res.get("z_check", {}) and res["z_check"]["changes"]:
            q = ("Please provide the schedule of current assets and current liabilities, so working capital can be measured "
                 "directly rather than estimated.")
        return _finish(ev, res, s, q, "routine")

    k = main["key"]
    question_key = k
    if k == "exceptional":
        ev.use("pbt", "exceptional", "pbt_pre_exc", "icr", "icr_reported")
        s.append(f"Reported {y} profit before tax of {ev.fmt('pbt')} includes identified exceptional items of about "
                 f"{ev.fmt('exceptional')}; before them, profit before tax is {ev.fmt('pbt_pre_exc')}.")
        if "icr" in ev.items and "icr_reported" in ev.items:
            s.append(f"On that basis interest coverage is {ev.fmt('icr')}, against {ev.fmt('icr_reported')} as reported.")
        if "icr_peer" in ev.items:
            ev.use("icr_peer"); s.append(f"The selected peers' median coverage is {ev.fmt('icr_peer')}.")
        if "negative_networth" in keys:
            ev.use("book_equity"); s.append(f"Net worth remains negative at {ev.fmt('book_equity')}.")
    elif k == "receivables":
        ev.use("rec_days_before", "rec_days_now")
        s.append(f"Collection time increased from {ev.fmt('rec_days_before')} in {py} to {ev.fmt('rec_days_now')} in {y}.")
        if "rec_days_peer_change" in ev.items:
            ev.use("rec_days_peer_change")
            m = ev.items["rec_days_peer_change"]["value"]
            s.append(f"For {peers_txt}, the median change was {m:+.0f} days.")
            if m >= 10:
                question_key = "receivables_sector"
        if "profit_cash" in keys:
            ev.use("pat_g", "cfo_g")
            s.append(f"Operating cash flow {_rose_fell(ev, 'cfo_g')} while profit {_rose_fell(ev, 'pat_g')}, "
                     "so slower collections may be contributing to the cash shortfall.")
    elif k == "profit_cash":
        ev.use("pat_g", "cfo_g", "cfo_before", "cfo")
        s.append(f"Profit {_rose_fell(ev, 'pat_g')} in {y} while operating cash flow {_rose_fell(ev, 'cfo_g')}, "
                 f"from {ev.fmt('cfo_before')} to {ev.fmt('cfo')}.")
        if "cfo_g_peer" in ev.items:
            ev.use("cfo_g_peer"); s.append(f"For {peers_txt}, median operating cash flow {_rose_fell(ev, 'cfo_g_peer')}.")
        for other, txt in (("inventory", "inv_days"), ("receivables", "rec_days")):
            if other in keys and f"{txt}_now" in ev.items and f"{txt}_before" in ev.items:
                ev.use(f"{txt}_before", f"{txt}_now")
                word = "Inventory" if other == "inventory" else "Receivable"
                s.append(f"{word} days moved from {ev.fmt(txt + '_before')} to {ev.fmt(txt + '_now')}, which may explain part of the gap.")
                question_key = other
                break
    elif k in ("icr", "leverage", "core_losses"):
        if i.get("icr") is not None:
            ev.use("icr", "cut_icr"); s.append(f"Interest coverage before identified exceptional items is {ev.fmt('icr')} in {y}, below the 3.0× comfort level.")
        if i.get("de") is not None:
            ev.use("de"); s.append(f"Debt is {ev.fmt('de')} EBITDA.")
        elif res["cur"]["ind"]["meta"]["de"]["basis"] == "EBITDA not positive":
            s.append("EBITDA before exceptional items is not positive, so debt cannot be serviced from operations.")
        if "icr_peer" in ev.items:
            ev.use("icr_peer"); s.append(f"The selected peers' median coverage is {ev.fmt('icr_peer')}.")
    elif k == "negative_networth":
        ev.use("book_equity"); s.append(f"Net worth is negative at {ev.fmt('book_equity')} in {y}, so lenders have no equity cushion.")
        if i.get("icr") is not None:
            ev.use("icr"); s.append(f"Interest coverage before identified exceptional items is {ev.fmt('icr')}.")
    elif k == "distress":
        ev.use("z")
        est = i["meta"]["z"]["status"] == E
        ev.use("cut_z_distress")
        s.append(f"Altman Z″ is {i['z']:.2f}{' (estimated)' if est else ''} in {y}, inside the distress zone below 1.1.")
        if "z_peer" in ev.items:
            ev.use("z_peer"); s.append(f"The selected peers' median is {ev.items['z_peer']['value']:.2f}.")
        if est and res.get("z_check"):
            zc = res["z_check"]
            s.append(f"Because Z″ uses approximated balance-sheet lines, excluding it would give '{zc['action']}'"
                     + (", so the conclusion depends on this estimate." if zc["changes"] else "; the conclusion does not depend on it."))
            question_key = "z_estimated" if zc["changes"] else "distress"
    elif k == "inventory":
        ev.use("inv_days_before", "inv_days_now")
        s.append(f"Inventory days rose from {ev.fmt('inv_days_before')} to {ev.fmt('inv_days_now')} in {y}.")
        if "inv_days_peer_change" in ev.items:
            ev.use("inv_days_peer_change"); s.append(f"For {peers_txt} the median change was {ev.items['inv_days_peer_change']['value']:+.0f} days.")
    elif k == "unverified_oi":
        ev.use("other_income", "pbt")
        s.append(f"Other income of {ev.fmt('other_income')} supports {y} profit before tax of {ev.fmt('pbt')}, and this source "
                 "cannot show whether it recurs.")
    else:
        s.append(main["text"] + ".")
        if main["peer"]:
            s.append(main["peer"] + ".")
    scope = "This pattern is specific to the borrower." if main["scope"] == "Company-specific" else "The selected peers show a similar pattern, so part of this is sector-wide."
    s.append(scope)
    bits = [b for b in _healthy_bits(ev, i) if b[0] not in ev.used]
    if bits and k not in ("icr", "leverage", "core_losses"):
        ev.use(bits[0][0]); s.append("On the other side, " + bits[0][1] + ".")
    impl = {
        "exceptional": "Renewal should rest on earnings before the exceptional items, not on reported profit.",
        "receivables": "Renewal depends on whether the additional receivables are collectable.",
        "profit_cash": "Renewal depends on profit turning into cash in the coming quarters.",
        "icr": "Repayment capacity is thin, so the terms should reflect it.",
        "leverage": "Repayment depends on refinancing as much as on operating earnings.",
        "core_losses": "Repayment depends on outside funding until the business breaks even.",
        "negative_networth": "Repayment depends on outside support rather than the balance sheet.",
        "distress": "The balance sheet offers limited protection to lenders.",
        "inventory": "Renewal depends on the stock being saleable at book value.",
        "unverified_oi": "Renewal should not rely on this income until its nature is confirmed.",
    }.get(k, "")
    s.append((impl + " " if impl else "") + f"The proposed action is '{action}'.")
    q = {"receivables_sector": "If the longer collection cycle seen across the sector persists, how will the company fund "
                               "working capital, and what unused bank lines are available?",
         "z_estimated": "Please provide the schedule of current assets and current liabilities, so working capital can be "
                        "measured directly rather than estimated."}.get(question_key) or QUESTIONS.get(question_key, QUESTIONS.get(k))
    return _finish(ev, res, s, q, k)


def _finish(ev, res, sentences, question, driver):
    text = " ".join(sentences)
    words = len(text.split())
    if words < 70 and res["peer_median"] is not None and "score" not in ev.used:
        ev.use("score", "peer_median_score")
        sentences.insert(-1, f"The company scores {ev.fmt('score')} on CEWS against a median of {ev.fmt('peer_median_score')} for the selected peers.")
        text = " ".join(sentences)
    while len(text.split()) > 110 and len(sentences) > 3:
        sentences.pop(-2)
        text = " ".join(sentences)
    return {"headline": res["action"], "note": text, "question": question, "driver": driver,
            "evidence": [ev.items[k] for k in ev.used], "catalogue": ev.items,
            "source": "Rule-based note (verified)", "words": len(text.split())}


# ---------------------------------------------------------------- AI
SYSTEM_PROMPT = """You are a senior credit analyst at an Indian bank preparing a loan-renewal note.
You receive the proposed ACTION (decided by a rules engine; do not change it) and an EVIDENCE catalogue. Each evidence
item has an id, company, period, metric, value and unit.

Your job: choose the most relevant evidence, connect changes across the financial statements, compare the borrower with
the selected peers, and identify the single question that would resolve the main uncertainty.

Rules:
- Use only numbers from the EVIDENCE catalogue, quoted in the same unit and rounded as shown in "display"
  (money as ₹ ... cr, coverage as 2.1×, days as 85 days, changes as +12%).
- Every number you write must come from an evidence id you list in "evidence_ids".
- Name only the borrower or "the selected peers"; mention only the periods given.
- Describe causes as possibilities ("may be contributing"), never as facts or accusations.
- If the borrower is healthy, explain why routine monitoring is reasonable.
- Never argue for a different action than ACTION. Do not propose increasing the facility: a higher limit needs
  evidence of funding need and utilisation, which the data do not contain.
- Write changes with words, not double signs ("fell 22%", not "fell -22%"); give CEWS scores as whole numbers.
- The note must be 70-110 words: main change, peer comparison, one counter-signal if the evidence supports one,
  and the implication for renewal.

Return only JSON:
{"headline": "<the ACTION, verbatim>", "note": "...", "question": "<one question for the borrower>",
 "evidence_ids": ["..."], "claims": [{"evidence_id": "...", "direction": "up|down|flat"}]}"""


NUM = re.compile(r"(?<![A-Za-z0-9.,])[-+−]?\d[\d,]*(?:\.\d+)?")


def _numbers(text):
    out = []
    for m in NUM.finditer(text):
        raw = m.group().replace(",", "").replace("−", "-")
        tail = text[m.end():m.end() + 8].lower()
        if re.match(r"\s*(fy|q[1-4])", text[max(0, m.start() - 2):m.start()].lower()):
            continue
        out.append((float(raw), tail))
    return out


def validate(resp, res, cat):
    """Returns '' if the AI response is acceptable, otherwise the reason."""
    try:
        headline, note, q = resp["headline"], resp["note"], resp["question"]
        ids = resp.get("evidence_ids", [])
    except Exception:
        return "response not in the expected format"
    if res["action"].lower() not in headline.lower():
        return "headline does not state the proposed action"
    n = len(note.split())
    if not 60 <= n <= 125:
        return f"note length {n} words (expected 70-110)"
    bad_ids = [x for x in ids if x not in cat]
    if bad_ids:
        return f"unknown evidence ids {bad_ids}"
    cited = [cat[x] for x in ids]
    for c in resp.get("claims", []):
        it = cat.get(c.get("evidence_id"))
        if it and it.get("direction") and c.get("direction") and c["direction"] != it["direction"]:
            return f"direction for {it['metric']} contradicts the data"
    years = {c["period"] for c in cited} | {res["year"]}
    if res["prev"]:
        years.add(res["prev"]["year"])
    for fy in re.findall(r"FY\d{2}", note + " " + q):
        if fy not in years:
            return f"mentions period {fy} not in the evidence"
    known = set(res.get("all_names", [])) - {res["data"]["name"]} - set(res["peers"])
    for nm in known:
        if nm and nm.split()[0].lower() in (note + q).lower() and len(nm.split()[0]) > 3:
            return f"mentions a company outside the analysis ({nm})"
    for val, tail in _numbers(note + " " + q):
        ok = False
        for it in cited:
            v = it["value"]
            unit_ok = ((it["unit"] == "days" and "day" in tail) or (it["unit"] == "x" and tail[:1] in ("x", "×")) or
                       (it["unit"] == "%" and tail[:1] == "%") or (it["unit"] == "₹ cr" and ("cr" in tail)) or
                       it["unit"] in ("score", "index", "years") or not re.match(r"\s*(day|x|×|%|cr)", tail))
            if not unit_ok:
                continue
            for cand in (v, abs(v)):
                if abs(val - cand) <= max(0.051, abs(cand) * 0.006) or abs(val - round(cand)) < 0.5 and float(val).is_integer():
                    ok = True
        if not ok and abs(val) not in (0, 1, 2, 3, 12, 20, 24, 30, 100, 180) and not (1.0 <= abs(val) <= 3.0 and "x" in tail[:2]):
            return f"number {val:g} is not traceable to the cited evidence"
    # direction words next to key metrics (sentences about the borrower only, not about peers)
    for sent in re.split(r"(?<=[.!?])\s+", note):
        if re.search(r"peer", sent, re.I):
            continue
        if cat.get("rec_days_now", {}).get("direction") == "up" and \
                re.search(r"(collect|receivable)[^.]*\b(fell|decreas|shorter|improv)|(fell|decreas|shorter|improv)[^.]*\b(collect|receivable)", sent, re.I):
            return "describes collections as improving while receivable days rose"
        if cat.get("cfo_g", {}).get("direction") == "down" and \
                re.search(r"cash flow\s+(rose|increased|grew|improved)", sent, re.I):
            return "describes operating cash flow as rising while it fell"
    return ""


class AIError(RuntimeError):
    pass


GEMINI_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "headline": {"type": "STRING"}, "note": {"type": "STRING"}, "question": {"type": "STRING"},
        "evidence_ids": {"type": "ARRAY", "items": {"type": "STRING"}},
        "claims": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "evidence_id": {"type": "STRING"}, "direction": {"type": "STRING"}}}},
    },
    "required": ["headline", "note", "question", "evidence_ids"],
}


def parse_json_reply(txt):
    """Pull one JSON object out of a model reply (handles code fences and extra text)."""
    t = (txt or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except Exception:
        pass
    start = t.find("{")
    if start < 0:
        raise AIError(f"reply had no JSON (starts: {t[:40]!r})")
    depth, instr, esc = 0, False, False
    for k, ch in enumerate(t[start:], start):
        if instr:
            esc = (ch == "\\") and not esc
            if ch == '"' and not esc:
                instr = False
            continue
        if ch == '"':
            instr = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(t[start:k + 1])
    raise AIError("reply JSON was cut off before it finished")


def _gemini_call(api_key, model, prompt):
    """Google Gemini REST call (free tier available). Returns the reply text.
    Asks for schema-constrained JSON with light reasoning; falls back to simpler settings and other model names."""
    import requests
    base_cfg = {"temperature": 0.2, "maxOutputTokens": 8192, "responseMimeType": "application/json"}
    configs = [dict(base_cfg, responseSchema=GEMINI_SCHEMA, thinkingConfig={"thinkingLevel": "low"}),
               dict(base_cfg, responseSchema=GEMINI_SCHEMA),
               dict(base_cfg)]
    last = "no response"
    for m in dict.fromkeys([model, "gemini-flash-latest", "gemini-2.5-flash"]):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
        not_found = False
        for cfg in configs:
            body = {"systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": cfg}
            r = None
            for kw in ({"headers": {"x-goog-api-key": api_key}}, {"params": {"key": api_key}}):
                try:
                    r = requests.post(url, json=body, timeout=90, **kw)
                except Exception as e:
                    last = f"network error {type(e).__name__}"
                    r = None
                    continue
                if r.status_code not in (401, 403):
                    break
            if r is None:
                continue
            if r.status_code == 200:
                try:
                    cand = r.json()["candidates"][0]
                    parts = cand.get("content", {}).get("parts", [])
                    txt = "".join(x.get("text", "") for x in parts if not x.get("thought"))
                except Exception:
                    last = f"Gemini returned no candidates (model {m})"
                    continue
                if txt.strip():
                    try:
                        parse_json_reply(txt)
                        return txt
                    except Exception as e:
                        last = f"model {m}: {e} (finish {cand.get('finishReason', '?')})"
                        continue
                last = f"model {m}: empty reply (finish {cand.get('finishReason', '?')})"
                continue
            try:
                msg = r.json().get("error", {}).get("message", "")
            except Exception:
                msg = r.text[:120]
            last = f"Gemini HTTP {r.status_code} for model {m}: {msg.replace(api_key, '***')[:140]}"
            if r.status_code == 429:
                raise AIError("Gemini free-tier limit reached (HTTP 429)")
            if r.status_code == 404:
                not_found = True
                break
            if r.status_code in (401, 403):
                raise AIError(last)
        if not not_found and last.startswith("model"):
            continue
    raise AIError(last)


def ai_note(res, api_key=None, model="claude-haiku-5-5", client=None, provider="anthropic"):
    base = rule_note(res)
    cat = base["catalogue"]
    if not api_key and client is None:
        return {**base, "source": "Rule-based note (verified): AI not configured on this server", "ai_prompt": None}
    payload = {"ACTION": res["action"], "company": res["data"]["name"], "period": res["year"],
               "EVIDENCE": [{**v, "display": _display(v)} for v in cat.values()],
               "flags": [{"text": f["text"], "scope": f["scope"], "severity": f["severity"]} for f in res["flags"]],
               "draft_note_for_reference": base["note"]}
    prompt = json.dumps(payload, indent=1, default=str)
    try:
        if provider == "gemini" and client is None:
            txt = _gemini_call(api_key, model, prompt)
        else:
            if client is None:
                import anthropic
                client = anthropic.Anthropic(api_key=api_key)
            msg = client.messages.create(model=model, max_tokens=900, system=SYSTEM_PROMPT,
                                         messages=[{"role": "user", "content": prompt}])
            txt = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        resp = parse_json_reply(txt)
    except Exception as e:
        why = str(e) if isinstance(e, AIError) else f"{type(e).__name__}: {str(e)[:80]}"
        return {**base, "source": f"Rule-based note (verified): AI call failed ({why})", "ai_prompt": prompt}
    why = validate(resp, res, cat)
    if why:
        return {**base, "source": f"Rule-based note (verified): AI response rejected - {why}", "ai_prompt": prompt,
                "ai_rejected": resp}
    return {"headline": res["action"], "note": resp["note"].strip(), "question": resp["question"].strip(),
            "driver": base["driver"], "evidence": [cat[x] for x in resp.get("evidence_ids", []) if x in cat],
            "catalogue": cat, "source": f"AI model ({model}), validated against the calculations",
            "words": len(resp["note"].split()), "ai_prompt": prompt}


def _display(it):
    v, u = it["value"], it["unit"]
    if u == "days":
        return f"{v:.0f} days"
    if u == "x":
        return f"{v:.1f}×".replace("-", "−")
    if u == "%":
        return f"{v:+.0f}%" if it.get("direction") else f"{v:.0f}%"
    if u == "₹ cr":
        return _cr(v)
    if u == "score":
        return f"{v:.0f}"
    return f"{v:.2f}"


# ---------------------------------------------------------------- three-sentence decision summary
def _crore(v):
    return f"₹{abs(v):,.0f} crore"


def decision_summary(res, rule=None):
    """Action, strongest reason and next check, in three sentences. Python only; every figure comes from `res`."""
    rule = rule or rule_note(res)
    i, y = res["cur"]["ind"], res["year"]
    py = res["prev"]["year"] if res["prev"] else None
    out = []
    if res["action"] == "Additional information required":
        return [f"The {y} data cannot support a renewal decision: {res['action_note']}.",
                "The score is shown for reference only.",
                "Obtain the latest audited statements, including the notes on borrowings, interest and other income."]
    flags = [f for f in res["flags"] if f["severity"] in ("high", "medium")]
    own = [f for f in flags if f["scope"] == "Company-specific"]
    main = (own or flags or [None])[0]
    # 1. strongest reason
    if main is None:
        bits = []
        if i.get("cfo_g") is not None and i.get("cfo") is not None:
            bits.append(f"operating cash flow {'rose' if i['cfo_g'] >= 0 else 'fell'} {abs(i['cfo_g']) * 100:.0f}% to {_crore(i['cfo'])}")
        if i.get("debt_g") is not None:
            bits.append("borrowings were broadly unchanged" if abs(i["debt_g"]) < 0.005 else
                        f"borrowings {'fell' if i['debt_g'] < 0 else 'rose'} {abs(i['debt_g']) * 100:.0f}%")
        if i.get("icr") is not None:
            bits.append(f"adjusted interest cover was {i['icr']:.1f}×")
        elif i.get("cfo_pat") is not None:
            bits.append(f"three-year operating cash flow was {i['cfo_pat']:.1f}× profit")
        if bits:
            out.append(f"{y} " + (", ".join(bits[:-1]) + ", and " + bits[-1] if len(bits) > 1 else bits[0]) + ".")
        else:
            out.append(f"No warning thresholds were crossed in {y}.")
    else:
        same = "the selected peers do not show the same pattern" if main["scope"] == "Company-specific" \
            else "the selected peers show the same pattern, so it looks sector-wide"
        out.append(f"Main concern: {main['text']}; {same}.")
    # 2. what moved the score
    ch = res.get("change")
    if not ch:
        out.append("There is no comparable prior year, so the change in CEWS is not assessed.")
    elif abs(ch["total"]) < 0.5:
        out.append(f"CEWS was broadly unchanged from {py} ({res['cur']['score']:.0f}).")
    else:
        rows = sorted(ch["rows"], key=lambda r: -abs(r["change"]))
        top = rows[0]
        word = "improvement" if ch["total"] < 0 else "deterioration"
        lab = PILLAR_LABEL[top["pillar"]].split(" (")[0].lower().replace(" ", "-") if top["pillar"] == "earnings" else PILLAR_LABEL[top["pillar"]].split(" (")[0].lower()
        same_dir = (top["change"] < 0) == (ch["total"] < 0)
        if same_dir and abs(top["change"]) >= 0.8 * abs(ch["total"]):
            out.append(f"The {lab} pillar accounted for the {abs(ch['total']):.1f}-point {word} in CEWS.")
        elif same_dir:
            out.append(f"The {lab} pillar contributed most ({abs(top['change']):.1f} of the {abs(ch['total']):.1f}-point {word} in CEWS).")
        else:
            out.append(f"CEWS moved {abs(ch['total']):.1f} points ({word}); the largest single move was {lab} "
                       f"({top['change']:+.1f}).")
    # 3. next check
    when = "Before deciding" if res["band"] in ("High", "Critical") else "Before renewal"
    if res["action"] == "Renew; consider a higher limit only if need is shown" and main is None:
        what = "the improvement in cash generation" if (i.get("cfo_g") or 0) > 0 else "current performance"
        out.append(f"Before considering a higher limit, check current utilisation and whether {what} is sustainable.")
    elif main is None and res.get("position") == "worse" and res.get("gap") is not None:
        out.append(f"It scores {res['gap']:.0f} points above the selected peers' median, so before renewal ask the borrower: "
                   + rule["question"])
    elif main is None:
        out.append("Before renewal, confirm there have been no material changes since the year-end, such as new borrowing "
                   "or the loss of a large customer.")
    else:
        out.append(f"{when}, ask the borrower: " + rule["question"])
    return out
