"""
Credit Early-Warning System (CEWS) - Streamlit app, v6.
Run locally:  streamlit run app.py
"""
import os
from html import escape
from statistics import median

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from engine import analyse, stress, stress_text, input_coverage, CONFIG, PILLARS, PILLAR_LABEL, IND_LABEL, E, U
from narrative import ai_note, rule_note, decision_summary
from excel_export import build_excel
from screener_reader import read_screener, ScreenerFormatError

st.set_page_config(page_title="CEWS · Credit Early-Warning System", page_icon="📉", layout="wide")

INK, MUTE, PANEL, LINE, ACCENT, STRONG = "#2A1608", "#7A4E2D", "#FFF1E6", "#F5D0B0", "#C2410C", "#FDBA74"
BAND_TXT = {"Low": "#15803D", "Moderate": "#A16207", "High": "#C2410C", "Critical": "#B42318", None: MUTE}
HEAT = [(20, "#D7EEDC", INK), (50, "#FBDCC4", INK), (80, "#F6A574", INK), (101, "#E4626F", "#FFFFFF")]
PEER_COLORS = ["#6B7280", "#94A3B8", "#64748B"]
FIN = "Financial Services"
MAX_AI_CALLS = 15

st.markdown(f"""<style>
.stApp {{ background:#0E1217; }}
.block-container {{ padding-top:3.2rem; max-width:1320px; }}
.panel {{ background:{PANEL}; color:{INK}; border-radius:14px; padding:16px 18px; margin-bottom:12px; }}
.panel h3 {{ margin:0 0 8px; font-size:19px; color:{INK}; }}
.bustrip {{ display:flex; flex-wrap:wrap; align-items:center; gap:6px; }}
.bu {{ background:#fff; border:1px solid {LINE}; border-radius:10px; padding:6px 10px; min-width:72px; }}
.bv {{ font-weight:700; font-size:16px; }}
.arrow {{ color:{MUTE}; }}
details.explain {{ margin-top:10px; background:rgba(255,255,255,.45); border-radius:10px; padding:8px 12px; }}
details.explain summary {{ cursor:pointer; font-weight:700; color:{INK}; }}
@media (min-width: 900px) {{ .eqh {{ min-height:372px; box-sizing:border-box; }} }}
.k {{ font-size:12px; color:{MUTE}; }}
.big {{ font-size:30px; font-weight:700; line-height:1.15; }}
.ident {{ color:#C9D1DB; font-size:13px; margin:2px 0 10px; }}
.ident b {{ color:#E6EAF0; font-weight:600; }}
.decide {{ display:grid; grid-template-columns:minmax(0,2.2fr) minmax(0,1fr); gap:12px; align-items:start; }}
.tiles {{ display:grid; grid-template-columns:1fr 1fr; gap:10px; }}
.tile {{ background:{PANEL}; color:{INK}; border-radius:12px; padding:12px 14px; }}
.action {{ background:{STRONG}; color:{INK}; border-radius:14px; padding:18px 20px; }}
.action .h {{ font-size:28px; font-weight:800; line-height:1.15; margin:2px 0 10px; }}
.ask {{ background:#FFF7F0; border:1px solid {LINE}; border-radius:10px; padding:10px 12px; margin-top:10px; }}
.tbl {{ width:100%; border-collapse:collapse; font-size:14px; }}
.tbl th {{ color:{MUTE}; font-size:12px; font-weight:500; text-align:right; padding:6px 4px; border-bottom:1px solid {LINE}; }}
.tbl th:first-child, .tbl td:first-child, .tbl td.l, .tbl th.l {{ text-align:left; }}
.tbl td {{ border-top:1px solid {LINE}; padding:6px 4px; text-align:right; vertical-align:top; }}
.heat {{ width:100%; border-collapse:separate; border-spacing:4px; font-size:14px; text-align:center; }}
.heat th {{ font-size:12px; color:{MUTE}; font-weight:500; }}
.heat td {{ border-radius:6px; padding:7px 4px; }}
.heat td.n {{ text-align:left; background:transparent; }}
.sev {{ font-size:12px; font-weight:700; border-radius:6px; padding:2px 8px; white-space:nowrap; }}
.flag {{ display:flex; gap:10px; padding:8px 0; border-bottom:1px solid {LINE}; }}
.flag:last-child {{ border-bottom:0; }}
.est {{ background:#FBEBC8; color:#7A4E00; border-radius:5px; padding:1px 6px; font-size:11px; font-weight:600; }}
.scroll {{ overflow-x:auto; }}
button[kind="primary"], [data-testid="stDownloadButton"] button {{ color:#2A1608 !important; font-weight:700; }}
[data-testid="stPlotlyChart"] {{ background:{PANEL}; border-radius:14px; padding:8px; }}
@media (max-width: 900px) {{ .decide {{ grid-template-columns:minmax(0,1fr); }} .action .h {{ font-size:23px; }} }}
</style>""", unsafe_allow_html=True)


# ---------------------------------------------------------------- formatting (one set of units everywhere)
def f_cr(v):
    return "n/a" if v is None else (f"−₹{abs(v):,.0f} cr" if v < 0 else f"₹{v:,.0f} cr")


def f_x(v, d=1):
    return "n/a" if v is None else f"{v:.{d}f}×"


