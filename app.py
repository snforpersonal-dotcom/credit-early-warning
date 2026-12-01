"""
Credit Early-Warning System - Streamlit app (design F: dark frame, light-orange panels).
Run locally:  streamlit run app.py
"""
from html import escape
from statistics import mean, median

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from engine import analyse, CONFIG
from screener_reader import read_screener, ScreenerFormatError
from ai_note import ai_note
from excel_export import build_excel

st.set_page_config(page_title="CEWS · Credit Early-Warning System", page_icon="📉", layout="wide")

# ---------------- design tokens (design F) ----------------
INK, MUTE, PANEL, LINE, ACCENT, STRONG = "#2A1608", "#7A4E2D", "#FFF1E6", "#F5D0B0", "#C2410C", "#FDBA74"
HEAT = [(20, "#D7EEDC", INK), (50, "#FBDCC4", INK), (80, "#F6A574", INK), (101, "#E4626F", "#FFFFFF")]
BAND_TXT = {"Low": "#15803D", "Moderate": "#A16207", "High": "#C2410C", "Critical": "#B42318"}
PEER_COLORS = ["#6B7280", "#94A3B8", "#64748B"]
PILLAR = {"wc": "Working capital (15%)", "debt": "Debt servicing (30%)", "earnings": "Earnings quality (25%)",
          "distress": "Distress, Z″ (30%)"}
FIN = "Financial Services"
MAX_AI_CALLS = 15

st.markdown(f"""<style>
.stApp {{ background:#0E1217; }}
.block-container {{ padding-top:3.2rem; max-width:1320px; }}
html, body, [class*="css"] {{ font-family: Inter, system-ui, sans-serif; }}
.panel {{ background:{PANEL}; color:{INK}; border-radius:14px; padding:16px 18px; margin-bottom:12px; }}
.panel h3 {{ margin:0 0 8px; font-size:19px; color:{INK}; }}
.k {{ font-size:12px; color:{MUTE}; }}
.big {{ font-family: 'JetBrains Mono', ui-monospace, monospace; font-size:32px; font-weight:700; line-height:1.15; }}
.strip {{ display:grid; grid-template-columns:repeat(6,minmax(0,1fr)); gap:10px; margin:6px 0 12px; }}
.strip > div {{ background:{PANEL}; color:{INK}; border-radius:12px; padding:12px 14px; }}
.strip .act {{ grid-column:span 2; background:{STRONG}; }}
.heat {{ width:100%; border-collapse:separate; border-spacing:4px; font-family:ui-monospace,monospace; font-size:14px; text-align:center; }}
.heat th {{ font-family:Inter,sans-serif; font-size:12px; color:{MUTE}; font-weight:500; }}
.heat td {{ border-radius:6px; padding:8px 4px; }}
.heat td.n {{ text-align:left; font-family:Inter,sans-serif; background:transparent; }}
.tbl {{ width:100%; border-collapse:collapse; font-size:14px; }}
.tbl th {{ color:{MUTE}; font-size:12px; font-weight:500; text-align:right; padding:6px 4px; }}
.tbl th:first-child, .tbl td:first-child, .tbl td.b {{ text-align:left; }}
.tbl td {{ border-top:1px solid {LINE}; padding:7px 4px; text-align:right; }}
.flag {{ display:flex; gap:10px; padding:9px 0; border-bottom:1px solid {LINE}; }}
.flag:last-child {{ border-bottom:0; }}
.sev {{ font-size:12px; font-weight:700; border-radius:6px; padding:2px 8px; height:fit-content; white-space:nowrap; }}
.bars {{ display:grid; grid-template-columns:160px minmax(0,1fr) 30px; gap:6px 10px; align-items:center; font-size:13px; }}
.tr {{ height:10px; background:#FBDCC4; border-radius:5px; }} .tr div {{ height:10px; border-radius:5px; background:{ACCENT}; }}
.tr.p {{ height:6px; }} .tr.p div {{ height:6px; background:#6B7280; }}
button[kind="primary"], [data-testid="stDownloadButton"] button {{ color:#2A1608 !important; font-weight:700; }}
[data-testid="stPlotlyChart"] {{ background:{PANEL}; border-radius:14px; padding:8px; }}
@media (max-width: 900px) {{ .strip {{ grid-template-columns:repeat(2,minmax(0,1fr)); }} .strip .act {{ grid-column:span 2; }} }}
</style>""", unsafe_allow_html=True)


