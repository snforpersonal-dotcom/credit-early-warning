"""
Fetch annual statements for an NSE/BSE company from Yahoo Finance (yfinance) and map them to the engine format.
Figures are converted from rupees to Rs crore. Fields that Yahoo does not supply are listed in out["missing"].
"""
import math
import yfinance as yf

CR = 1e7

IS = {
    "revenue": ["Total Revenue", "Operating Revenue"],
    "cogs": ["Cost Of Revenue", "Reconciled Cost Of Revenue"],
    "sga": ["Selling General And Administration", "General And Administrative Expense", "Selling And Marketing Expense"],
    "depreciation": ["Reconciled Depreciation", "Depreciation And Amortization In Income Statement",
                     "Depreciation Amortization Depletion Income Statement"],
    "ebit": ["EBIT"],
    "interest": ["Interest Expense", "Interest Expense Non Operating"],
    "pat": ["Net Income", "Net Income Common Stockholders", "Net Income From Continuing Operation Net Minority Interest"],
    "pbt": ["Pretax Income"],
}
BS = {
    "total_assets": ["Total Assets"],
    "current_assets": ["Current Assets"],
    "current_liabilities": ["Current Liabilities"],
    "receivables": ["Accounts Receivable", "Receivables", "Gross Accounts Receivable"],
    "inventory": ["Inventory"],
    "ppe": ["Net PPE"],
    "investments": ["Investments And Advances", "Long Term Equity Investment", "Other Investments"],
    "cash": ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"],
    "total_debt": ["Total Debt"],
    "total_liabilities": ["Total Liabilities Net Minority Interest"],
    "book_equity": ["Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest"],
    "retained_earnings": ["Retained Earnings"],
    "share_cap": ["Capital Stock", "Common Stock"],
}
CF = {"cfo": ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"]}


class YahooDataError(ValueError):
    pass


def _get(df, names, col):
    for n in names:
        if n in df.index:
            v = df.at[n, col]
            if v is not None and not (isinstance(v, float) and math.isnan(v)):
                return float(v)
    return None


def fetch_yahoo(symbol, sector=None):
    """symbol: NSE symbol such as 'TATASTEEL' (the .NS suffix is added)."""
    tk = symbol if "." in symbol else symbol + ".NS"
    t = yf.Ticker(tk)
    inc, bal, cf = t.income_stmt, t.balance_sheet, t.cashflow
    if inc is None or inc.empty or bal is None or bal.empty:
        raise YahooDataError(f"Yahoo Finance returned no annual statements for {tk}.")
    cols = [c for c in inc.columns if c in bal.columns and (cf is None or cf.empty or c in cf.columns)]
    cols = sorted(cols)  # oldest first
    out = {k: [] for k in list(IS) + list(BS) + list(CF) if k not in ("pbt", "share_cap")}
    years, missing = [], set()
    for c in cols:
        row = {}
        for k, names in IS.items():
            row[k] = _get(inc, names, c)
        for k, names in BS.items():
            row[k] = _get(bal, names, c)
        for k, names in CF.items():
            row[k] = _get(cf, names, c) if cf is not None and not cf.empty else None
        if row["revenue"] is None or row["total_assets"] is None or row["cfo"] is None or row["pat"] is None:
            continue  # incomplete year
        # fallbacks, each recorded so the dashboard can show them
        if row["ebit"] is None and row["pbt"] is not None:
            row["ebit"] = row["pbt"] + (row["interest"] or 0); missing.add("EBIT (used PBT + interest)")
        if row["interest"] is None:
            row["interest"] = 0.0; missing.add("interest (assumed 0)")
        if row["depreciation"] is None:
            row["depreciation"] = 0.0; missing.add("depreciation (assumed 0)")
        if row["cogs"] is None:
            row["cogs"] = row["revenue"] - (row["ebit"] or 0) - row["depreciation"]; missing.add("COGS (estimated)")
        if row["sga"] is None:
            row["sga"] = 0.01 * row["revenue"]; missing.add("SG&A (placeholder; SGAI neutral)")
        if row["retained_earnings"] is None and row["book_equity"] is not None:
            row["retained_earnings"] = row["book_equity"] - (row["share_cap"] or 0); missing.add("retained earnings (equity - share capital)")
        if row["total_liabilities"] is None and row["book_equity"] is not None:
            row["total_liabilities"] = row["total_assets"] - row["book_equity"]; missing.add("total liabilities (assets - equity)")
        if row["current_assets"] is None or row["current_liabilities"] is None:
            missing.add("current assets/liabilities (working-capital term set to 0)")
            row["current_assets"] = row["current_assets"] or 0.0
            row["current_liabilities"] = row["current_liabilities"] or row["current_assets"]
        for k in ("receivables", "inventory", "ppe", "investments", "cash", "total_debt"):
            if row[k] is None:
                row[k] = 0.0; missing.add(f"{k.replace('_', ' ')} (assumed 0)")
        if row["book_equity"] is None:
            continue
        for k in out:
            out[k].append(round(row[k] / CR, 2))
        years.append(f"FY{c.year % 100:02d}")  # Indian FY ends in March: 2026-03-31 -> FY26
    if len(years) < 2:
        raise YahooDataError(f"Fewer than two complete years for {tk} on Yahoo Finance. Try the Screener upload.")
    info = {}
    try:
        info = t.info or {}
    except Exception:
        pass
    mcap = info.get("marketCap")
    out.update(years=years, sector=sector or info.get("industry") or "Unknown",
               market_cap=round(mcap / CR, 0) if mcap else None,
               name=info.get("longName") or symbol, yahoo_industry=info.get("industry"),
               missing=sorted(missing), source="Yahoo Finance (yfinance), consolidated annual")
    return out


def market_cap_cr(symbol):
    try:
        mc = yf.Ticker(symbol + ".NS").fast_info.get("marketCap")
        return mc / CR if mc else None
    except Exception:
        return None