def f_num(v, d=2):
    return "n/a" if v is None else f"{v:.{d}f}".replace("-", "−")


def f_pct(v, signed=True):
    return "n/a" if v is None else (f"{v * 100:+.0f}%" if signed else f"{v * 100:.0f}%")


def f_days(v):
    return "n/a" if v is None else f"{v:.0f} days"


def chip(status):
    return " <span class='est'>Estimated</span>" if status == E else (" <span class='est'>Unavailable</span>" if status == U else "")


# ---------------------------------------------------------------- data access
@st.cache_data
def nse_list():
    path = "nifty500.csv" if os.path.exists("nifty500.csv") else "data/nifty500.csv"
    df = pd.read_csv(path)
    df = df[df["Series"] == "EQ"].copy()
    df["label"] = df["Company Name"] + " (" + df["Symbol"] + ")"
    return df


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def yahoo(symbol, industry):
    from yahoo_reader import fetch_yahoo
    return fetch_yahoo(symbol, industry)


@st.cache_data(ttl=86400, show_spinner=False)
def _yinfo_cached(symbol):
    from yahoo_reader import yahoo_info
    return yahoo_info(symbol, raise_on_fail=True)      # failures raise, so they are not cached


def yinfo(symbol):
    for _ in range(2):                                  # one retry: Yahoo often refuses the first call under load
        try:
            return _yinfo_cached(symbol)
        except Exception:
            continue
    return None, None, None, None


def auto_peers(symbol, industry, cname, n=3):
    """Ranked peers with reasons (see peers.py). Returns (chosen {peer: reason}, backups [(peer, reason)])."""
    from concurrent.futures import ThreadPoolExecutor
    from peers import shortlist, rank_peers
    df = nse_list()
    uni = df[df["Industry"] != FIN][["Symbol", "Company Name", "Industry"]].to_dict("records")
    target = {"Symbol": symbol, "Company Name": cname, "Industry": industry}
    cands = shortlist(symbol, industry, cname, uni)
    syms = [symbol] + [c["Symbol"] for c in cands]
    with ThreadPoolExecutor(max_workers=8) as ex:
        info = dict(zip(syms, ex.map(yinfo, syms)))
    ranked = rank_peers(target, cands, info, n)
    chosen = {p: f"{r} · similarity {sc:.1f}" for p, sc, r in ranked[:n]}
    backups = [(p, f"{r} · similarity {sc:.1f}") for p, sc, r in ranked[n:n + 4]]
    return chosen, backups


def basis_html(b):
    b = b or "Reporting basis unconfirmed"
    if b.startswith("Reporting basis unconfirmed"):
        head, _, tail = b.partition(" (")
        return f"<b>{escape(head)}</b>" + (f" ({escape(tail)}" if tail else "")
    return f"Basis: <b>{escape(b)}</b>"


def _secret(name):
    try:
        v = st.secrets.get(name)
    except Exception:
        v = None
    return v or os.environ.get(name)


def ai_config():
    """Returns (key, model, provider). Gemini (free tier) is used if GEMINI_API_KEY is set, else Anthropic."""
    if _secret("GEMINI_API_KEY"):
        return _secret("GEMINI_API_KEY"), _secret("GEMINI_MODEL") or "gemini-flash-latest", "gemini"
    if _secret("ANTHROPIC_API_KEY"):
        return _secret("ANTHROPIC_API_KEY"), _secret("ANTHROPIC_MODEL") or "claude-haiku-5-5", "anthropic"
    return None, None, None


def run_analysis(target, data, peers, reasons):
    res = analyse(target, data, peers, peer_reasons=reasons)
    calls = st.session_state.get("ai_calls", 0)
    key, model, provider = ai_config()
    if calls >= MAX_AI_CALLS:
        key = None
    note = ai_note(res, key, model=model or "claude-haiku-5-5", provider=provider or "anthropic")
    if key:
        st.session_state["ai_calls"] = calls + 1
    return {"res": res, "note": note}


# ---------------------------------------------------------------- input bar
h1, h2 = st.columns([1, 3])
h1.markdown(f"<div style='font-size:24px;font-weight:700;color:{STRONG};padding-top:4px'>CEWS</div>"
            "<div style='font-size:13px;color:#8C97A6'>Credit Early-Warning System for loan renewal</div>", unsafe_allow_html=True)
mode = h2.radio("Data source", ["Search a listed company (live)", "Upload Screener files"], horizontal=True,
                label_visibility="collapsed")