# ---------------- data helpers ----------------
@st.cache_data
def nse_list():
    import os
    path = "nifty500.csv" if os.path.exists("nifty500.csv") else "data/nifty500.csv"
    df = pd.read_csv(path)
    df = df[df["Series"] == "EQ"].copy()
    df["label"] = df["Company Name"] + " (" + df["Symbol"] + ")"
    return df


@st.cache_data(ttl=86400, show_spinner=False)
def yahoo(symbol, sector):
    from yahoo_reader import fetch_yahoo
    return fetch_yahoo(symbol, sector)


@st.cache_data(ttl=86400, show_spinner=False)
def mcap(symbol):
    from yahoo_reader import market_cap_cr
    return market_cap_cr(symbol)


@st.cache_data(ttl=86400, show_spinner=False)
def yinfo(symbol):
    """Yahoo's narrow industry label (e.g. 'Steel') and market cap in Rs crore."""
    try:
        import yfinance as yf
        i = yf.Ticker(symbol + ".NS").info or {}
        mc = i.get("marketCap")
        return i.get("industry"), (mc / 1e7 if mc else None)
    except Exception:
        return None, None


def auto_peers(symbol, industry, n=3):
    """Same NSE industry; prefer the same Yahoo sub-industry (e.g. Steel), then nearest market cap."""
    df = nse_list()
    cands = df[(df["Industry"] == industry) & (df["Symbol"] != symbol)]["Symbol"].tolist()[:40]
    my_ind, me = yinfo(symbol)
    info = {c: yinfo(c) for c in cands}
    same = [c for c in cands if my_ind and info[c][0] == my_ind]
    pool = same if len(same) >= 2 else cands
    sized = [(c, info[c][1]) for c in pool if info[c][1]]
    if me and sized:
        sized.sort(key=lambda x: abs(x[1] - me))
        return [c for c, _ in sized[:n]]
    return pool[:n]


def fmt(v, d, suffix=""):
    if v is None:
        return "n/a"
    s = f"{v:,.{d}f}".replace("-", "−")
    return s + suffix


def heat_style(risk):
    if risk is None:
        return "background:#EDE3DA", INK
    for cut, bg, fg in HEAT:
        if risk < cut:
            return f"background:{bg};color:{fg}", fg


# ---------------- top bar: inputs ----------------
h1, h2 = st.columns([1, 3])
h1.markdown(f"<div style='font-size:24px;font-weight:700;color:{STRONG};padding-top:4px'>CEWS</div>"
            "<div style='font-size:13px;color:#8C97A6'>Credit Early-Warning System</div>", unsafe_allow_html=True)
mode = h2.radio("Data source", ["Search a listed company (live)", "Upload Screener files"], horizontal=True,
                label_visibility="collapsed")
data, target, peers = {}, None, []

if mode.startswith("Search"):
    df = nse_list()
    nonfin = df[df["Industry"] != FIN]
    c1, c2, c3 = st.columns([3, 2, 1])
    label = c1.selectbox("Company (Nifty 500, non-financial)", nonfin["label"].tolist(),
                         index=int((nonfin["Symbol"] == "TATASTEEL").values.argmax()))
    other = c2.text_input("Or any NSE symbol", placeholder="e.g. JINDALSAW").strip().upper()
    row = nonfin[nonfin["label"] == label].iloc[0]
    sym, industry = row["Symbol"], row["Industry"]
    if other:
        sym = other
        match = df[df["Symbol"] == other]
        industry = match["Industry"].iloc[0] if len(match) else industry
        if industry == FIN:
            st.error("Banks, NBFCs and insurers need a different model and are out of scope.")
            st.stop()
    with st.spinner("Finding peers in the same NSE industry…"):
        default_peers = auto_peers(sym, industry)
    options = df[(df["Industry"] == industry) & (df["Symbol"] != sym)]["Symbol"].tolist()
    peer_syms = st.multiselect("Peers: same NSE industry, nearest market cap (edit 2-3)", options,
                               default=[p for p in default_peers if p in options], max_selections=3)
    c3.write(""); c3.write("")
    if c3.button("Analyse", type="primary", use_container_width=True):
        st.session_state["go"] = True
    if not st.session_state.get("go"):
        st.info("Pick a company and press Analyse.")
        st.stop()
    if len(peer_syms) < 2:
        st.warning("Choose at least 2 peers."); st.stop()
    errors = []
    with st.spinner("Fetching statements from Yahoo Finance…"):
        for s in [sym] + peer_syms:
            try:
                d = yahoo(s, industry); d["name"] = s; data[s] = d
            except Exception as e:
                errors.append(f"{s}: {e}")
    if sym not in data:
        st.error(f"Could not load {sym}. " + " ".join(errors) + " Use 'Upload Screener files' instead.")
        st.stop()
    target, peers = sym, [p for p in peer_syms if p in data]
    if errors:
        st.warning("Some peers could not be loaded: " + "; ".join(errors))
    if len(peers) < 2:
        st.error("Fewer than 2 peers loaded. Try other peers or the Screener upload."); st.stop()
