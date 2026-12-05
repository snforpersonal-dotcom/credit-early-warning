"""
Read a Screener.in "Export to Excel" file (sheet 'Data Sheet') into the engine's input format.

Every input carries a provenance status per year:
  reported    - a line Screener reports directly
  derived     - arithmetic on reported lines (e.g. EBIT = PBT + interest)
  estimated   - a broader line used as a proxy (e.g. 'Other Assets' for current assets)
  unavailable - blank in the file (kept as None, never turned into 0)

Definitions checked against issuer filings (FY26, consolidated):
  * Screener 'Other Income' INCLUDES exceptional items. Vodafone Idea FY26: Screener other income Rs 59,292 cr;
    the company reported a net exceptional gain of about Rs 57,491 cr in Q4 FY26 (AGR reassessment).
  * Screener EBIT is not reported; we derive it as PBT + interest, so it includes other income and exceptional items.
  * Exceptional items are not separated in the annual data. We estimate identifiable exceptional items from the
    quarterly block: a quarter whose other income departs from the company's normal quarterly run-rate (median of the
    quarters shown) by more than max(3 x run-rate, 2% of that quarter's sales) is treated as containing an exceptional
    item equal to the excess. Only fiscal years whose four quarters are all present are assessed.
"""
import re
import openpyxl

R, D, E, U = "reported", "derived", "estimated", "unavailable"
SECTIONS = {"PROFIT & LOSS": "pl", "QUARTERS": "q", "BALANCE SHEET": "bs", "CASH FLOW:": "cf", "PRICE:": "x", "DERIVED:": "x"}
FIN_PATTERN = re.compile(r"\b(bank|banking|finance|financial|finserv|insurance|assurance|nbfc|housing finance)\b", re.I)


class ScreenerFormatError(ValueError):
    pass


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def parse_sheet(path_or_file):
    wb = openpyxl.load_workbook(path_or_file, data_only=True, read_only=True)
    if "Data Sheet" not in wb.sheetnames:
        raise ScreenerFormatError("No 'Data Sheet' tab: is this a Screener 'Export to Excel' file?")
    ws = wb["Data Sheet"]
    meta, sec, dates, blocks, totals_seen = {}, None, {}, {"pl": {}, "q": {}, "bs": {}, "cf": {}}, 0
    for row in ws.iter_rows(values_only=True):
        if not row or row[0] is None:
            continue
        label = str(row[0]).strip()
        up = label.upper()
        if up in SECTIONS:
            sec = SECTIONS[up]
            continue
        if label == "COMPANY NAME":
            meta["name"] = str(row[1]).strip()
        elif label == "Market Capitalization":
            meta["market_cap"] = _num(row[1])
        elif label == "Current Price":
            meta["price"] = _num(row[1])
        elif sec in blocks:
            if label == "Report Date":
                dates[sec] = [c for c in row[1:] if c is not None and hasattr(c, "year")]
                continue
            if sec == "bs" and label == "Total":
                totals_seen += 1
                if totals_seen > 1:       # second 'Total' (assets side) equals the first
                    continue
            vals = [_num(c) for c in row[1:1 + len(dates.get(sec, []))]]
            blocks[sec][label] = dict(zip([(d.year, d.month) for d in dates.get(sec, [])], vals))
    if "name" not in meta or not dates.get("pl"):
        raise ScreenerFormatError("Could not find the company name or the profit and loss block.")
    meta["dates"] = dates
    return meta, blocks