if mode.startswith("Search"):
    df = nse_list()
    nonfin = df[df["Industry"] != FIN]
    c1, c2, c3 = st.columns([3, 2, 1])
    label = c1.selectbox("Company (Nifty 500, non-financial)", nonfin["label"].tolist(),
                         index=int((nonfin["Symbol"] == "TATASTEEL").values.argmax()))
    other = c2.text_input("Or any NSE symbol", placeholder="e.g. JINDALSAW").strip().upper()
    row = nonfin[nonfin["label"] == label].iloc[0]
    sym, industry, cname = row["Symbol"], row["Industry"], row["Company Name"]
    excluded = False
    if other:
        sym, cname = other, other
        match = df[df["Symbol"] == other]
        industry = match["Industry"].iloc[0] if len(match) else "Not in Nifty 500 list"
        cname = match["Company Name"].iloc[0] if len(match) else other
        excluded = industry == FIN
    if excluded:
        st.error(f"{cname} is a bank, NBFC or insurer. These are outside the model's scope: they need NPA, capital-adequacy "
                 "and liquidity measures rather than Altman, Beneish and coverage ratios.")
    with st.spinner("Finding comparable peers…"):
        reasons, backups = auto_peers(sym, industry, cname) if not excluded else ({}, [])
    options = df[(df["Industry"] != FIN) & (df["Symbol"] != sym)]["Symbol"].tolist()
    peer_syms = st.multiselect("Selected peers (2-3; edit freely)", options, default=[p for p in reasons if p in options],
                               max_selections=3)
    c3.write(""); c3.write("")
    go_btn = c3.button("Analyse", type="primary", use_container_width=True, disabled=excluded)
    if go_btn and not excluded:
        data, errors = {}, []
        with st.spinner(f"Fetching {sym} and peers from Yahoo Finance…"):
            ind_of = dict(zip(df["Symbol"], df["Industry"]))
            for s in [sym] + peer_syms:
                try:
                    d = yahoo(s, ind_of.get(s, industry))
                    data[s] = {**d, "name": d["name"] if s != sym else (cname if cname != sym else d["name"])}
                except Exception as e:
                    errors.append(f"{s}: {e}")
            # replace auto-picked peers that have no statements with the next-ranked candidates
            spare = [b for b in backups if b[0] not in peer_syms]
            for s in [p for p in peer_syms if p not in data and p in reasons]:
                while spare:
                    b, why = spare.pop(0)
                    try:
                        d = yahoo(b, ind_of.get(b, industry))
                        data[b] = d
                        peer_syms = [b if x == s else x for x in peer_syms]
                        reasons[b] = f"replacement for {s} (no Yahoo statements): {why}"
                        break
                    except Exception as e:
                        errors.append(f"{b}: {e}")
        if sym not in data:
            st.session_state["error"] = (f"Could not load {sym} from Yahoo Finance ({'; '.join(errors)}).")
        else:
            st.session_state.pop("error", None)
            if errors:
                st.session_state["warn"] = "Some peers could not be loaded: " + "; ".join(errors)
            else:
                st.session_state.pop("warn", None)
            peers = [p for p in peer_syms if p in data]
            rs = {p: reasons.get(p, "added by the analyst") for p in peers}
            for k in data:
                data[k]["ticker"] = k
            try:
                st.session_state["view"] = run_analysis(sym, data, peers, rs)
            except Exception as e:
                st.session_state["error"] = f"Could not analyse {sym}: {e}"
else:
    c1, c2, c3, c4 = st.columns([4, 2, 2, 2])
    files = c1.file_uploader("Screener 'Export to Excel' files: the company and 2-3 peers", type=["xlsx"], accept_multiple_files=True)
    sector = c2.text_input("Industry label", value="Same industry")
    basis = c3.selectbox("Reporting basis of the files", ["Consolidated", "Standalone", "Not sure"])
    if files:
        data, bad = {}, []
        for f in files:
            try:
                d = read_screener(f, sector, basis if basis != "Not sure" else "Reporting basis unconfirmed (not stated in the file)")
                data[d["name"]] = d
            except ScreenerFormatError as e:
                bad.append(f"{f.name}: {e}")
        if bad:
            st.error("; ".join(bad))
        if data:
            target = c4.selectbox("Company to assess", list(data))
            peers = [n for n in data if n != target][:3]
            key = (tuple(sorted(data)), target, basis, sector)
            if st.session_state.get("upload_key") != key:
                if data[target].get("is_financial"):
                    st.session_state["error"] = (f"{target} looks like a bank, NBFC or insurer, which is outside the model's scope.")
                else:
                    try:
                        st.session_state["view"] = run_analysis(target, data, peers, {p: "uploaded by the analyst" for p in peers})
                        st.session_state.pop("error", None)
                    except Exception as e:
                        st.session_state["error"] = f"Could not analyse {target}: {e}"
                st.session_state["upload_key"] = key

view = st.session_state.get("view")
if st.session_state.get("error"):
    held = (f" The figures below are still for <b>{escape(view['res']['data']['name'])}</b>"
            f" ({escape(view['res']['data'].get('retrieved_at') or 'uploaded file')})." if view else "")
    st.markdown(f"<div class='panel' style='background:#FCE4E6;color:#7F1D1D'>{escape(st.session_state['error'])}{held}</div>",
                unsafe_allow_html=True)
if st.session_state.get("warn") and view:
    st.caption(st.session_state["warn"])
if not view:
    st.info("Pick a company and press Analyse, or upload Screener files. Peers are chosen from the same industry and can be edited.")
    st.stop()

res, note = view["res"], view["note"]
d, cur, prev = res["data"], res["cur"], res["prev"]
ind = cur["ind"]
name = d["name"]

# ---------------------------------------------------------------- identity bar
fy_end = (d.get("fy_end") or [""])[-1]
st.markdown(f"<h2 style='color:#E6EAF0;margin:6px 0 0'>{escape(name)}</h2>"
            f"<div class='ident'><b>{escape(d.get('ticker') or 'Ticker n/a')}</b> · {escape(d.get('industry') or '')} · "
            f"<b>{res['year']}</b> (year ended {fy_end}) · {basis_html(d.get('basis'))} · "
            f"Source: {escape(d.get('source') or '')} · Retrieved: {escape(d.get('retrieved_at') or 'uploaded file')}</div>",
            unsafe_allow_html=True)
