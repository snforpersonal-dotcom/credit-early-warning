"""
Read a Screener.in "Export to Excel" file (sheet 'Data Sheet') into the engine's input format.

Screener gives a condensed balance sheet, so some engine inputs are approximations (documented for the report):
  current assets      ~ 'Other Assets'      (includes receivables, inventory, cash, plus some non-current items)
  current liabilities ~ 'Other Liabilities' (includes payables and provisions, plus some non-current items)
  COGS                = raw material + power and fuel + other mfr. exp. - change in inventory
  SG&A                = selling and admin
  EBIT                = profit before tax + interest
  retained earnings   ~ reserves
"""
import openpyxl

ROWS = {
    "Sales": "revenue", "Raw Material Cost": "rm", "Change in Inventory": "chg_inv", "Power and Fuel": "power",
    "Other Mfr. Exp": "mfr", "Employee Cost": "emp", "Selling and admin": "sga", "Other Expenses": "oth_exp",
    "Other Income": "oth_inc", "Depreciation": "depreciation", "Interest": "interest",
    "Profit before tax": "pbt", "Tax": "tax", "Net profit": "pat",
    "Equity Share Capital": "share_cap", "Reserves": "reserves", "Borrowings": "total_debt",
    "Other Liabilities": "other_liab", "Net Block": "ppe", "Capital Work in Progress": "cwip",
    "Investments": "investments", "Other Assets": "other_assets", "Receivables": "receivables",
    "Inventory": "inventory", "Cash & Bank": "cash", "Cash from Operating Activity": "cfo",
}
# sections in which each label is read (labels like 'Sales' and 'Report Date' repeat in the quarterly block)
SECTION = {"PROFIT & LOSS": "pl", "QUARTERS": "q", "BALANCE SHEET": "bs", "CASH FLOW:": "cf"}
WANT = {"pl": {"Sales", "Raw Material Cost", "Change in Inventory", "Power and Fuel", "Other Mfr. Exp", "Employee Cost",
               "Selling and admin", "Other Expenses", "Other Income", "Depreciation", "Interest", "Profit before tax",
               "Tax", "Net profit"},
        "bs": {"Equity Share Capital", "Reserves", "Borrowings", "Other Liabilities", "Net Block",
               "Capital Work in Progress", "Investments", "Other Assets", "Receivables", "Inventory", "Cash & Bank"},
        "cf": {"Cash from Operating Activity"}}


class ScreenerFormatError(ValueError):
    pass


def read_screener(path_or_file, sector=None):
    wb = openpyxl.load_workbook(path_or_file, data_only=True, read_only=True)
    if "Data Sheet" not in wb.sheetnames:
        raise ScreenerFormatError("No 'Data Sheet' tab: is this a Screener 'Export to Excel' file?")
    ws = wb["Data Sheet"]
    name, mcap, sec, dates, raw = None, None, None, {}, {}
    for row in ws.iter_rows(values_only=True):
        label = (str(row[0]).strip() if row and row[0] is not None else "")
        if label == "COMPANY NAME":
            name = str(row[1]).strip()
        elif label == "Market Capitalization":
            mcap = row[1]
        elif label.upper() in SECTION:
            sec = SECTION[label.upper()]
        elif label == "Report Date" and sec in ("pl", "bs", "cf"):
            dates[sec] = [c for c in row[1:] if c is not None]
        elif sec in WANT and label in WANT[sec]:
            raw[ROWS[label]] = [(c if isinstance(c, (int, float)) else None) for c in row[1:1 + len(dates.get(sec, []))]]
    if not name or "pl" not in dates or "revenue" not in raw:
        raise ScreenerFormatError("Could not find company name or profit and loss block in the Data Sheet.")

    years_all = [f"FY{d.year % 100:02d}" for d in dates["pl"]]
    n = len(years_all)
    z = lambda k, i: (raw.get(k) or [None] * n)[i] if i < len(raw.get(k) or []) else None
    keep = [i for i in range(n) if z("revenue", i) and z("other_assets", i) is not None and z("cfo", i) is not None]
    if len(keep) < 2:
        raise ScreenerFormatError("Fewer than two complete years of data.")

    out = {k: [] for k in ["revenue", "cogs", "sga", "depreciation", "ebit", "interest", "pat", "cfo",
                           "receivables", "inventory", "ppe", "investments", "cash", "current_assets",
                           "current_liabilities", "total_assets", "total_debt", "total_liabilities",
                           "book_equity", "retained_earnings"]}
    f = lambda k, i: z(k, i) or 0.0
    for i in keep:
        cogs = f("rm", i) + f("power", i) + f("mfr", i) - f("chg_inv", i)
        if cogs <= 0:                      # service-type cost structure: fall back to total operating cost
            cogs = f("rm", i) + f("power", i) + f("mfr", i) + f("emp", i) + f("oth_exp", i) - f("chg_inv", i)
        ta = f("share_cap", i) + f("reserves", i) + f("total_debt", i) + f("other_liab", i)
        vals = {
            "revenue": f("revenue", i), "cogs": max(cogs, 1.0), "sga": max(f("sga", i), 0.01),
            "depreciation": f("depreciation", i), "ebit": f("pbt", i) + f("interest", i),
            "interest": f("interest", i), "pat": f("pat", i), "cfo": f("cfo", i),
            "receivables": f("receivables", i), "inventory": f("inventory", i), "ppe": f("ppe", i),
            "investments": f("investments", i), "cash": f("cash", i),
            "current_assets": f("other_assets", i), "current_liabilities": f("other_liab", i),
            "total_assets": ta, "total_debt": f("total_debt", i),
            "total_liabilities": f("total_debt", i) + f("other_liab", i),
            "book_equity": f("share_cap", i) + f("reserves", i), "retained_earnings": f("reserves", i),
        }
        for k, v in vals.items():
            out[k].append(round(float(v), 2))
    out["years"] = [years_all[i] for i in keep]
    out["sector"] = sector or "Unknown"
    out["market_cap"] = mcap
    out["name"] = name.title().replace(" Ltd", " Ltd.")
    out["source"] = "Screener.in export (consolidated)"
    return out