else:
    c1, c2, c3 = st.columns([4, 2, 2])
    files = c1.file_uploader("Screener 'Export to Excel' files: the company and 2-3 peers", type=["xlsx"],
                             accept_multiple_files=True)
    sector = c2.text_input("Sector label", value="Same industry")
    if not files or len(files) < 3:
        st.info("Upload 3-4 Screener exports: one company plus 2-3 peers from the same industry. "
                "On screener.in open the company, choose Consolidated, click Export to Excel.")
        st.stop()
    for f in files:
        try:
            d = read_screener(f, sector); data[d["name"]] = d
        except ScreenerFormatError as e:
            st.error(f"{f.name}: {e}")
    names = list(data)
    target = c3.selectbox("Company to assess", names)
    peers = [n for n in names if n != target][:3]

# ---------------- analysis ----------------
try:
    res = analyse(target, data, peers)
except Exception as e:
    st.error(f"Calculation failed: {e}. The data for one company may be incomplete.")
    st.stop()

cur, hist = res["history"][-1], res["history"]
disp = lambda n: data[n].get("name", n)
short = lambda n: " ".join(disp(n).replace(" Ltd.", "").split()[:2])
peer_now_entry = {p: next((x for x in res["peer_history"][p] if x["year"] == cur["year"]), res["peer_history"][p][-1])
                  for p in peers}
prev = hist[-2]["cews"] if len(hist) > 1 else None
chg = cur["cews"] - prev if prev is not None else None
up_years = 0
for a, b in zip(reversed(hist[:-1]), reversed(hist)):
    if b["cews"] > a["cews"]:
        up_years += 1
    else:
        break

st.markdown(f"<div style='color:#8C97A6;font-size:13px;margin-top:4px'>{escape(res['sector'])} · {cur['year']} · "
            f"peers: {escape(', '.join(disp(p) for p in peers))} · source: {escape(data[target].get('source', ''))}</div>"
            f"<h2 style='color:#E6EAF0;margin:2px 0 4px'>{escape(disp(target))}</h2>", unsafe_allow_html=True)
if data[target].get("missing"):
    st.caption("Data gaps filled: " + "; ".join(data[target]["missing"]))

# ---- score strip (from C) ----
bc = BAND_TXT[res["band"]]
ovr = escape(res["override"]) if res["override"] else f"{res['band']} risk on the score"
chg_txt = "n/a" if chg is None else f"{chg:+.0f}"
chg_col = "#B42318" if (chg or 0) > 0 else "#15803D"
pos = {"better": "Better than peers", "inline": "In line with peers", "worse": "Worse than peers"}[res["position"]]
st.markdown(f"""<div class="strip">
<div><div class="k">CEWS score</div><div class="big" style="color:{bc};font-size:38px">{res['cews']:.0f}</div>
<div style="font-size:12px;font-weight:600;color:{bc}">{res['band']} risk</div></div>
<div class="act"><div class="k" style="color:#5A2A08">Recommended action</div>
<div style="font-size:23px;font-weight:700;line-height:1.2">{escape(res['action'])}</div>
<div style="font-size:12px;color:#5A2A08;margin-top:4px">{ovr}</div></div>
<div><div class="k">Peer average</div><div class="big">{res['peer_avg']:.0f}</div></div>
<div><div class="k">Peer gap</div><div class="big" style="color:{'#B42318' if res['gap'] > 0 else '#15803D'}">{res['gap']:+.0f}</div>
<div class="k">{pos}</div></div>
<div><div class="k">vs {hist[-2]['year'] if prev is not None else 'last year'}</div><div class="big" style="color:{chg_col}">{chg_txt}</div>
<div class="k">{f'Rising {up_years} year' + ('s' if up_years != 1 else '') if up_years else 'Not rising'}</div></div>
</div>""", unsafe_allow_html=True)