if mode.startswith("Search") and d.get("ticker") and d.get("ticker") != sym:
    st.caption(f"Showing the last analysed company ({d.get('ticker')}). Press Analyse to load {sym}.")

# ---------------------------------------------------------------- first screen: the decision
bc = BAND_TXT.get(res["band"])
score_line = f"{cur['score']:.0f}" if cur["score"] is not None else "n/a"
build = f"base {cur['base']:.1f}" + (f" + trend penalty {cur['penalty']}" if cur["penalty"] else "") if cur["base"] is not None else ""
ovr = ("<br>Override: " + escape("; ".join(res["override"]))) if res["override"] else ""
if res["change"]:
    ch = res["change"]
    chg_v, chg_c = f"{ch['total']:+.0f}", "#B42318" if ch["total"] > 0 else "#15803D"
    chg_k = f"vs {ch['prev_year']}" + (" · not fully comparable" if ch["availability_changed"] else "")
else:
    chg_v, chg_c, chg_k = "n/a", MUTE, "no comparable prior year"
if res["peer_adequate"]:
    peer_v = f"{res['peer_median']:.0f}"
    peer_k = f"median of {len(res['peer_scores'])} selected peers · gap {res['gap']:+.0f} ({res['position']})"
else:
    peer_v, peer_k = "n/a", "fewer than two selected peers with comparable data"
cov = input_coverage(res)
NICE = lambda k: k.replace("_", " ")
cov_big = f"{cov['n_computed']} / {cov['n_ind']}"
if not cov["required_missing"] and not cov["missing_ind"]:
    cov_k = "All required scoring inputs available"
    if cov["optional"]:
        cov_k += (f" · {len(cov['optional'])} optional field{'s' if len(cov['optional']) > 1 else ''} unavailable ("
                  + "; ".join(f"{NICE(k)}: {cov['optional_why'][k]}" for k in cov["optional"]) + ")")
else:
    miss = [IND_LABEL[k] for k in cov["missing_ind"]]
    cov_k = (f"Not computed: {', '.join(miss)} · " if miss else "") + \
            (f"missing inputs: {', '.join(NICE(k) for k in cov['required_missing'])} · " if cov["required_missing"] else "") + \
            f"weighted coverage {cov['weighted'] * 100:.0f}% (weights rescaled)"
if cov["estimated"]:
    cov_k += f" · {len(cov['estimated'])} inputs estimated" + (" (incl. Altman Z″ lines)" if ind["meta"]["z"]["status"] == E else "")
action_note = f"<div class='k' style='color:#5A2A08;margin-top:6px'>{escape(res['action_note'])}</div>" if res["action_note"] else ""
summary = decision_summary(res, view.get("rule") or rule_note(res))
summary_html = " ".join(escape(x) for x in summary)
st.markdown(f"""<div class="decide">
<div class="action">
  <div class="k" style="color:#5A2A08">Proposed action for {escape(res['year'])} renewal</div>
  <div class="h">{escape(res['action'])}</div>{action_note}
  <div style="font-size:16px;line-height:1.6">{summary_html}</div>
  <details class="explain"><summary>Explain this recommendation</summary>
    <div style="font-size:15px;line-height:1.6;margin-top:6px">{escape(note['note'])}</div>
    <div class="ask"><div class="k" style="font-weight:700;color:{INK}">Question for the borrower</div>
    <div style="font-size:15px;margin-top:2px">{escape(note['question'])}</div></div>
    <div class="k" style="color:#5A2A08;margin-top:6px">{escape(note['source'])}</div>
  </details>
  <div class="k" style="color:#5A2A08;margin-top:8px">Summary calculated from the figures below · detailed note: {escape(note['source'].split(':')[0].split(',')[0])}</div>
</div>
<div class="tiles">
  <div class="tile" style="grid-column:span 2"><div class="k">Final CEWS (0 = lowest modelled concern, 100 = highest)</div>
    <div class="big" style="color:{bc}">{score_line} · {escape(res['band'] or 'n/a')}</div>
    <div class="k">{escape(build)} · base band {escape(res['band_base'] or 'n/a')}{ovr}</div></div>
  <div class="tile"><div class="k">Change</div><div class="big" style="color:{chg_c}">{chg_v}</div><div class="k">{escape(chg_k)}</div></div>
  <div class="tile"><div class="k">Peer benchmark</div><div class="big">{peer_v}</div><div class="k">{escape(peer_k)}</div></div>
  <div class="tile" style="grid-column:span 2"><div class="k">Data coverage: scored indicators computed</div><div class="big">{cov_big}</div>
    <div class="k">{escape(cov_k)}</div></div>
</div></div>""", unsafe_allow_html=True)

