"""Excel calculation file built from the same result object the dashboard and the AI use.

Missing values are left blank and marked 'unavailable' in the status block; a reported zero is written as 0.
"""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

from engine import CONFIG, PILLARS, IND_LABEL, PILLAR_LABEL, stress

HEAD = Font(bold=True, color="FFFFFF")
FILL = PatternFill("solid", fgColor="06222E")
SUB = PatternFill("solid", fgColor="FDE6D3")
INPUTS = ["revenue", "cogs", "sga", "depreciation", "interest", "pbt", "pat", "cfo", "other_income", "exceptional", "ebit",
          "receivables", "inventory", "ppe", "investments", "cash", "current_assets", "current_liabilities", "total_assets",
          "total_debt", "total_liabilities", "book_equity", "retained_earnings"]
IND_ROWS = [("ebit_reported", "EBIT, reported (Rs cr)"), ("ebit_pre_exc", "EBIT before identified exceptional items (Rs cr)"),
            ("ebit_ex_oi", "EBIT excluding all other income, sensitivity (Rs cr)"), ("exceptional", "Identified exceptional items (Rs cr)"),
            ("icr_reported", "Interest coverage, reported (x)"), ("icr_pre_exc", "Interest coverage before exceptional items (x) [scored]"),
            ("icr_ex_oi", "Interest coverage excl. all other income (x)"), ("de_reported", "Debt/EBITDA, reported (x)"),
            ("de_pre_exc", "Debt/EBITDA before exceptional items (x) [scored]"), ("de_ex_oi", "Debt/EBITDA excl. all other income (x)"),
            ("z_x1", "Altman X1"), ("z_x2", "Altman X2"), ("z_x3", "Altman X3"), ("z_x4", "Altman X4"), ("z", "Altman Z″"),
            ("m_raw", "Beneish M (raw)"), ("m", "Beneish M (used; blank if not reliable)"), ("accruals", "Accruals / assets"),
            ("pat_cum3", "3-yr PAT (Rs cr)"), ("cfo_cum3", "3-yr CFO (Rs cr)"), ("cfo_pat", "CFO / PAT 3-yr (x)"),
            ("rec_days", "Receivable days"), ("inv_days", "Inventory days"), ("rec_days_chg", "Receivable days change"),
            ("inv_days_chg", "Inventory days change"), ("rev_g", "Revenue growth"), ("pat_g", "PAT growth"),
            ("cfo_g", "CFO growth"), ("debt_g", "Debt growth"), ("loss_years", "Loss years before exceptional (of 3)")]


def _hdr(ws, row, vals):
    for j, v in enumerate(vals, 1):
        c = ws.cell(row=row, column=j, value=v)
        c.font, c.fill, c.alignment = HEAD, FILL, Alignment(horizontal="center", wrap_text=True)


def _title(ws, text):
    ws.append([text]); ws.cell(row=ws.max_row, column=1).font = Font(bold=True, size=13)


def _widths(ws, first=34, rest=13, n=14):
    ws.column_dimensions["A"].width = first
    for j in range(2, n + 2):
        ws.column_dimensions[get_column_letter(j)].width = rest


