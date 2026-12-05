"""
Fetch annual statements for an NSE company from Yahoo Finance (yfinance) and map them to the engine format (Rs crore).

Provenance per field and year: reported (a Yahoo line), derived (arithmetic on Yahoo lines), estimated (a fallback
proxy) or unavailable (None; never replaced by 0).

Yahoo definitions used to avoid double-counting:
  * EBIT (ours)       = Pretax Income + Interest Expense, so it includes other income and unusual items.
  * Exceptional items = 'Total Unusual Items' (gains positive), reported separately by Yahoo.
  * All other income  = 'Other Income Expense' (Yahoo's non-operating total, which already contains unusual items).
    The 'excluding all other income' sensitivity subtracts this line once and never adds unusual items on top.
Basis: Yahoo does not state whether figures are consolidated or standalone; the dashboard says so.
"""
import math
from datetime import datetime, timezone, timedelta

R, D, E, U = "reported", "derived", "estimated", "unavailable"
CR = 1e7
IST = timezone(timedelta(hours=5, minutes=30))

IS = {
    "revenue": ["Total Revenue", "Operating Revenue"],
    "cogs": ["Cost Of Revenue", "Reconciled Cost Of Revenue"],
    "sga": ["Selling General And Administration", "General And Administrative Expense"],
    "depreciation": ["Reconciled Depreciation", "Depreciation And Amortization In Income Statement"],
    "interest": ["Interest Expense", "Interest Expense Non Operating"],
    "pbt": ["Pretax Income"],
    "pat": ["Net Income", "Net Income Common Stockholders"],
    "other_income": ["Other Income Expense"],
    "exceptional": ["Total Unusual Items"],
    "ebit_yahoo": ["EBIT"],
}
BS = {
    "total_assets": ["Total Assets"], "current_assets": ["Current Assets"], "current_liabilities": ["Current Liabilities"],
    "receivables": ["Accounts Receivable", "Receivables"], "inventory": ["Inventory"], "ppe": ["Net PPE"],
    "investments": ["Investments And Advances", "Long Term Equity Investment"],
    "cash": ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"],
    "total_debt": ["Total Debt"], "total_liabilities": ["Total Liabilities Net Minority Interest"],
    "book_equity": ["Stockholders Equity", "Common Stock Equity"], "retained_earnings": ["Retained Earnings"],
    "share_cap": ["Capital Stock", "Common Stock"],
}
CF = {"cfo": ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"]}
FIELDS = ["revenue", "cogs", "sga", "depreciation", "interest", "pbt", "pat", "cfo", "other_income", "exceptional",
          "ebit", "receivables", "inventory", "ppe", "investments", "cash", "current_assets", "current_liabilities",
          "total_assets", "total_debt", "total_liabilities", "book_equity", "retained_earnings"]


class YahooDataError(ValueError):
    pass


def _get(df, names, col):
    if df is None or getattr(df, "empty", True):
        return None
    for n in names:
        if n in df.index:
            v = df.at[n, col]
            if v is not None and not (isinstance(v, float) and math.isnan(v)):
                return float(v)
    return None


def fetch_yahoo(symbol, industry=None):
    import yfinance as yf
    tk = symbol if "." in symbol else symbol + ".NS"
    t = yf.Ticker(tk)
    inc, bal, cf = t.income_stmt, t.balance_sheet, t.cashflow
    if inc is None or inc.empty or bal is None or bal.empty:
        raise YahooDataError(f"Yahoo Finance returned no annual statements for {tk}.")
    cols = sorted(c for c in inc.columns if c in bal.columns)
    out = {f: [] for f in FIELDS}
    st = {f: [] for f in FIELDS}
    years, fy_end, fills = [], [], set()

    def put(f, v, s):
        out[f].append(None if v is None else round(v / CR, 2))
        st[f].append(U if v is None else s)

    for c in cols:
        g = lambda tbl, k: _get(tbl, (IS if tbl is inc else BS if tbl is bal else CF)[k], c)
        rev, pat, ta = g(inc, "revenue"), g(inc, "pat"), g(bal, "total_assets")
        if rev is None or ta is None:
            continue
        years.append(f"FY{c.year % 100:02d}")
        fy_end.append(f"{c.month:02d}/{c.year}")
        for f in ("revenue", "cogs", "sga", "depreciation", "interest", "pbt", "pat", "other_income", "exceptional"):
            put(f, g(inc, f), R)
        put("cfo", g(cf, "cfo"), R)
        pbt, intr = g(inc, "pbt"), g(inc, "interest")
        if pbt is not None and intr is not None:
            put("ebit", pbt + intr, D)
        else:
            e = g(inc, "ebit_yahoo")
            put("ebit", e, R)
            if e is not None:
                fills.add("EBIT taken from Yahoo's own EBIT line")
        for f in ("current_assets", "current_liabilities", "receivables", "inventory", "ppe", "investments", "cash",
                  "total_debt", "total_assets"):
            put(f, g(bal, f), R)
        be, tl, re_, cap = g(bal, "book_equity"), g(bal, "total_liabilities"), g(bal, "retained_earnings"), g(bal, "share_cap")
        put("book_equity", be, R)
        if tl is not None:
            put("total_liabilities", tl, R)
        elif be is not None:
            put("total_liabilities", ta - be, D); fills.add("total liabilities = total assets - equity")
        else:
            put("total_liabilities", None, U)
        if re_ is not None:
            put("retained_earnings", re_, R)
        elif be is not None and cap is not None:
            put("retained_earnings", be - cap, E); fills.add("retained earnings estimated as equity - share capital")
        else:
            put("retained_earnings", None, U)
    if len(years) < 2:
        raise YahooDataError(f"Fewer than two complete years for {tk} on Yahoo Finance. Try the Screener upload.")
    info = {}
    try:
        info = t.info or {}
    except Exception:
        pass
    mc = info.get("marketCap")
    return {**out, "status": st, "years": years, "fy_end": fy_end,
            "name": info.get("longName") or symbol, "ticker": symbol, "industry": industry or "Not stated",
            "sector": industry or "Not stated", "sub_industry": info.get("industry"),
            "market_cap": round(mc / CR, 0) if mc else None,
            "basis": "Reporting basis unconfirmed (Yahoo does not say standalone or consolidated)", "source": "Yahoo Finance (yfinance)",
            "retrieved_at": datetime.now(IST).strftime("%d %b %Y, %H:%M IST"), "is_financial": False,
            "exceptional_method": "Reported by Yahoo ('Total Unusual Items')", "quarters": [],
            "fills": sorted(fills),
            "definitions": {
                "other_income": "Yahoo 'Other Income Expense' (includes unusual items)",
                "ebit": "Pretax income + interest expense",
                "exceptional": "Yahoo 'Total Unusual Items'",
            }}


def yahoo_info(symbol, raise_on_fail=False):
    """(narrow industry, market cap in Rs crore, last fiscal-year end, sector); Nones on failure."""
    try:
        import yfinance as yf
        i = yf.Ticker(symbol + ".NS").info or {}
        mc = i.get("marketCap")
        out = (i.get("industry"), (mc / CR if mc else None), i.get("lastFiscalYearEnd"), i.get("sector"))
    except Exception:
        if raise_on_fail:
            raise
        return None, None, None, None
    if raise_on_fail and out[0] is None and out[1] is None:
        raise LookupError(f"no Yahoo profile for {symbol}")
    return out