# ---------------------------------------------------------------- score: trend, build-up and change
st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
c1, c2 = st.columns([7, 5])
with c1:
    fig = go.Figure()
    for lo, hi, col in [(0, 30, "#E4F2E6"), (30, 50, "#FBEBC8"), (50, 70, "#FBDCC4"), (70, 100, "#F9D3D3")]:
        fig.add_hrect(y0=lo, y1=hi, fillcolor=col, opacity=1, line_width=0, layer="below")
    for p, col in zip(res["peers"], PEER_COLORS):
        h = [x for x in res["peer_history"][p] if x["score"] is not None]
        fig.add_trace(go.Scatter(x=[x["year"] for x in h], y=[x["score"] for x in h], name=p, line=dict(color=col, width=2)))
    hh = [x for x in res["history"] if x["score"] is not None]
    fig.add_trace(go.Scatter(x=[x["year"] for x in hh], y=[x["score"] for x in hh], name=name, mode="lines+markers",
                             line=dict(color=ACCENT, width=4)))
    fig.update_layout(title=dict(text="<b>CEWS trend: company vs selected peers</b>", x=0.02, font=dict(size=17, color=INK)),
                      paper_bgcolor=PANEL, plot_bgcolor=PANEL, font=dict(color=INK), height=372,
                      yaxis=dict(range=[0, 100], gridcolor=LINE, tickvals=[0, 30, 50, 70, 100], tickfont=dict(color=MUTE)),
                      xaxis=dict(tickfont=dict(color=MUTE)), margin=dict(l=44, r=16, t=50, b=10),
                      legend=dict(orientation="h", y=-0.14, font=dict(color=INK)))
    st.plotly_chart(fig, use_container_width=True, theme=None)
with c2:
    ch = res["change"]
    if ch:
        rows = "".join(f"<tr><td>{PILLAR_LABEL[r['pillar']]}{' *' if r['weight_changed'] else ''}</td><td>{r['prev']:.1f}</td>"
                       f"<td>{r['cur']:.1f}</td><td style='font-weight:700'>{r['change']:+.1f}</td></tr>" for r in ch["rows"])
        rows += f"<tr><td>Trend penalty</td><td></td><td></td><td style='font-weight:700'>{ch['penalty_change']:+.1f}</td></tr>"
        if abs(ch["cap_effect"]) > 1e-9:
            rows += f"<tr><td>Cap at 100</td><td></td><td></td><td>{ch['cap_effect']:+.1f}</td></tr>"
        rows += (f"<tr><td><b>Total</b></td><td>{prev['score']:.1f}</td><td>{cur['score']:.1f}</td>"
                 f"<td style='font-weight:800'>{ch['total']:+.1f}</td></tr>")
        foot = ("* effective weight changed because data availability changed." if any(r["weight_changed"] for r in ch["rows"])
                else "Weights unchanged; contributions = effective pillar weight × pillar score.")
        st.markdown(f"<div class='panel eqh'><h3>Why did the score change?</h3><table class='tbl'><thead><tr><th class='l'>Pillar contribution"
                    f"</th><th>{ch['prev_year']}</th><th>{ch['cur_year']}</th><th>Change</th></tr></thead><tbody>{rows}</tbody></table>"
                    f"<div class='k' style='margin-top:6px'>{foot} {escape(cur.get('penalty_note') or '')}</div></div>",
                    unsafe_allow_html=True)
    else:
        st.markdown("<div class='panel eqh'><h3>Why did the score change?</h3>No comparable prior year.</div>", unsafe_allow_html=True)

with st.expander("Show workings: score build-up (base, trend penalty, override, final band)"):
        if cur["base"] is not None:
            cells = [("Base CEWS", f"{cur['base']:.1f}"), ("Trend penalty", f"+{cur['penalty']}"), ("Score", f"{cur['score']:.1f}"),
                     ("Base band", res["band_base"]), ("Override", "yes" if res["override"] else "none"), ("Final band", res["band"])]
            cell_html = "".join(f"<div class='bu'><div class='k'>{escape(a)}</div><div class='bv'>{escape(str(b_))}</div></div>"
                                + ("<div class='arrow'>→</div>" if k < len(cells) - 1 else "") for k, (a, b_) in enumerate(cells))
            ov = f"<div class='k' style='margin-top:6px'>Override: {escape('; '.join(res['override']))}</div>" if res["override"] else ""
            st.markdown(f"<div class='panel'><h3>Score build-up</h3><div class='bustrip'>{cell_html}</div>{ov}</div>", unsafe_allow_html=True)
        else:
            st.markdown("<div class='panel'><h3>Score build-up</h3>Score not computable.</div>", unsafe_allow_html=True)

# ---------------------------------------------------------------- heat-map
COLS = [("z", "Altman Z″", "z", lambda v: f_num(v)), ("m", "Beneish M", "m", lambda v: f_num(v)),
        ("cfo_pat", "CFO/PAT 3-yr", "cfo_pat", lambda v: f_x(v, 2)), ("icr", "Interest cover*", "icr", f_x),
        ("de", "Debt/EBITDA*", "de", f_x), ("rec_days", "Receivable days", "rec", f_days), ("inv_days", "Inventory days", "inv", f_days)]


def heat_cell(risk, txt, status):
    if risk is None:
        return f"<td style='background:#EDE3DA;color:{MUTE}'>{txt}</td>"
    for cut, bg, fg in HEAT:
        if risk < cut:
            mark = " ᵉ" if status == E else ""
            return f"<td style='background:{bg};color:{fg}'>{txt}{mark}</td>"


