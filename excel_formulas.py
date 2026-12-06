"""Formula-based calculation sheets for the Excel download.

Every ratio, risk sub-score, pillar, weight, CEWS, band, peer median and action is written as a live Excel formula
that references the raw inputs (blue) and the Parameters sheet, so a reviewer can click any cell and see how it is
calculated, change an input and watch it recalculate. Each sheet also shows the app's own value next to the
Excel result with a difference check. Three items are rule outcomes carried over as inputs and labelled as such:
the Beneish indices (with their neutral substitutions), the trend penalty (needs the prior-year scoring) and any
override band (needs the red-flag event rules)."""
import re
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.comments import Comment
from engine import CONFIG, PILLARS, IND_LABEL, PILLAR_LABEL, DECISION, INSUFFICIENT, E, U

ARIAL = "Arial"
BLUE = Font(name=ARIAL, color="0000FF")
BLACK = Font(name=ARIAL, color="000000")
GREEN = Font(name=ARIAL, color="008000")
BOLD = Font(name=ARIAL, bold=True)
HEAD = Font(name=ARIAL, bold=True, color="FFFFFF")
HFILL = PatternFill("solid", start_color="5A2A08")
SFILL = PatternFill("solid", start_color="F3E3D3")
KEYFILL = PatternFill("solid", start_color="FFFF00")

INPUTS = [("revenue", "Revenue"), ("cogs", "Cost of goods sold"), ("pbt", "Profit before tax"), ("interest", "Interest expense"),
          ("depreciation", "Depreciation"), ("ebit", "EBIT reported (PBT + interest)"), ("other_income", "Other income"),
          ("exceptional", "Identified exceptional items (gain +)"), ("pat", "Profit after tax"), ("cfo", "Operating cash flow"),
          ("receivables", "Trade receivables"), ("inventory", "Inventory"), ("current_assets", "Current assets"),
          ("current_liabilities", "Current liabilities"), ("retained_earnings", "Retained earnings / reserves"),
          ("total_assets", "Total assets"), ("total_debt", "Total borrowings"), ("total_liabilities", "Total liabilities"),
          ("book_equity", "Book equity (net worth)")]