# ---- trend + pillars (from B) ----
c1, c2 = st.columns([7, 5])
with c1:
    fig = go.Figure()
    for lo, hi, col in [(0, 30, "#E4F2E6"), (30, 50, "#FBEBC8"), (50, 70, "#FBDCC4"), (70, 100, "#F9D3D3")]:
        fig.add_hrect(y0=lo, y1=hi, fillcolor=col, opacity=1, line_width=0, layer="below")
    for p, col in zip(peers, PEER_COLORS):
        h = res["peer_history"][p]
        fig.add_trace(go.Scatter(x=[x["year"] for x in h], y=[x["cews"] for x in h], name=short(p),
                                 line=dict(color=col, width=2), mode="lines"))
    fig.add_trace(go.Scatter(x=[h["year"] for h in hist], y=[h["cews"] for h in hist], name=short(target),
                             line=dict(color=ACCENT, width=4), mode="lines+markers"))
    fig.update_layout(title=dict(text="<b>Score trend: company vs peers</b>", x=0.02, font=dict(size=18, color=INK)),
                      paper_bgcolor=PANEL, plot_bgcolor=PANEL, font=dict(color=INK),
                      yaxis=dict(range=[0, 100], gridcolor=LINE, tickvals=[0, 30, 50, 70, 100], tickfont=dict(color=MUTE)),
                      xaxis=dict(gridcolor=PANEL, tickfont=dict(color=MUTE)), height=340, margin=dict(l=44, r=16, t=50, b=10),
                      legend=dict(orientation="h", y=-0.12, font=dict(color=INK)))
    st.plotly_chart(fig, use_container_width=True, theme=None)
with c2:
    rows = ""
    for k, lab in PILLAR.items():
        v = cur["pillars"][k]
        pa = mean(peer_now_entry[p]["pillars"][k] for p in peers)
        rows += (f"<b>{lab}</b><div class='tr'><div style='width:{max(1, v):.0f}%'></div></div><b>{v:.0f}</b>"
                 f"<span class='k'>Peer average</span><div class='tr p'><div style='width:{max(1, pa):.0f}%'></div></div>"
                 f"<span>{pa:.0f}</span>")
    st.markdown(f"<div class='panel' style='min-height:340px'><h3>Pillar risk vs peers</h3><div class='bars'>{rows}</div>"
                f"<div class='k' style='margin-top:10px'>CEWS = 30% distress + 25% earnings + 30% debt + 15% working capital"
                f"{' + 10 trend penalty' if cur['penalty'] else ''}</div></div>", unsafe_allow_html=True)

# ---- heat-map (from C) ----
COLS = [("z", "Z″", "z", 2, ""), ("m", "M-score", "m", 2, ""), ("cfo_pat", "CFO/PAT", "cfo_pat", 2, ""),
        ("icr", "ICR", "icr", 1, "×"), ("debt_ebitda", "Debt/EBITDA", "de", 1, "×"),
        ("rec_days", "Rec days", "rec", 0, ""), ("inv_days", "Inv days", "inv", 0, "")]


def heat_row(name, entry, bold):
    cells = f"<td class='n' style='font-weight:{700 if bold else 400}'>{escape(short(name))}</td>"
    for ik, _, sk, d, suf in COLS:
        style, _ = heat_style(entry["sub"].get(sk))
        cells += f"<td style='{style}'>{fmt(entry['ind'].get(ik), d, suf)}</td>"
    sc = entry["cews"]
    bg = "#C2410C" if sc < 70 else "#9F1239"
    if sc < 30:
        bg = "#4D7C5A"
    cells += f"<td style='background:{bg};color:#FFFFFF;font-weight:700'>{sc:.0f}</td>"
    return f"<tr>{cells}</tr>"