def heat_row(label, entry, bold):
    i = entry["ind"]
    cells = f"<td class='n' style='font-weight:{700 if bold else 400}'>{escape(label)}</td>"
    for k, _, sk, f in COLS:
        cells += heat_cell(entry["sub"].get(sk), f(i.get(k)), i["meta"].get(k, i["meta"].get(f"{k}_days", {})).get("status"))
    sc = entry["score"]
    bg = "#4D7C5A" if sc is not None and sc < 30 else "#C2410C" if sc is not None and sc < 70 else "#9F1239"
    cells += f"<td style='background:{bg};color:#fff;font-weight:700'>{'n/a' if sc is None else f'{sc:.0f}'}</td>"
    return f"<tr>{cells}</tr>"


body = heat_row(name, cur, True) + "".join(heat_row(p, res["peer_cur"][p], False) for p in res["peers"] if res["peer_cur"].get(p))
st.markdown(f"<div class='panel scroll'><h3>Risk heat-map, {res['year']}</h3><table class='heat'><thead><tr><th style='text-align:left'>"
            f"Company</th>{''.join(f'<th>{c[1]}</th>' for c in COLS)}<th>CEWS</th></tr></thead><tbody>{body}</tbody></table>"
            "<div class='k'>Colour = indicator risk (green safe · light orange watch · deep orange concern · red danger · grey unavailable). "
            "ᵉ = estimated input. * before identified exceptional items. Days on average balances where the prior year exists.</div></div>",
            unsafe_allow_html=True)

# ---------------------------------------------------------------- pillars and peers
c1, c2 = st.columns(2)
with c1:
    rows = ""
    for p, inds in PILLARS.items():
        sc = cur["pillars"][p]
        have = [IND_LABEL[k] for k in inds if cur["sub"].get(k) is not None]
        miss = [IND_LABEL[k] for k in inds if cur["sub"].get(k) is None]
        pm = [res["peer_cur"][q]["pillars"][p] for q in res["peers"] if res["peer_cur"].get(q) and res["peer_cur"][q]["pillars"][p] is not None]
        rows += (f"<tr><td>{PILLAR_LABEL[p]}<div class='k'>{', '.join(have) or 'no data'}"
                 f"{' · missing: ' + ', '.join(miss) if miss else ''}</div></td>"
                 f"<td>{'n/a' if sc is None else f'{sc:.0f}'}</td><td>{'n/a' if not pm else f'{median(pm):.0f}'}</td>"
                 f"<td>{cur['eff_pillar_w'][p] * 100:.0f}%</td>"
                 f"<td>{'n/a' if sc is None else format(cur['eff_pillar_w'][p] * sc, '.1f')}</td></tr>")
    st.markdown(f"<div class='panel'><h3>Pillar breakdown, {res['year']}</h3><table class='tbl'><thead><tr><th class='l'>Pillar"
                f"</th><th>Risk 0-100</th><th>Peer median</th><th>Weight used</th><th>Contribution</th></tr></thead><tbody>{rows}</tbody>"
                f"</table><div class='k' style='margin-top:6px'>Base weights: distress 30%, earnings 25%, debt 30%, working capital 15%. "
                f"Missing indicators drop out and the remaining weights are rescaled.</div></div>", unsafe_allow_html=True)
with c2:
    if res["peers"]:
        prow = "".join(f"<tr><td>{escape(p)}<div class='k'>{escape(res['peer_reasons'].get(p, ''))} · FY end "
                       f"{escape((res['_peer_data'][p].get('fy_end') or [''])[-1])} · {escape(res['_peer_data'][p].get('basis') or '')}</div></td>"
                       f"<td>{'n/a' if res['peer_scores'].get(p) is None else format(res['peer_scores'][p], '.0f')}</td></tr>" for p in res["peers"])
        prow += "".join(f"<tr><td>{escape(p)}<div class='k'>excluded: {escape(w)}</div></td><td>–</td></tr>" for p, w in res["ineligible_peers"])
        prow += f"<tr><td><b>Median of selected peers</b></td><td><b>{'n/a' if res['peer_median'] is None else format(res['peer_median'], '.0f')}</b></td></tr>"
        loo = ""
        if res.get("loo"):
            unstable = [l for l in res["loo"] if not l["stable"]]
            if unstable:
                loo = "<br>".join(f"Without {escape(l['dropped'])}: <b>{escape(l['action'])}</b> instead of <b>{escape(res['action'])}</b>"
                                  for l in unstable)
                loo = f"<div style='margin-top:8px'><b>Peer sensitivity:</b> the action depends on the peer set.<br>{loo}</div>"
            else:
                loo = "<div style='margin-top:8px'><b>Peer sensitivity:</b> removing any one peer leaves the action unchanged.</div>"
        elif not res["peer_adequate"]:
            loo = ("<div style='margin-top:8px'>Fewer than two selected peers have comparable data, so the action is an "
                   "absolute review without peer adjustment.</div>")
        st.markdown(f"<div class='panel'><h3>Selected peers</h3><table class='tbl'><thead><tr><th class='l'>Peer and why selected</th>"
                    f"<th>CEWS {res['year']}</th></tr></thead><tbody>{prow}</tbody></table>{loo}</div>", unsafe_allow_html=True)
    else:
        st.markdown("<div class='panel'><h3>Selected peers</h3>No peers selected; the action is an absolute review.</div>",
                    unsafe_allow_html=True)