def company_sheet(wb, title, d, hist):
    ws = wb.create_sheet(title[:28].replace("/", "-"))
    _title(ws, f"{d['name']} - inputs (Rs crore). Source: {d.get('source')}. Basis: {d.get('basis')}")
    _hdr(ws, 2, ["Input"] + d["years"] + [""] + ["Status " + y for y in d["years"]])
    for k in INPUTS:
        vals = d.get(k) or [None] * len(d["years"])
        sts = d.get("status", {}).get(k) or ["unavailable"] * len(d["years"])
        ws.append([k] + vals + [""] + sts)
    ws.append([])
    ws.append(["Definitions"]); ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    for k, v in (d.get("definitions") or {}).items():
        ws.append([k, v])
    ws.append([])
    r0 = ws.max_row + 1
    _hdr(ws, r0, ["Indicator / score"] + [h["year"] for h in hist])
    for k, lab in IND_ROWS:
        ws.append([lab] + [h["ind"].get(k) for h in hist])
    ws.append(["Indicator basis notes"] + ["; ".join(f"{m}: {v.get('basis')}" for m, v in h["ind"]["meta"].items()
                                                        if v.get("basis")) for h in hist])
    for k in ("DSRI", "GMI", "AQI", "SGI", "DEPI", "SGAI", "LVGI", "TATA"):
        ws.append([f"Beneish {k}"] + [(h["ind"]["beneish"] or {}).get("indices", {}).get(k, {}).get("value")
                                      if h["ind"].get("beneish") else None for h in hist])
        ws.append([f"  {k} status"] + [((h["ind"]["beneish"] or {}).get("indices", {}).get(k, {}).get("status", "")
                                        + " " + (h["ind"]["beneish"] or {}).get("indices", {}).get(k, {}).get("why", "")).strip()
                                       if h["ind"].get("beneish") else "" for h in hist])
    for k in ("z", "m", "accruals", "cfo_pat", "icr", "de", "rec", "inv"):
        ws.append([f"Risk sub-score: {IND_LABEL[k]}"] + [h["sub"].get(k) for h in hist])
    for p in PILLARS:
        ws.append([f"Pillar: {PILLAR_LABEL[p]}"] + [h["pillars"][p] for h in hist])
        ws.append([f"  effective weight"] + [h["eff_pillar_w"][p] for h in hist])
    for lab, key in (("Data coverage", "coverage"), ("Base CEWS (unpenalised)", "base"), ("Trend penalty", "penalty"),
                     ("CEWS (numerical)", "score"), ("Base band", "band_base")):
        ws.append([lab] + [h.get(key) for h in hist])
    ws.append(["Trend note"] + [h.get("penalty_note", "") for h in hist])
    _widths(ws, 46, 13, 2 * len(d["years"]) + 2)
    return ws