head = "".join(f"<th>{lab}</th>" for _, lab, _, _, _ in COLS)
body = heat_row(target, cur, True) + "".join(heat_row(p, peer_now_entry[p], False) for p in peers)
st.markdown(f"""<div class="panel" style="overflow-x:auto"><h3>Risk heat-map: indicators vs peers</h3>
<div class="k" style="margin-bottom:6px">Green = safe · light orange = watch · deep orange = concern · red = danger (colour = the indicator's 0-100 risk sub-score)</div>
<table class="heat"><thead><tr><th style="text-align:left">Company</th>{head}<th>CEWS</th></tr></thead><tbody>{body}</tbody></table></div>""",
            unsafe_allow_html=True)

# ---- key indicators + red flags (from B) ----
IND = [("z", "Altman Z″", "2.6 safe · 1.1 distress", 2, ""), ("m", "Beneish M", "above −1.78 flags", 2, ""),
       ("cfo_pat", "CFO / PAT (3-yr)", "1.0 or more", 2, ""), ("accruals", "Accruals / assets", "0 or less", 3, ""),
       ("icr", "Interest coverage", "3.0× or more", 1, "×"), ("debt_ebitda", "Debt / EBITDA", "2.0× or less", 1, "×"),
       ("rec_days", "Receivable days", "vs peers", 0, ""), ("inv_days", "Inventory days", "vs peers", 0, "")]
c1, c2 = st.columns(2)
with c1:
    trs = ""
    for k, lab, thr, d, suf in IND:
        pv = [res["peer_now"][p].get(k) for p in peers if res["peer_now"][p].get(k) is not None]
        trs += (f"<tr><td>{lab}</td><td class='b k'>{thr}</td><td style='font-weight:700'>{fmt(cur['ind'].get(k), d, suf)}</td>"
                f"<td>{fmt(median(pv) if pv else None, d, suf)}</td></tr>")
    st.markdown(f"<div class='panel' style='overflow-x:auto;min-height:380px'><h3>Key indicators, {cur['year']}</h3>"
                f"<table class='tbl'><thead><tr><th>Indicator</th><th style='text-align:left'>Benchmark</th>"
                f"<th>{escape(short(target))}</th><th>Peer median</th></tr></thead><tbody>{trs}</tbody></table></div>",
                unsafe_allow_html=True)
with c2:
    SEV = {"high": ("High", "#B42318", "#FFFFFF"), "medium": ("Medium", "#F6A574", INK), "low": ("Low", "#FBDCC4", INK)}
    items = ""
    for f in res["flags"]:
        lab, bg, fg = SEV[f["severity"]]
        items += (f"<div class='flag'><span class='sev' style='background:{bg};color:{fg}'>{lab}</span><div>{escape(f['text'])}"
                  f"<div class='k'>{escape(f['scope'])}{' · ' + escape(f['peer']) if f['peer'] else ''}</div></div></div>")
    if not items:
        items = "<div style='padding:8px 0'>No red flags this year.</div>"
    st.markdown(f"<div class='panel' style='min-height:380px'><h3>Red flags ({len(res['flags'])})</h3>{items}</div>",
                unsafe_allow_html=True)

# ---- AI credit note (from B) ----
try:
    key = st.secrets.get("ANTHROPIC_API_KEY")
except Exception:
    key = None
calls = st.session_state.get("ai_calls", 0)
cache_key = (target, tuple(peers), cur["year"])
notes = st.session_state.setdefault("notes", {})
if cache_key not in notes:
    use_key = key if (key and calls < MAX_AI_CALLS) else None
    with st.spinner("Writing the credit note…"):
        notes[cache_key] = ai_note(res, use_key, name=disp(target))
    if use_key:
        st.session_state["ai_calls"] = calls + 1
n = notes[cache_key]
qs = "".join(f"<li>{escape(q)}</li>" for q in n["questions"]) or \
    "<li>No specific concerns: standard renewal documents (audited accounts, stock and debtor statements).</li>"