# ---------------------------------------------------------------- flags and earnings measures
c1, c2 = st.columns(2)
with c1:
    SEV = {"high": ("High", "#B42318", "#FFFFFF"), "medium": ("Medium", "#F6A574", INK), "low": ("Low", "#FBDCC4", INK)}
    from engine import QUESTIONS
    items = "".join(f"<div class='flag'><span class='sev' style='background:{SEV[f['severity']][1]};color:{SEV[f['severity']][2]}'>"
                    f"{SEV[f['severity']][0]}</span><div>{escape(f['text'])}<div class='k'>{escape(f['scope'])}"
                    f"{' · ' + escape(f['peer']) if f['peer'] else ''}</div>"
                    + (f"<div class='k' style='color:{INK}'>Check: {escape(QUESTIONS[f['key']])}</div>" if f['severity'] != 'low' else "")
                    + "</div></div>" for f in res["flags"]) or "<div>No red flags this year.</div>"
    st.markdown(f"<div class='panel'><h3>Red flags ({len(res['flags'])})</h3>{items}"
                f"<div class='k' style='margin-top:6px'>Escalation counts independent events, not flags: "
                f"{escape(', '.join(e.replace('_', ' ') for e in res['events']) or 'none')}.</div></div>", unsafe_allow_html=True)
with c2:
    m = ind["meta"]
    rows = ""
    for tag, lab in (("reported", "Reported"), ("pre_exc", "Before identified exceptional items (scored)"),
                     ("ex_oi", "Excluding all other income (sensitivity)")):
        e_ = ind[f"ebit_{tag}"] if tag != "reported" else ind["ebit_reported"]
        rows += (f"<tr><td>{lab}</td><td>{f_cr(e_)}</td><td>{f_x(ind[f'icr_{tag}'])}</td><td>{f_x(ind[f'de_{tag}'])}</td></tr>")
    exc_note = (f"Identified exceptional items: {f_cr(ind['exceptional'])}{chip(m['exceptional']['status'])} "
                f"({escape(m['exceptional']['basis'])})" if ind["exceptional"] is not None
                else "Exceptional items are not identifiable in this source for this year; ask the borrower which items recur.")
    st.markdown(f"<div class='panel'><h3>Earnings measures, {res['year']}</h3><table class='tbl'><thead><tr><th class='l'>EBIT measure</th>"
                f"<th>EBIT</th><th>Interest cover</th><th>Debt/EBITDA</th></tr></thead><tbody>{rows}</tbody></table>"
                f"<div class='k' style='margin-top:6px'>{exc_note}. Other income {f_cr(ind['other_income'])} "
                f"({escape(d.get('definitions', {}).get('other_income', ''))}).</div></div>", unsafe_allow_html=True)

# ---------------------------------------------------------------- stress test
st.markdown("<div class='panel'><h3>What if operating earnings fall?</h3><div class='k'>Reduces EBIT before identified exceptional "
            "items; interest expense held fixed; historical figures unchanged.</div></div>", unsafe_allow_html=True)
cut = st.slider("Fall in EBIT", 0, 30, 0, 5, format="%d%%", key="stress")
sres = stress(res, cut / 100)
if sres:
    def _row(lbl, a, b, f):
        return f"<tr><td>{lbl}</td><td>{f(a)}</td><td><b>{f(b)}</b></td></tr>"
    zl = "Altman Z″" + (" (estimated)" if sres["z_estimated"] else "")
    read = "".join(f"<li>{escape(t)}</li>" for t in stress_text(sres))
    chg = sres["action_s"] != sres["action"]
    st.markdown(f"""<div class='panel'><table class='tbl'><thead><tr><th class='l'></th><th>Base</th><th>After a {cut}% fall</th></tr></thead>
<tbody>{_row('EBIT before identified exceptional items', sres['ebit'], sres['ebit_s'], f_cr)}
{_row('Interest expense (fixed)', sres['interest'], sres['interest'], f_cr)}
{_row('Interest coverage', sres['icr'], sres['icr_s'], f_x)}
{_row('Debt / EBITDA', sres['de'], sres['de_s'], f_x)}
{_row(zl, sres['z'], sres['z_s'], f_num)}
<tr><td>CEWS (indicative)</td><td>{sres['score']:.1f} · {escape(sres['band'])}</td><td><b>{sres['score_s']:.1f} · {escape(sres['band_s'])}</b></td></tr>
<tr><td>Proposed action</td><td>{escape(sres['action'])}</td><td><b style='color:{"#B91C1C" if chg else "inherit"}'>{escape(sres['action_s'])}</b></td></tr>
</tbody></table>
<div style='margin-top:10px'><b>What this means for the renewal</b><ul style='margin:4px 0 0 18px'>{read}</ul></div>
<div class='k'>Indicative: EBIT changes are carried into interest coverage, Debt/EBITDA and the EBIT term of Altman Z″.
Earnings-quality and working-capital pillars, the trend penalty and the peers are held at reported values, and tax
effects on retained earnings are ignored, so the true effect may be somewhat larger.</div></div>""", unsafe_allow_html=True)
else:
    st.caption("EBIT is unavailable, so the stress test cannot be run.")

