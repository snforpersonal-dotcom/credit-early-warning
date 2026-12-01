"""Excel calculation file: inputs, indicators, sub-scores, pillars and CEWS for the company and each peer."""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from engine import CONFIG

HEAD = Font(bold=True, color="FFFFFF")
FILL = PatternFill("solid", fgColor="06222E")
INPUT_KEYS = ["revenue", "cogs", "sga", "depreciation", "ebit", "interest", "pat", "cfo", "receivables", "inventory",
              "ppe", "investments", "current_assets", "current_liabilities", "total_assets", "total_debt",
              "total_liabilities", "book_equity", "retained_earnings"]
IND_KEYS = ["z_x1", "z_x2", "z_x3", "z_x4", "z", "m", "accruals", "cfo_pat", "icr", "debt_ebitda", "rec_days", "inv_days",
            "rev_g", "pat_g", "cfo_g", "debt_g"]


def _hdr(ws, row, vals):
    for j, v in enumerate(vals, 1):
        c = ws.cell(row=row, column=j, value=v); c.font = HEAD; c.fill = FILL
        c.alignment = Alignment(horizontal="center")


def build_excel(res, data):
    wb = Workbook()
    s = wb.active; s.title = "Summary"
    s.append(["Credit Early-Warning Score - calculation file"]); s["A1"].font = Font(bold=True, size=14)
    rows = [("Company", res["company"]), ("Sector", res["sector"]), ("Peers", ", ".join(res["peers"])),
            ("Latest year", res["history"][-1]["year"]), ("CEWS (0-100)", res["cews"]),
            ("Band from score", res["band_score"]), ("Final band", res["band"]), ("Override", res["override"] or "None"),
            ("Peer average CEWS", res["peer_avg"]), ("Peer gap", res["gap"]), ("Peer position", res["position"]),
            ("Recommended action", res["action"]), ("Data source", data[res["company"]].get("source", ""))]
    for r in rows:
        s.append(list(r))
    s.append([]); s.append(["Weights"]); s.cell(row=s.max_row, column=1).font = Font(bold=True)
    for k, v in CONFIG["weights"].items():
        s.append([k, v])
    s.append([]); s.append(["Thresholds (safe -> 0 risk, danger -> 100 risk)"]); s.cell(row=s.max_row, column=1).font = Font(bold=True)
    for k in ("z", "m", "accruals", "cfo_pat", "icr", "de"):
        s.append([k, CONFIG[k][0], CONFIG[k][1]])
    s.append([]); s.append(["Red flags"]); s.cell(row=s.max_row, column=1).font = Font(bold=True)
    for f in res["flags"]:
        s.append([f["severity"], f["text"], f["scope"], f["peer"]])
    s.column_dimensions["A"].width = 26; s.column_dimensions["B"].width = 60

    for name in [res["company"]] + res["peers"]:
        d = data[name]
        hist = res["history"] if name == res["company"] else res["peer_history"][name]
        ws = wb.create_sheet(name[:28].replace("/", "-"))
        ws.append([f"{name} - inputs (Rs crore), source: {d.get('source', '')}"]); ws["A1"].font = Font(bold=True)
        _hdr(ws, 2, ["Item"] + d["years"])
        for k in INPUT_KEYS:
            ws.append([k] + d[k])
        r0 = ws.max_row + 2
        ws.cell(row=r0, column=1, value="Indicators, sub-scores and CEWS").font = Font(bold=True)
        _hdr(ws, r0 + 1, ["Item"] + [h["year"] for h in hist])
        for k in IND_KEYS:
            ws.append([k] + [h["ind"].get(k) for h in hist])
        for k in hist[0]["ind"].get("beneish", {}) or []:
            ws.append(["beneish_" + k] + [h["ind"].get("beneish", {}).get(k) for h in hist])
        for k in hist[0]["sub"]:
            ws.append(["risk_" + k] + [h["sub"][k] for h in hist])
        for k in hist[0]["pillars"]:
            ws.append(["pillar_" + k] + [h["pillars"][k] for h in hist])
        ws.append(["trend_penalty"] + [h["penalty"] for h in hist])
        ws.append(["CEWS"] + [h["cews"] for h in hist])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
        ws.column_dimensions["A"].width = 24
        for j in range(2, len(d["years"]) + 2):
            ws.column_dimensions[get_column_letter(j)].width = 12
    buf = BytesIO(); wb.save(buf)
    return buf.getvalue()