warn = (f"<div style='margin-top:8px;font-size:13px;color:#B42318'>Check before use: these numbers in the note were not "
        f"found in the calculations: {escape(', '.join(n['unverified']))}</div>") if n["unverified"] else ""
st.markdown(f"""<div class="panel" style="display:grid;grid-template-columns:3fr 2fr;gap:24px">
<div><h3>AI credit note</h3><p style="margin:0;line-height:1.65;font-size:15px">{escape(n['note'])}</p>
<div class="k" style="margin-top:8px">Source: {escape(n['source'])}. Score and action come from the rules engine; the AI only explains them.</div>{warn}</div>
<div><div style="font-weight:700;margin-bottom:4px">Questions for the borrower</div>
<ol style="margin:0;padding-left:20px;line-height:1.65;font-size:14px">{qs}</ol></div></div>""", unsafe_allow_html=True)

# ---- recommendation explained (bottom box) ----
chk = "".join(f"<li>{escape(c[0].upper() + c[1:])}</li>" for c in n.get("checks", [])) or \
    "<li>Standard renewal documents and annual review.</li>"
st.markdown(f"""<div class="panel" style="border:2px solid {STRONG}">
<div style="display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-bottom:8px">
<h3 style="margin:0">Why this recommendation</h3>
<span style="background:{STRONG};color:#2A1608;border-radius:8px;padding:4px 12px;font-weight:700;font-size:14px">{escape(res['action'])}</span>
</div>
<div style="display:grid;grid-template-columns:3fr 2fr;gap:24px">
<p style="margin:0;line-height:1.7;font-size:16px">{escape(n['brief'])}</p>
<div><div style="font-weight:700;margin-bottom:4px">Before you decide</div>
<ul style="margin:0;padding-left:20px;line-height:1.65;font-size:14px">{chk}</ul>
<div class="k" style="margin-top:10px">Explanations of cause are possibilities to verify, not conclusions.</div></div>
</div></div>""", unsafe_allow_html=True)

# ---- workings + download ----
with st.expander("Show workings: Altman, Beneish, yearly history, AI prompt"):
    i = cur["ind"]
    st.markdown("**Altman Z″ = 6.56·X1 + 3.26·X2 + 6.72·X3 + 1.05·X4**")
    st.dataframe(pd.DataFrame([
        {"Component": "X1 Working capital / assets", "Value": i["z_x1"], "Coef": 6.56, "Contribution": i["z_x1"] * 6.56},
        {"Component": "X2 Retained earnings / assets", "Value": i["z_x2"], "Coef": 3.26, "Contribution": i["z_x2"] * 3.26},
        {"Component": "X3 EBIT / assets", "Value": i["z_x3"], "Coef": 6.72, "Contribution": i["z_x3"] * 6.72},
        {"Component": "X4 Book equity / liabilities", "Value": i["z_x4"], "Coef": 1.05, "Contribution": i["z_x4"] * 1.05},
    ]).round(3), hide_index=True)
    if i.get("beneish"):
        st.markdown("**Beneish M-score indices**")
        st.dataframe(pd.DataFrame([i["beneish"]]).round(3), hide_index=True)
    st.markdown("**Yearly history**")
    st.dataframe(pd.DataFrame([{"Year": h["year"], "Revenue": h["ind"]["revenue"], "PAT": h["ind"]["pat"],
                                "CFO": h["ind"]["cfo"], "Debt": h["ind"]["debt"],
                                **{PILLAR[k]: h["pillars"][k] for k in PILLAR}, "Penalty": h["penalty"],
                                "CEWS": h["cews"]} for h in hist]).round(1), hide_index=True)
    st.markdown("**Facts sent to the AI**")
    st.code(n["prompt"], language="json")

st.download_button("Download calculations (Excel)", build_excel(res, data),
                   file_name=f"CEWS_{short(target).replace(' ', '_')}_{cur['year']}.xlsx",
                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")
st.markdown("<div style='color:#8C97A6;font-size:12px;margin-top:8px'>Figures in Rs crore. Thresholds: Altman Z″, "
            "Beneish (1999), Sloan (1996), common lending covenants. A decision-support prototype, not lending advice.</div>",
            unsafe_allow_html=True)