def build_excel(res, note=None, stress_cut=0.2):
    wb = Workbook()
    s = wb.active; s.title = "Summary"
    d, cur = res["data"], res["cur"]
    from engine import input_coverage
    from narrative import decision_brief, strengths, key_figures
    cov, brief = input_coverage(res), decision_brief(res)
    _title(s, "Credit Early-Warning Score (CEWS) - calculation file")
    rows = [("Company", d["name"]), ("Ticker", d.get("ticker") or "n/a"), ("Industry", d.get("industry")),
            ("Fiscal year", f"{res['year']} (year ended {d['fy_end'][-1] if d.get('fy_end') else 'n/a'})"),
            ("Reporting basis", d.get("basis")), ("Source", d.get("source")), ("Retrieved", d.get("retrieved_at") or "uploaded file"),
            ("Selected peers", ", ".join(res["peers"]) or "none"),
            ("Peers excluded", "; ".join(f"{p}: {w}" for p, w in res["ineligible_peers"]) or "none"),
            ("", ""),
            ("Base CEWS (unpenalised)", cur["base"]), ("Trend penalty", cur["penalty"]), ("Trend note", cur.get("penalty_note")),
            ("CEWS (numerical)", cur["score"]), ("Base band", res["band_base"]),
            ("Override", "; ".join(res["override"]) or "none"), ("Final band", res["band"]),
            ("Indicators assessed", f"{cov['n_assessed']} / {cov['n_ind']} ({cov['n_calculated']} calculated, {cov['n_fallback']} fallback, "
                                    f"{cov['n_not_assessed']} not assessed)"),
            ("Weighted data coverage", cur["coverage"]),
            ("Optional fields unavailable (no effect on score)", "; ".join(f"{k}: {cov['optional_why'][k]}" for k in cov["optional"]) or "none"),
            ("Peer match", "; ".join(f"{p}: {v}" for p, v in res.get("peer_levels", {}).items()) or "n/a"),
            ("Peer benchmark (median of selected peers)", res["peer_median"]), ("Gap to peer median", res["gap"]),
            ("Peer position", res["position"] or "not assessed (inadequate peers)"),
            ("Proposed action", res["action"]), ("Action note", res["action_note"] or ""),
            ("First-screen explanation", " ".join(brief["sentences"])), ("Question for the borrower (first screen)", brief["question"]["text"]),
            ("Strengths (counter-signals)", "; ".join(strengths(res)) or "none"),
            ("Key figures (Rs crore, change vs prior year)", "; ".join(
                f"{k['label']} {k['value']:,.0f}" + (f" ({k['chg'] * 100:+.0f}%)" if k['chg'] is not None else "")
                for k in key_figures(res) if k["value"] is not None)),
            ("Altman estimated: action without distress pillar", (res["z_check"] or {}).get("action", "n/a")),
            ]
    for r in rows:
        s.append(list(r))
    s.append([]); s.append(["Credit note"]); s.cell(row=s.max_row, column=1).font = Font(bold=True)
    if note:
        s.append(["Source", note["source"]]); s.append(["Headline", note["headline"]])
        s.append(["Note", note["note"]]); s.append(["Question for the borrower", note["question"]])
        s.append([]); _hdr(s, s.max_row + 1, ["Evidence id", "Company", "Period", "Metric", "Value", "Unit", "Status/basis"])
        for e in note["evidence"]:
            s.append([e["id"], e["company"], e["period"], e["metric"], e["value"], e["unit"], (e.get("status") or "") + " " + (e.get("basis") or "")])
    s.append([]); s.append(["Red flags"]); s.cell(row=s.max_row, column=1).font = Font(bold=True)
    _hdr(s, s.max_row + 1, ["Severity", "Flag", "Event group", "Peer scope", "Peer check", "Peers selected", "Peers assessed",
                            "Peers breaching", "Peers unavailable", "Breached by", "Peer median context"])
    for f in res["flags"]:
        pc = f["peer_check"]
        s.append([f["severity"], f["text"], f["event"], pc["scope"], pc["text"], pc["selected"], pc["assessed"], pc["breach"],
                  pc["unavailable"], ", ".join(pc["breached_by"]) or "none", f["peer"]])
    s.append([]); s.append(["Indicator assessment"]); s.cell(row=s.max_row, column=1).font = Font(bold=True)
    _hdr(s, s.max_row + 1, ["Indicator", "State", "Value", "Risk points (0-100)", "Reason / scoring treatment"])
    for k, v in cov["states"].items():
        s.append([v["label"], v["state"], v["value"], v["risk"], v["why"] or ""])
    s.append([]); s.append(["Parameters"]); s.cell(row=s.max_row, column=1).font = Font(bold=True)
    for k, v in res["weights"].items():
        s.append([f"weight {k}", v])
    for k in ("z", "m", "accruals", "cfo_pat", "icr", "de"):
        s.append([f"{k} safe / danger", f"{CONFIG[k][0]} / {CONFIG[k][1]}"])
    s.column_dimensions["A"].width = 44; s.column_dimensions["B"].width = 90
    for row in s.iter_rows(min_row=1, max_row=s.max_row, max_col=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")

    # score change
    ch = res.get("change")
    w = wb.create_sheet("Score change")
    _title(w, "Why did the score change?")
    if ch:
        _hdr(w, 2, ["Pillar", f"Weight {ch['prev_year']}", f"Pillar score {ch['prev_year']}", f"Contribution {ch['prev_year']}",
                    f"Weight {ch['cur_year']}", f"Pillar score {ch['cur_year']}", f"Contribution {ch['cur_year']}", "Change (points)",
                    "Effective weight changed"])
        for r in ch["rows"]:
            w.append([PILLAR_LABEL[r["pillar"]], r["prev_w"], r["prev_score"], r["prev"], r["cur_w"], r["cur_score"], r["cur"],
                      r["change"], "yes" if r["weight_changed"] else ""])
        w.append(["Trend penalty change", "", "", "", "", "", "", ch["penalty_change"]])
        w.append(["Cap at 100", "", "", "", "", "", "", ch["cap_effect"]])
        w.append(["Total change in CEWS", "", "", "", "", "", "", ch["total"]])
        w.append(["Data availability changed", "yes" if ch["availability_changed"] else "no"])
    else:
        w.append(["No comparable prior year."])
    _widths(w, 28, 16, 9)

    # peers
    p = wb.create_sheet("Peers")
    _title(p, "Selected peers, benchmark and leave-one-out test")
    _hdr(p, 2, ["Peer", "Why selected", "FY end", "Basis", "CEWS", "Included"])
    for name in res["peers"]:
        pd_ = res["_peer_data"][name] if "_peer_data" in res else {}
        p.append([name, res.get("peer_reasons", {}).get(name, ""), (pd_.get("fy_end") or [""])[-1], pd_.get("basis", ""),
                  res["peer_scores"].get(name), "yes"])
    for name, why in res["ineligible_peers"]:
        p.append([name, why, "", "", "", "no"])
    p.append(["Median of selected peers", "", "", "", res["peer_median"]])
    p.append([]); _hdr(p, p.max_row + 1, ["Peer removed", "Proposed action", "Peer median", "Gap", "Stable"])
    for l in res.get("loo", []):
        p.append([l["dropped"], l["action"], l["median"], l["gap"], "yes" if l["stable"] else "no"])
    _widths(p, 34, 22, 6)

    # stress
    t = wb.create_sheet("Stress test")
    _title(t, "What if operating earnings fall? (interest held fixed; historical figures unchanged)")
    _hdr(t, 2, ["EBIT fall", "EBIT before exceptional (Rs cr)", "Stressed EBIT", "Interest (Rs cr)", "Coverage (x)",
                "Stressed coverage (x)", "Debt/EBITDA (x)", "Stressed Debt/EBITDA (x)", "Thresholds crossed"])
    for cut in (0, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30):
        st = stress(res, cut)
        if st:
            t.append([cut, st["ebit"], st["ebit_s"], st["interest"], st["icr"], st["icr_s"], st["de"], st["de_s"], ", ".join(st["crossed"])])
    t.append(["Revised CEWS is not shown: a lower EBIT would also change profit after tax, which depends on tax effects the data do not provide."])
    _widths(t, 14, 18, 9)

    company_sheet(wb, d["name"], d, res["history"])
    for name in res["peers"]:
        company_sheet(wb, name, res["_peer_data"][name], res["peer_history"][name])
    # live-formula workings: Parameters, one calculation sheet per company, Decision
    try:
        from excel_formulas import add_formula_sheets
        add_formula_sheets(wb, res)
        wb.calculation.fullCalcOnLoad = True       # Excel / Google Sheets recalculate every formula when the file opens
        order = ["Summary", "Decision", "Parameters"] + [w.title for w in wb.worksheets if w.title.startswith("Calc")]
        wb._sheets = [wb[t] for t in order] + [w for w in wb.worksheets if w.title not in order]
        s.insert_rows(2)
        s["A2"] = "How to verify"
        s["B2"] = ("Open 'Decision', then the 'Calc' sheets: every ratio, sub-score, pillar, weight, CEWS, peer median and "
                   "action there is a live Excel formula over the blue inputs and the 'Parameters' sheet, with the app's "
                   "value and an OK/DIFF check beside it.")
        s["A2"].font = Font(bold=True)
    except Exception as e:                  # never block the download
        s.append(["Formula sheets could not be built", f"{type(e).__name__}: {e}"])
    buf = BytesIO(); wb.save(buf)
    return buf.getvalue()