def identify_exceptional(quarters, fy_keys):
    """Estimate identifiable exceptional items per fiscal year from quarterly other income (see module docstring)."""
    oi = quarters.get("Other Income", {})
    sales = quarters.get("Sales", {})
    qs = sorted(k for k, v in oi.items() if v is not None)
    if len(qs) < 6:
        return {}, []
    runs = sorted(oi[k] for k in qs)
    n = len(runs)
    base = runs[n // 2] if n % 2 else (runs[n // 2 - 1] + runs[n // 2]) / 2
    detail, per_fy = [], {}
    for (fy_y, fy_m) in fy_keys:
        # quarters ending in the 12 months to the fiscal year end
        members = [k for k in qs if 0 <= (fy_y * 12 + fy_m) - (k[0] * 12 + k[1]) < 12]
        if len(members) < 4:
            continue
        total = 0.0
        for k in members:
            excess = oi[k] - base
            limit = max(3 * abs(base), 0.02 * (sales.get(k) or 0))
            hit = abs(excess) > limit
            if hit:
                total += excess
            detail.append({"quarter": f"{k[1]:02d}/{k[0]}", "fy_key": (fy_y, fy_m), "other_income": oi[k],
                           "run_rate": base, "excess": excess if hit else 0.0, "identified": hit})
        per_fy[(fy_y, fy_m)] = total
    return per_fy, detail


def read_screener(path_or_file, sector=None, basis="Reporting basis unconfirmed (not stated in the file)"):
    meta, b = parse_sheet(path_or_file)
    pl, bs, cf, q = b["pl"], b["bs"], b["cf"], b["q"]
    keys = [(d.year, d.month) for d in meta["dates"]["pl"]]
    get = lambda blk, lab, k: blk.get(lab, {}).get(k)
    keys = [k for k in keys if get(pl, "Sales", k) is not None]
    if len(keys) < 2:
        raise ScreenerFormatError("Fewer than two years with sales in the file.")

    exc_fy, q_detail = identify_exceptional(q, keys)
    fields = ["revenue", "cogs", "sga", "depreciation", "interest", "pbt", "pat", "cfo", "other_income", "exceptional",
              "ebit", "receivables", "inventory", "ppe", "investments", "cash", "current_assets", "current_liabilities",
              "total_assets", "total_debt", "total_liabilities", "book_equity", "retained_earnings"]
    out = {f: [] for f in fields}
    st = {f: [] for f in fields}

    def put(f, v, s):
        out[f].append(None if v is None else round(v, 2))
        st[f].append(U if v is None else s)

    for k in keys:
        rev = get(pl, "Sales", k)
        put("revenue", rev, R)
        comps = [get(pl, x, k) for x in ("Raw Material Cost", "Power and Fuel", "Other Mfr. Exp")]
        chg = get(pl, "Change in Inventory", k)
        if all(c is None for c in comps):
            put("cogs", None, U)
        else:
            put("cogs", sum(c or 0.0 for c in comps) - (chg or 0.0), E)   # proxy: materials, power, manufacturing
        put("sga", get(pl, "Selling and admin", k), R)
        put("depreciation", get(pl, "Depreciation", k), R)
        put("interest", get(pl, "Interest", k), R)
        pbt, intr = get(pl, "Profit before tax", k), get(pl, "Interest", k)
        put("pbt", pbt, R)
        put("pat", get(pl, "Net profit", k), R)
        put("other_income", get(pl, "Other Income", k), R)
        put("ebit", (pbt + intr) if (pbt is not None and intr is not None) else None, D)
        put("exceptional", exc_fy.get(k), E)
        put("cfo", get(cf, "Cash from Operating Activity", k), R)
        for f, lab in (("receivables", "Receivables"), ("inventory", "Inventory"), ("ppe", "Net Block"),
                       ("investments", "Investments"), ("cash", "Cash & Bank"), ("total_debt", "Borrowings")):
            put(f, get(bs, lab, k), R)
        put("total_assets", get(bs, "Total", k), R)
        put("current_assets", get(bs, "Other Assets", k), E)          # includes some non-current items
        put("current_liabilities", get(bs, "Other Liabilities", k), E)
        cap, res, bor, ol = (get(bs, x, k) for x in ("Equity Share Capital", "Reserves", "Borrowings", "Other Liabilities"))
        put("book_equity", (cap + res) if None not in (cap, res) else None, D)
        put("retained_earnings", res, E)                              # reserves include securities premium etc.
        put("total_liabilities", (bor + ol) if None not in (bor, ol) else None, D)

    words = []
    for w in meta["name"].split():
        u = w.upper().strip(".")
        if u in ("LTD", "LIMITED"):
            words.append("Ltd.")
        elif len(u) <= 3 and u not in ("OF", "AND", "THE", "&") and u.isalpha():
            words.append(u)                     # keep acronyms such as JSW, NMDC-style short names
        else:
            words.append(w.capitalize() if w.isupper() else w)
    name = " ".join(words)
    return {
        **out, "status": st, "years": [f"FY{k[0] % 100:02d}" for k in keys], "fy_end": [f"{k[1]:02d}/{k[0]}" for k in keys],
        "name": name, "ticker": None, "sector": sector or "Not stated", "industry": sector or "Not stated",
        "market_cap": meta.get("market_cap"), "basis": basis, "source": "Screener.in export (uploaded)",
        "retrieved_at": None, "is_financial": bool(FIN_PATTERN.search(name)),
        "exceptional_method": "Estimated from quarterly other income (excess over run-rate)",
        "quarters": q_detail,
        "definitions": {
            "other_income": "Screener 'Other Income' (includes exceptional items)",
            "ebit": "PBT + interest (includes other income and exceptional items)",
            "exceptional": "Estimated: quarterly other income above the company's normal run-rate",
            "current_assets": "Estimated: Screener 'Other Assets' (includes some non-current items)",
            "current_liabilities": "Estimated: Screener 'Other Liabilities' (includes some non-current items)",
            "retained_earnings": "Estimated: Screener 'Reserves' (includes securities premium and other reserves)",
            "cogs": "Estimated: raw material + power and fuel + other manufacturing - change in inventory",
        },
    }