# ---------------------------------------------------------------- parameters
def parameters_sheet(wb, res):
    ws = wb.create_sheet("Parameters")
    ws["A1"] = "Model parameters (blue = editable inputs; every calculation sheet references these cells)"
    ws["A1"].font = BOLD
    P = {}
    rows = [("w_distress", "Weight: distress (Altman Z″)", res["weights"]["distress"], "CEWS design weight"),
            ("w_earnings", "Weight: earnings quality", res["weights"]["earnings"], "CEWS design weight"),
            ("w_debt", "Weight: debt servicing", res["weights"]["debt"], "CEWS design weight"),
            ("w_wc", "Weight: working capital", res["weights"]["wc"], "CEWS design weight"),
            ("z_safe", "Altman Z″ safe (0 risk at or above)", CONFIG["z"][0], "Altman (1995) Z″ safe zone"),
            ("z_danger", "Altman Z″ danger (100 risk at or below)", CONFIG["z"][1], "Altman (1995) Z″ distress zone"),
            ("z_a", "Z″ coefficient X1", 6.56, "Altman (1995)"), ("z_b", "Z″ coefficient X2", 3.26, "Altman (1995)"),
            ("z_c", "Z″ coefficient X3", 6.72, "Altman (1995)"), ("z_d", "Z″ coefficient X4", 1.05, "Altman (1995)"),
            ("m_safe", "Beneish M safe", CONFIG["m"][0], "Beneish (1999) -2.22 cut-off"),
            ("m_danger", "Beneish M danger", CONFIG["m"][1], "Beneish (1999) -1.78 cut-off"),
            ("acc_safe", "Accruals/assets safe", CONFIG["accruals"][0], "Sloan (1996) accrual anomaly"),
            ("acc_danger", "Accruals/assets danger", CONFIG["accruals"][1], "Sloan (1996) accrual anomaly"),
            ("cp_safe", "CFO/PAT (3-yr) safe", CONFIG["cfo_pat"][0], "cash conversion of profit"),
            ("cp_danger", "CFO/PAT (3-yr) danger", CONFIG["cfo_pat"][1], "cash conversion of profit"),
            ("near_zero", "3-yr PAT below this share of 3-yr revenue: CFO/PAT not meaningful", CONFIG["near_zero_pat"], "model guard"),
            ("icr_safe", "Interest coverage safe", CONFIG["icr"][0], "common lending covenant"),
            ("icr_danger", "Interest coverage danger", CONFIG["icr"][1], "common lending covenant"),
            ("de_safe", "Debt/EBITDA safe", CONFIG["de"][0], "common lending covenant"),
            ("de_danger", "Debt/EBITDA danger", CONFIG["de"][1], "common lending covenant"),
            ("wc_level", "Days below this level score 0", CONFIG["wc_min_days_level"], "model guard"),
            ("wc_mult", "Days at this multiple of peer median score 100", CONFIG["wc_peer_danger_mult"], "model design"),
            ("wc_jump", "Rise in days that scores 100", CONFIG["wc_jump_danger"], "model design"),
            ("wc_min_change", "Minimum change in days to count as material", CONFIG["wc_min_days_change"], "model guard"),
            ("band_low", "Low band below", CONFIG["bands"][0][0], "CEWS bands"),
            ("band_mod", "Moderate band below", CONFIG["bands"][1][0], "CEWS bands"),
            ("band_high", "High band below", CONFIG["bands"][2][0], "CEWS bands"),
            ("peer_gap", "Peer gap that counts as better / worse (points)", CONFIG["peer_gap"], "model design"),
            ("min_peers", "Minimum peers with a score for a peer comparison", CONFIG["min_peers"], "model design")]
    ws.append([])
    ws.append(["Key", "Parameter", "Value", "Source / note"])
    for c in ws[3]:
        c.font, c.fill = HEAD, HFILL
    for key, lab, val, src in rows:
        ws.append([key, lab, val, src])
        r = ws.max_row
        ws.cell(r, 3).font = BLUE
        P[key] = f"Parameters!$C${r}"
    # decision matrix
    ws.append([])
    ws.append(["Decision matrix", "Final band", "better", "inline", "worse"])
    for c in ws[ws.max_row]:
        c.font, c.fill = HEAD, HFILL
    top = ws.max_row + 1
    for b in ("Low", "Moderate", "High", "Critical"):
        ws.append(["", b, DECISION[(b, "better")], DECISION[(b, "inline")], DECISION[(b, "worse")]])
    P["dm_bands"] = f"Parameters!$B${top}:$B${top + 3}"
    P["dm_pos"] = f"Parameters!$C${top - 1}:$E${top - 1}"
    P["dm_body"] = f"Parameters!$C${top}:$E${top + 3}"
    for col, w in zip("ABCDE", (16, 58, 34, 34, 34)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows():
        for c in row:
            if c.column != 3 and not c.font.bold:
                c.font = Font(name=ARIAL)
    return P


def _scale(x, s, d):
    return f"MAX(0,MIN(1,({x}-{s})/({d}-{s})))*100"


def _sheet_name(n, name):
    clean = re.sub(r"[^A-Za-z0-9]", "", str(name))[:22]
    return f"Calc{n}_{clean}"


# ---------------------------------------------------------------- one company
def company_calc(wb, n, key, d, entry, year, comp_sheets, P, is_borrower):
    """entry: the app's scoring of this company for `year` (ind, sub, pillars, eff weights, base, penalty, score...)."""
    ws = wb.create_sheet(_sheet_name(n, d.get("name") or key))
    yi = d["years"].index(year)
    cols = {"B": yi - 2, "C": yi - 1, "D": yi}
    ws["A1"] = f"{d.get('name') or key} - calculation of CEWS for {year} ({'borrower' if is_borrower else 'peer'})"
    ws["A1"].font = BOLD
    ws["A2"] = (f"Rs crore. Source: {d.get('source')}. Basis: {d.get('basis')}. Blue = input from the source data; "
                "black = Excel formula; green = link to another sheet; column F = value calculated by the app; G = check.")
    ws["A2"].font = Font(name=ARIAL, italic=True, size=9)
    hdr = ["Line", *(d["years"][j] if j >= 0 else "n/a" for j in cols.values()), f"Status {year}", "App value", "Check"]
    ws.append(hdr)
    for c in ws[3]:
        c.font, c.fill = HEAD, HFILL
    R = {}

    def put(label, b=None, c=None, dval=None, status="", app=None, note=None, fmt=None, font=None):
        ws.append([label, b, c, dval, status, app, None])
        r = ws.max_row
        for col in "BCD":
            cell = ws[f"{col}{r}"]
            v = cell.value
            cell.font = font or (BLACK if isinstance(v, str) and v.startswith("=") else BLUE)
            if fmt:
                cell.number_format = fmt
        if app is not None and isinstance(dval, str) and dval.startswith("="):
            ws[f"F{r}"].number_format = fmt or "0.000"
            if isinstance(app, (int, float)):
                ws[f"G{r}"] = f'=IF(ISNUMBER(D{r}),IF(ABS(D{r}-F{r})<0.01,"OK","DIFF"),IF(D{r}=F{r},"OK","DIFF"))'
            else:
                ws[f"G{r}"] = f'=IF(D{r}=F{r},"OK","DIFF")'
        if note:
            ws[f"H{r}"] = note
            ws[f"H{r}"].font = Font(name=ARIAL, size=9, color="555555")
        return r

    def section(t):
        ws.append([t]); r = ws.max_row
        for col in "ABCDEFGH":
            ws[f"{col}{r}"].fill = SFILL
        ws[f"A{r}"].font = BOLD

    # ---- inputs
    section("1. Inputs from the source data")
    for k, lab in INPUTS:
        vals = d.get(k) or []
        sts = d.get("status", {}).get(k) or []
        row = [vals[j] if (0 <= j < len(vals)) else None for j in cols.values()]
        R[k] = put(lab, *row, status=(sts[yi] if yi < len(sts) else ""), fmt="#,##0;(#,##0);0")
        if is_borrower and k in ("ebit", "exceptional", "current_assets", "current_liabilities", "retained_earnings"):
            st_ = sts[yi] if yi < len(sts) else ""
            if st_ in (E, "derived"):
                ws[f"D{R[k]}"].comment = Comment(f"{st_}: " + (d.get("definitions") or {}).get(k, "see Data quality"), "CEWS")
    D_ = lambda k: f"D{R[k]}"
    C_ = lambda k: f"C{R[k]}"
    B_ = lambda k: f"B{R[k]}"
    i, sub = entry["ind"], entry["sub"]

    # ---- debt servicing
    section("2. Earnings measures and debt servicing")
    R["ebitpre"] = put("EBIT before identified exceptional items", dval=f'=IF({D_("ebit")}="","",IF({D_("exceptional")}="",{D_("ebit")},{D_("ebit")}-{D_("exceptional")}))',
                       app=i["ebit_pre_exc"], fmt="#,##0;(#,##0);0", note="EBIT reported minus identified exceptional items")
    R["icr"] = put("Interest coverage (x)", dval=f'=IF(OR({D_("interest")}="",D{R["ebitpre"]}=""),"n/a",IF({D_("interest")}=0,"n/a",D{R["ebitpre"]}/{D_("interest")}))',
                   app=i["icr"] if i["icr"] is not None else "n/a", fmt="0.00", note="EBIT before exceptional items / interest")
    R["ebitda"] = put("EBITDA before exceptional items", dval=f'=IF(OR(D{R["ebitpre"]}="",{D_("depreciation")}=""),"",D{R["ebitpre"]}+{D_("depreciation")})',
                      app=i.get("ebitda_pre_exc"), fmt="#,##0;(#,##0);0")
    R["de"] = put("Debt / EBITDA (x)", dval=f'=IF(OR({D_("total_debt")}="",D{R["ebitda"]}=""),"n/a",IF({D_("total_debt")}=0,0,IF(D{R["ebitda"]}<=0,"n/a",{D_("total_debt")}/D{R["ebitda"]})))',
                  app=i["de"] if i["de"] is not None else "n/a", fmt="0.00", note="borrowings / EBITDA; n/a when EBITDA is not positive")

    # ---- Altman
    section("3. Altman Z″ (distress)")
    need = ",".join(f'{D_(k)}=""' for k in ("current_assets", "current_liabilities", "retained_earnings", "ebit", "book_equity",
                                             "total_liabilities", "total_assets"))
    R["zok"] = put("Inputs complete (1 = yes)", dval=f'=IF(OR({need}),0,IF(OR({D_("total_assets")}<=0,{D_("total_liabilities")}=0),0,1))', fmt="0")
    zok = f"D{R['zok']}"
    R["x1"] = put("X1 = (current assets - current liabilities) / total assets",
                  dval=f'=IF({zok}=1,({D_("current_assets")}-{D_("current_liabilities")})/{D_("total_assets")},"n/a")', app=i.get("z_x1"), fmt="0.000")
    R["x2"] = put("X2 = retained earnings / total assets", dval=f'=IF({zok}=1,{D_("retained_earnings")}/{D_("total_assets")},"n/a")', app=i.get("z_x2"), fmt="0.000")
    R["x3"] = put("X3 = EBIT reported / total assets", dval=f'=IF({zok}=1,{D_("ebit")}/{D_("total_assets")},"n/a")', app=i.get("z_x3"), fmt="0.000")
    R["x4"] = put("X4 = book equity / total liabilities", dval=f'=IF({zok}=1,{D_("book_equity")}/{D_("total_liabilities")},"n/a")', app=i.get("z_x4"), fmt="0.000")
    R["z"] = put("Altman Z″ = a·X1 + b·X2 + c·X3 + d·X4",
                 dval=f'=IF({zok}=1,{P["z_a"]}*D{R["x1"]}+{P["z_b"]}*D{R["x2"]}+{P["z_c"]}*D{R["x3"]}+{P["z_d"]}*D{R["x4"]},"n/a")',
                 status=i["meta"]["z"]["status"], app=i["z"] if i["z"] is not None else "n/a", fmt="0.00",
                 note="Estimated when current assets, current liabilities or retained earnings are approximated (see status)")

    # ---- earnings quality
    section("4. Earnings quality")
    R["acc"] = put("Accruals / assets = (PAT - CFO) / total assets",
                   dval=f'=IF(OR({D_("pat")}="",{D_("cfo")}="",{D_("total_assets")}=""),"n/a",IF({D_("total_assets")}>0,({D_("pat")}-{D_("cfo")})/{D_("total_assets")},"n/a"))',
                   app=i["accruals"] if i["accruals"] is not None else "n/a", fmt="0.000")
    start = "B" if yi >= 2 else ("C" if yi >= 1 else "D")
    rng = lambda k: f"{start}{R[k]}:D{R[k]}"
    R["cpat"] = put("3-year cumulative PAT", dval=f'=IF(COUNTBLANK({rng("pat")})>0,"",SUM({rng("pat")}))', app=i.get("pat_cum3"), fmt="#,##0;(#,##0);0")
    R["ccfo"] = put("3-year cumulative CFO", dval=f'=IF(COUNTBLANK({rng("cfo")})>0,"",SUM({rng("cfo")}))', app=i.get("cfo_cum3"), fmt="#,##0;(#,##0);0")
    R["crev"] = put("3-year cumulative revenue", dval=f'=SUM({rng("revenue")})', fmt="#,##0;(#,##0);0")
    cp, cc, cr_ = f"D{R['cpat']}", f"D{R['ccfo']}", f"D{R['crev']}"
    R["cfo_pat"] = put("CFO / PAT (3-year)", dval=f'=IF(OR({cp}="",{cc}=""),"n/a",IF(OR({cp}<=0,AND({cr_}>0,{cp}<{P["near_zero"]}*{cr_})),"n/a",{cc}/{cp}))',
                       app=i["cfo_pat"] if i["cfo_pat"] is not None else "n/a", fmt="0.00",
                       note="n/a when 3-year profit is negative or near zero; then the cash-flow sign rule scores it")
    R["guard"] = put("CFO/PAT fallback rule applies (1 = yes)", dval=f'=IF(AND({cp}<>"",{cc}<>"",D{R["cfo_pat"]}="n/a"),1,0)', fmt="0")
    b = i.get("beneish") or {"indices": {}, "reliable": False, "reason": "needs the prior year"}
    for k in ("DSRI", "GMI", "AQI", "SGI", "DEPI", "SGAI", "LVGI", "TATA"):
        ix = b["indices"].get(k, {})
        R["b_" + k] = put(f"Beneish {k}", dval=ix.get("value"), status=ix.get("status", ""), fmt="0.000",
                          note=ix.get("why") or "computed by the app from the inputs (index definitions: Beneish 1999)")
    br = f"D{R['b_DSRI']}:D{R['b_TATA']}"
    g = lambda k: f"D{R['b_' + k]}"
    R["mraw"] = put("Beneish M = -4.84 + 0.92·DSRI + 0.528·GMI + 0.404·AQI + 0.892·SGI + 0.115·DEPI - 0.172·SGAI + 4.679·TATA - 0.327·LVGI",
                    dval=f'=IF(COUNTBLANK({br})>0,"n/a",-4.84+0.92*{g("DSRI")}+0.528*{g("GMI")}+0.404*{g("AQI")}+0.892*{g("SGI")}+0.115*{g("DEPI")}-0.172*{g("SGAI")}+4.679*{g("TATA")}-0.327*{g("LVGI")})',
                    app=i.get("m_raw") if i.get("m_raw") is not None else "n/a", fmt="0.00")
    R["mrel"] = put("M-score reliable (yes / no)", dval="yes" if b.get("reliable") else "no",
                    note=("" if b.get("reliable") else f"not reliable: {b.get('reason')}; excluded and weights rescaled"))
    R["m"] = put("Beneish M used in scoring", dval=f'=IF(D{R["mrel"]}="yes",D{R["mraw"]},"n/a")', app=i["m"] if i["m"] is not None else "n/a", fmt="0.00")

    # ---- working capital
    section("5. Working capital (days)")
    for k, num, den, lab in (("rec", "receivables", "revenue", "Receivable days"), ("inv", "inventory", "cogs", "Inventory days")):
        rows = {}
        for col, pcol in (("C", "B"), ("D", "C")):
            n_, p_, de_ = f"{col}{R[num]}", f"{pcol}{R[num]}", f"{col}{R[den]}"
            rows[col] = (f'=IF(OR({n_}="",{de_}=""),"n/a",IF({de_}<=0,"n/a",IF({p_}<>"",({n_}+{p_})/2/{de_}*365,{n_}/{de_}*365)))',
                         f'=IF(OR({n_}="",{de_}=""),"",IF({p_}<>"","average","closing"))',
                         f'=IF(OR({n_}="",{de_}=""),"n/a",IF({de_}<=0,"n/a",{n_}/{de_}*365))')
        R[k + "_days"] = put(f"{lab} (average balances; closing if no prior balance)", c=rows["C"][0], dval=rows["D"][0],
                             app=i[f"{k}_days"] if i[f"{k}_days"] is not None else "n/a", fmt="0.0", font=BLACK)
        R[k + "_basis"] = put(f"{lab} basis", c=rows["C"][1], dval=rows["D"][1], font=BLACK)
        R[k + "_close"] = put(f"{lab} on closing balances", c=rows["C"][2], dval=rows["D"][2], fmt="0.0", font=BLACK)
        dd, dc, bd, bc, cd, cc2 = (f"D{R[k + '_days']}", f"C{R[k + '_days']}", f"D{R[k + '_basis']}", f"C{R[k + '_basis']}",
                                   f"D{R[k + '_close']}", f"C{R[k + '_close']}")
        R[k + "_cmp"] = put(f"{lab}: this year, like-for-like", dval=f'=IF(OR({dd}="n/a",{dc}="n/a"),"n/a",IF({dc}<=0,"n/a",IF({bd}={bc},{dd},{cd})))', fmt="0.0")
        R[k + "_prev"] = put(f"{lab}: prior year, like-for-like", dval=f'=IF(OR({dd}="n/a",{dc}="n/a"),"n/a",IF({dc}<=0,"n/a",IF({bd}={bc},{dc},{cc2})))',
                             app=i[f"{k}_days_prev"] if i[f"{k}_days_prev"] is not None else "n/a", fmt="0.0")
        cm, pv = f"D{R[k + '_cmp']}", f"D{R[k + '_prev']}"
        R[k + "_chg"] = put(f"{lab}: change", dval=f'=IF(OR({cm}="n/a",{pv}="n/a"),"n/a",IF({pv}=0,"n/a",{cm}/{pv}-1))',
                            app=i[f"{k}_days_chg"] if i[f"{k}_days_chg"] is not None else "n/a", fmt="0.0%")
        refs = ",".join(f"'{sh}'!D{{{k}_days}}" for sh in comp_sheets) if comp_sheets else ""
        R[k + "_pmed_refs"] = refs
        R[k + "_pmed"] = put(f"{lab}: median of comparison companies", dval="", fmt="0.0", font=GREEN,
                             note="comparison companies: " + (", ".join(comp_sheets) or "none"))
    # ---- risk sub-scores
    section("6. Risk sub-scores (0 = no risk points, 100 = maximum)")
    z_, m_, a_ = f"D{R['z']}", f"D{R['m']}", f"D{R['acc']}"
    R["s_z"] = put("Altman Z″", dval=f'=IF({z_}="n/a","",{_scale(z_, P["z_safe"], P["z_danger"])})', app=sub.get("z"), fmt="0.0")
    R["s_m"] = put("Beneish M", dval=f'=IF({m_}="n/a","",{_scale(m_, P["m_safe"], P["m_danger"])})', app=sub.get("m"), fmt="0.0")
    R["s_acc"] = put("Accruals / assets", dval=f'=IF({a_}="n/a","",{_scale(a_, P["acc_safe"], P["acc_danger"])})', app=sub.get("accruals"), fmt="0.0")
    cpv = f"D{R['cfo_pat']}"
    R["s_cp"] = put("CFO / PAT (3-yr)", dval=f'=IF({cpv}<>"n/a",{_scale(cpv, P["cp_safe"], P["cp_danger"])},IF(D{R["guard"]}=1,IF({cc}>0,50,100),""))',
                    app=sub.get("cfo_pat"), fmt="0.0", note="fallback: 50 if 3-year CFO positive, else 100")
    icv, intr, ebp = f"D{R['icr']}", D_("interest"), f"D{R['ebitpre']}"
    R["s_icr"] = put("Interest coverage", dval=f'=IF({icv}<>"n/a",{_scale(icv, P["icr_safe"], P["icr_danger"])},IF(AND({intr}<>"",{ebp}<>""),IF({intr}=0,0,""),""))',
                     app=sub.get("icr"), fmt="0.0", note="fallback: 0 when no interest expense is reported")
    dev, debt, ebd = f"D{R['de']}", D_("total_debt"), f"D{R['ebitda']}"
    R["s_de"] = put("Debt / EBITDA", dval=f'=IF({dev}<>"n/a",{_scale(dev, P["de_safe"], P["de_danger"])},IF(AND({debt}<>"",{ebd}<>""),IF({ebd}<=0,100,""),""))',
                    app=sub.get("de"), fmt="0.0", note="fallback: 100 when EBITDA before exceptional items is not positive")
    for k, lab in (("rec", "Receivable days"), ("inv", "Inventory days")):
        dd, pm, ch, pv = f"D{R[k + '_days']}", f"D{R[k + '_pmed']}", f"D{R[k + '_chg']}", f"D{R[k + '_prev']}"
        peer_part = f'IF(ISNUMBER({pm}),IF({pm}>0,{_scale(dd, pm, pm + "*" + P["wc_mult"])},0),0)'
        jump_part = f'IF(AND(ISNUMBER({ch}),ISNUMBER({pv})),IF(ABS({dd}-{pv})>={P["wc_min_change"]},{_scale(ch, "0", P["wc_jump"])},0),0)'
        R["s_" + k] = put(lab, dval=f'=IF({dd}="n/a","",IF({dd}<{P["wc_level"]},0,MAX({peer_part},{jump_part})))', app=sub.get(k), fmt="0.0",
                          note="max of: days vs peer median (100 at 1.5x) and the rise in days (100 at +30%, if material)")
    # ---- pillars and CEWS
    section("7. Pillars, effective weights and CEWS")
    prow = {}
    for p, ks in (("distress", ["s_z"]), ("earnings", ["s_m", "s_acc", "s_cp"]), ("debt", ["s_icr", "s_de"]), ("wc", ["s_rec", "s_inv"])):
        refs = ",".join(f"D{R[k]}" for k in ks)
        prow[p] = put(f"Pillar: {PILLAR_LABEL[p]} (average of available sub-scores)", dval=f'=IFERROR(AVERAGE({refs}),"")',
                      app=entry["pillars"][p] if entry["pillars"][p] is not None else "", fmt="0.0")
    avail = "+".join(f'IF(D{prow[p]}<>"",{P["w_" + p]},0)' for p in prow)
    wrow = {}
    for p in prow:
        wrow[p] = put(f"Effective weight: {PILLAR_LABEL[p]}", dval=f'=IF(D{prow[p]}="",0,{P["w_" + p]}/({avail}))',
                      app=entry["eff_pillar_w"][p], fmt="0.0%", note="base weight rescaled over the pillars that could be scored")
    R["base"] = put("Base CEWS = sum of pillar × effective weight",
                    dval="=" + "+".join(f'IF(D{prow[p]}="",0,D{prow[p]}*D{wrow[p]})' for p in prow), app=entry["base"], fmt="0.0")
    R["pen"] = put("Trend penalty (rule outcome from the app)", dval=entry.get("penalty") or 0, app=None, fmt="0",
                   note=entry.get("penalty_note") or "no penalty: prior year not comparable or rise below the trigger")
    R["score"] = put("CEWS = MIN(100, base + penalty)", dval=f'=MIN(100,D{R["base"]}+D{R["pen"]})', app=entry["score"], fmt="0.0")
    ws[f"D{R['score']}"].fill = KEYFILL
    s_ = f"D{R['score']}"
    R["band"] = put("Band from score", dval=f'=IF({s_}<{P["band_low"]},"Low",IF({s_}<{P["band_mod"]},"Moderate",IF({s_}<{P["band_high"]},"High","Critical")))',
                    app=entry.get("band_base"))
    R["n_ass"] = put("Indicators assessed (calculated or fallback)", dval=f'=COUNT(D{R["s_z"]}:D{R["s_inv"]})',
                     app=sum(1 for v in sub.values() if v is not None), fmt="0")
    for col, w in zip("ABCDEFGH", (62, 13, 13, 13, 14, 13, 8, 70)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=4):
        if not ws[f"A{row[0].row}"].font.bold:
            ws[f"A{row[0].row}"].font = Font(name=ARIAL)
        for c in (row[4], row[5]):
            c.font = Font(name=ARIAL, color="555555")
    ws.freeze_panes = "B4"
    return ws, R


def add_formula_sheets(wb, res):
    """Adds Parameters, one formula sheet per company and a Decision sheet. Returns the borrower's sheet name."""
    P = parameters_sheet(wb, res)
    y = res["year"]
    comps = [(res["company"], res["data"], res["cur"], True)] + \
            [(p, res["_peer_data"][p], res["peer_cur"][p], False) for p in res["peers"] if res["peer_cur"].get(p)]
    names = {k: _sheet_name(n + 1, d.get("name") or k) for n, (k, d, e, b) in enumerate(comps)}
    sheets = {}
    for n, (k, d, e, is_b) in enumerate(comps):
        comp = [names[c] for c in ([x for x, *_ in comps if x != k])]       # the app's comparison group for this company
        ws, R = company_calc(wb, n + 1, k, d, e, y, comp, P, is_b)
        sheets[k] = (ws, R)
    # second pass: peer medians of days (need every sheet's row numbers)
    for k, (ws, R) in sheets.items():
        for dk in ("rec", "inv"):
            refs = [f"'{ws2.title}'!D{R2[dk + '_days']}" for k2, (ws2, R2) in sheets.items() if k2 != k]
            ws[f"D{R[dk + '_pmed']}"] = f'=IFERROR(MEDIAN({",".join(refs)}),"n/a")' if refs else "n/a"
            ws[f"D{R[dk + '_pmed']}"].font = GREEN
            ws[f"D{R[dk + '_pmed']}"].number_format = "0.0"
    # ---- decision
    ws = wb.create_sheet("Decision")
    bws, bR = sheets[res["company"]]
    ws["A1"] = f"Decision for {res['data'].get('name') or res['company']} ({y}) - formulas"
    ws["A1"].font = BOLD
    ws.append([])
    ws.append(["Line", "Value (formula)", "App value", "Check", "Note"])
    for c in ws[3]:
        c.font, c.fill = HEAD, HFILL

    def row(label, f, app=None, note="", fmt=None, font=BLACK):
        ws.append([label, f, app, None, note]); r = ws.max_row
        ws[f"B{r}"].font = font
        if fmt:
            ws[f"B{r}"].number_format = fmt
        if app is not None:
            ws[f"D{r}"] = (f'=IF(ISNUMBER(B{r}),IF(ABS(B{r}-C{r})<0.01,"OK","DIFF"),IF(B{r}=C{r},"OK","DIFF"))')
        return r

    r_s = row("Borrower CEWS", f"='{bws.title}'!D{bR['score']}", res["cur"]["score"], fmt="0.0", font=GREEN)
    r_bb = row("Band from score", f"='{bws.title}'!D{bR['band']}", res["band_base"], font=GREEN)
    r_ov = row("Override band (rule outcome from the app; blank = none)", (res["band"] if res["override"] else None), None,
               "; ".join(res["override"]) or "no override", font=BLUE)
    r_fb = row("Final band", f'=IF(B{r_ov}="",B{r_bb},B{r_ov})', res["band"])
    prs = []
    for p in res["peers"]:
        if p in sheets:
            pws, pR = sheets[p]
            prs.append(row(f"Peer CEWS: {p}", f"='{pws.title}'!D{pR['score']}", res["peer_scores"].get(p), fmt="0.0", font=GREEN))
    pr = ",".join(f"B{x}" for x in prs)
    r_n = row("Peers with a score", f"=COUNT({pr})" if prs else "=0", len(res["peer_scores"]), fmt="0")
    r_ad = row("Peer comparison adequate", f'=IF(B{r_n}>={P["min_peers"]},"yes","no")', "yes" if res["peer_adequate"] else "no")
    r_med = row("Median of selected peers", f'=IF(B{r_n}>0,MEDIAN({pr}),"n/a")' if prs else '="n/a"',
                res["peer_median"] if res["peer_median"] is not None else "n/a", fmt="0.0")
    r_gap = row("Gap to peer median (borrower - median)", f'=IF(ISNUMBER(B{r_med}),B{r_s}-B{r_med},"n/a")',
                res["gap"] if res["gap"] is not None else "n/a", fmt="+0.0;-0.0;0.0")
    r_pos = row("Position", f'=IF(B{r_ad}="no","inline",IF(B{r_gap}<-{P["peer_gap"]},"better",IF(B{r_gap}>{P["peer_gap"]},"worse","inline")))',
                res["position"] if res["peer_adequate"] else "inline", "inline is used when the peer comparison is not adequate")
    r_suf = row("Data sufficient for a decision (rule outcome from the app)", "no" if res["action"] == INSUFFICIENT else "yes", None,
                res["action_note"] or "", font=BLUE)
    r_act = row("Proposed action (decision matrix lookup)",
                f'=IF(B{r_suf}="no","{INSUFFICIENT}",INDEX({P["dm_body"]},MATCH(B{r_fb},{P["dm_bands"]},0),MATCH(B{r_pos},{P["dm_pos"]},0)))',
                res["action"])
    ws[f"B{r_act}"].fill = KEYFILL
    for col, w in zip("ABCDE", (52, 52, 40, 8, 70)):
        ws.column_dimensions[col].width = w
    for row_ in ws.iter_rows(min_row=4):
        row_[0].font = Font(name=ARIAL)
        row_[2].font = Font(name=ARIAL, color="555555")
    return "Decision"
