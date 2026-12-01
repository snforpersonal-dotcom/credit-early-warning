"""
AI credit note. The engine decides (score, band, action); the AI only explains.

Workflow
1. facts(): build a compact JSON of the numbers already on screen.
2. The model gets SYSTEM_PROMPT + that JSON and must return JSON: note, drivers, questions.
3. verify(): every number in the AI text must match a number in the facts (rounding tolerance).
   Unverified numbers are listed on screen next to the note, so the analyst sees them.
4. If no API key, or the call fails, a rule-based note is shown instead and labelled as such.
"""
import json, re

MODEL = "claude-haiku-5-5"

SYSTEM_PROMPT = """You are a senior credit analyst at an Indian bank writing a renewal note for a corporate borrower.
You receive FACTS as JSON. They were calculated by a rules engine from published financial statements.

Rules:
- Use ONLY numbers that appear in FACTS. Do not compute new figures, estimate, or use outside knowledge about the company.
- Do not change the score, band or recommended action. Explain them.
- Say whether each main problem is company-specific or shared with peers, using the flag 'scope' field.
- Connect signals: for example, profit rising while operating cash flow falls and receivable days rise.
- Write 4-6 sentences, plain English, no bullet points, no hedging filler.
- Then give 3-5 specific questions the lender should ask the borrower, each tied to a flag.
- Then write "brief": a 5-7 sentence explanation of the recommended action for a busy credit analyst, in everyday
  words (say "taking 25 days longer to collect customer payments", not "DSO increased"). In order: the
  score (the action itself is shown beside the text, so do not repeat it first); the main problem with the company's number and the peers' number; whether peers show the same pattern;
  how the signals could connect, phrased as a possibility ("could help explain"), never as a fact or an accusation;
  one thing that is still healthy; what to check before renewal. A DRAFT_BRIEF built by rules is included: keep its
  facts, improve the wording, add nothing that is not in FACTS.

Return only JSON: {"note": "...", "questions": ["...", "..."], "brief": "..."}"""


def _r(x, d=2):
    return None if x is None else round(float(x), d)


def facts(res):
    cur = res["history"][-1]
    ind = cur["ind"]
    keys = ["z", "m", "cfo_pat", "accruals", "icr", "debt_ebitda", "rec_days", "inv_days"]
    peers = {p: {k: _r(v) for k, v in res["peer_now"][p].items() if k in keys} for p in res["peers"]}
    return {
        "company": res["company"], "year": cur["year"], "sector": res["sector"],
        "cews_score": _r(res["cews"], 1), "band": res["band"], "band_from_score_alone": res["band_score"],
        "override": res["override"], "recommended_action": res["action"],
        "peer_average_cews": res["peer_avg"], "peer_gap": res["gap"], "peer_position": res["position"],
        "previous_year_cews": _r(res["history"][-2]["cews"], 1) if len(res["history"]) > 1 else None,
        "pillar_risk_0_100": {k: _r(v, 1) for k, v in cur["pillars"].items()},
        "indicators": {k: _r(ind.get(k)) for k in keys},
        "growth": {k: _r(ind.get(k) * 100, 1) if ind.get(k) is not None else None
                   for k in ["rev_g", "pat_g", "cfo_g", "debt_g"]},
        "peers": peers,
        "flags": [{k: f[k] for k in ("severity", "text", "scope", "peer")} for f in res["flags"]],
    }


NUM = re.compile(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?")


def _all_numbers(obj, acc):
    if isinstance(obj, dict):
        for v in obj.values():
            _all_numbers(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            _all_numbers(v, acc)
    elif isinstance(obj, (int, float)) and obj is not None:
        acc.add(float(obj))
    elif isinstance(obj, str):
        for m in NUM.findall(obj):
            acc.add(float(m.replace(",", "")))
    return acc


def verify(text, fx):
    """Numbers in the AI text that do not match any number in FACTS (tolerance: rounding to 0 or 1 dp)."""
    known = _all_numbers(fx, set())
    known |= {abs(k) for k in known}
    bad = []
    for m in NUM.findall(text):
        v = abs(float(m.replace(",", "")))
        if v in (0, 1, 2, 3, 4, 5, 6, 12, 24, 180, 100):  # counts, months, scale ends
            continue
        if not any(abs(v - k) <= max(0.051, abs(k) * 0.005) or abs(v - round(k)) < 0.5 and v == round(v) for k in known):
            bad.append(m)
    return sorted(set(bad))


def ai_note(res, api_key=None, model=MODEL, name=None):
    """Returns dict(note, questions, brief, source, unverified, prompt)."""
    from brief import recommendation_brief
    draft = recommendation_brief(res, name)
    fx = facts(res)
    user_msg = "FACTS:\n" + json.dumps(fx, indent=1) + "\n\nDRAFT_BRIEF:\n" + draft["text"]
    fx_check = dict(fx, draft=draft["text"])
    if api_key:
        try:
            import anthropic
            client = anthropic.Anthropic(api_key=api_key)
            msg = client.messages.create(model=model, max_tokens=900, system=SYSTEM_PROMPT,
                                         messages=[{"role": "user", "content": user_msg}])
            txt = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
            txt = txt[txt.find("{"): txt.rfind("}") + 1]
            out = json.loads(txt)
            brief = out.get("brief") or draft["text"]
            body = out["note"] + " " + " ".join(out.get("questions", [])) + " " + brief
            return {"note": out["note"], "questions": out.get("questions", [])[:5], "brief": brief,
                    "checks": draft["checks"], "source": f"AI model ({model})",
                    "unverified": verify(body, fx_check), "prompt": user_msg}
        except Exception as e:
            return {"note": res["note"], "questions": res["questions"], "brief": draft["text"], "checks": draft["checks"],
                    "unverified": [], "prompt": user_msg,
                    "source": f"Rule-based fallback (AI call failed: {type(e).__name__})"}
    return {"note": res["note"], "questions": res["questions"], "brief": draft["text"], "checks": draft["checks"],
            "unverified": [], "prompt": user_msg, "source": "Rule-based note (no AI key configured)"}
