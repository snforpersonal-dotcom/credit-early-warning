# Credit Early-Warning System (CEWS)

A decision-support dashboard for a bank credit analyst who is renewing a corporate loan.
It scores any listed non-financial Indian company from 0 (safe) to 100 (critical), compares it with 2-3 peers, flags problems and recommends an action.

## Files
| File | What it does |
|---|---|
| `app.py` | The dashboard (Streamlit) |
| `engine.py` | All calculations: ratios, Altman Z″, Beneish M, pillar scores, CEWS, peer gap, decision matrix, red flags |
| `screener_reader.py` | Reads a Screener.in "Export to Excel" file |
| `yahoo_reader.py` | Fetches live annual statements from Yahoo Finance |
| `ai_note.py` | AI credit note, and the check that the AI only cites calculated numbers |
| `excel_export.py` | Builds the downloadable calculation file |
| `data/nifty500.csv` | NSE Nifty 500 list (industry of each company), used to pick peers |

## Run on your computer
```
pip install -r requirements.txt
streamlit run app.py
```

## Put it online (Streamlit Community Cloud, free)
1. Create a GitHub repository and upload every file in this folder (keep `data/` and `.streamlit/`).
2. Go to share.streamlit.io, sign in with GitHub, click "Create app", choose the repository, and set the main file to `app.py`.
3. Optional AI note: in the app's Settings > Secrets, add
   `ANTHROPIC_API_KEY = "your-key"`
   Without a key the app shows a rule-based note instead.