# ---------------------------------------------------------------- data quality and sources
with st.expander("Data quality and sources: what is reported, derived, estimated or unavailable"):
    st_ = d.get("status", {})
    years = d["years"][-2:]
    idx = [len(d["years"]) - 2, len(d["years"]) - 1]
    rows = ""
    for k in ["revenue", "pbt", "interest", "other_income", "exceptional", "ebit", "pat", "cfo", "receivables", "inventory",
              "current_assets", "current_liabilities", "retained_earnings", "total_assets", "total_debt", "book_equity"]:
        vals = "".join(f"<td>{f_cr((d.get(k) or [None] * 99)[j]) if (d.get(k) or [None] * 99)[j] is not None else 'n/a'}"
                       f"<div class='k'>{(st_.get(k) or ['unavailable'] * 99)[j]}</div></td>" for j in idx)
        rows += f"<tr><td>{k.replace('_', ' ')}<div class='k'>{escape(d.get('definitions', {}).get(k, ''))}</div></td>{vals}</tr>"
    st.markdown(f"<div class='panel scroll'><table class='tbl'><thead><tr><th class='l'>Input</th>{''.join(f'<th>{y}</th>' for y in years)}"
                f"</tr></thead><tbody>{rows}</tbody></table><div class='k'>A reported zero is shown as ₹0 cr; a missing value as n/a. "
                f"{escape('; '.join(d.get('fills', [])))}</div></div>", unsafe_allow_html=True)
    zc = res.get("z_check")
    if ind["meta"]["z"]["status"] == E:
        st.markdown(f"**Altman Z″ is estimated** ({escape(ind['meta']['z']['basis'])}). Without the distress pillar the proposed action "
                    f"would be **{zc['action']}** ({'changes' if zc['changes'] else 'unchanged'}).")
    bnm = ind.get("beneish")
    if bnm:
        brow = "".join(f"<tr><td>{k}</td><td>{'n/a' if v['value'] is None else f_num(v['value'], 3)}</td><td class='l'>{escape(v['status'])}"
                       f"{' – ' + escape(v['why']) if v['why'] else ''}</td></tr>" for k, v in bnm["indices"].items())
        rel = "reliable" if bnm["reliable"] else f"not reliable ({escape(bnm['reason'])}); excluded from scoring"
        st.markdown(f"<div class='panel'><b>Beneish M-score audit:</b> M = {f_num(bnm['M'])} · {rel}<table class='tbl'>{brow}</table>"
                    f"<div class='k'>{escape(' '.join(bnm['adaptations']))}</div></div>", unsafe_allow_html=True)
    st.markdown(f"Receivable days: {escape(ind['meta']['rec_days']['basis'])}; inventory days: {escape(ind['meta']['inv_days']['basis'])}. "
                f"CFO/PAT: {escape(ind['meta']['cfo_pat']['basis'])}" +
                (f" (3-year profit {f_cr(ind['pat_cum3'])}, operating cash flow {f_cr(ind['cfo_cum3'])})" if ind.get('pat_cum3') is not None else ""))
    if d.get("quarters"):
        q = pd.DataFrame(d["quarters"])[["quarter", "other_income", "run_rate", "excess", "identified"]]
        st.markdown("Quarterly other income used to identify exceptional items:")
        st.dataframe(q.round(0), hide_index=True, use_container_width=True)

with st.expander("Evidence behind the credit note"):
    ev = pd.DataFrame([{"Metric": e["metric"], "Company": e["company"], "Period": e["period"], "Value": round(e["value"], 2),
                        "Unit": e["unit"], "Status / basis": f"{e.get('status') or ''} {e.get('basis') or ''}".strip()} for e in note["evidence"]])
    st.dataframe(ev, hide_index=True, use_container_width=True)
    if note.get("ai_prompt"):
        st.code(note["ai_prompt"], language="json")

with st.expander("Workings: yearly history"):
    hist = pd.DataFrame([{"Year": h["year"], "Coverage": f"{h['coverage'] * 100:.0f}%",
                          **{PILLAR_LABEL[p]: (None if h["pillars"][p] is None else round(h["pillars"][p], 1)) for p in PILLARS},
                          "Base": None if h["base"] is None else round(h["base"], 1), "Penalty": h["penalty"],
                          "CEWS": None if h["score"] is None else round(h["score"], 1), "Band": h["band_base"],
                          "Trend note": h.get("penalty_note")} for h in res["history"]])
    st.dataframe(hist, hide_index=True, use_container_width=True)
    if ind.get("z") is not None:
        st.markdown(f"Altman Z″ = 6.56×{f_num(ind['z_x1'], 3)} + 3.26×{f_num(ind['z_x2'], 3)} + 6.72×{f_num(ind['z_x3'], 3)} + "
                    f"1.05×{f_num(ind['z_x4'], 3)} = **{f_num(ind['z'])}**")

st.download_button("Download calculations (Excel)", build_excel(res, note),
                   file_name=f"CEWS_{name.replace(' ', '_')}_{res['year']}.xlsx",
                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")
st.markdown("<div style='color:#8C97A6;font-size:12px;margin-top:8px'>Figures in ₹ crore. Thresholds: Altman Z″ (2.6 / 1.1), "
            "Beneish (−2.22 / −1.78), Sloan accruals, common lending covenants. Decision support only, not lending advice.</div>",
            unsafe_allow_html=True)
