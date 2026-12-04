#!/usr/bin/env python3
"""Normalise a raw_data.xlsx to the house format BEFORE it becomes seed/raw_data.xlsx:
  * duplicate dates removed (policy = config dataset.dedupe_policy; "first" = what the original 15092026.R does)
  * rows sorted by date
  * every date is a real Excel date shown as dd/mm/yyyy (the format of the user's own file)
  * numbers typed as text ('6121.70') become real numbers; empty value cells become the text NA
Values themselves are never changed.
  python scripts/clean_raw_data.py IN.xlsx --out seed/raw_data.xlsx --report docs/clean_report.json
"""
import argparse, datetime as dt, json, sys
from pathlib import Path
from openpyxl import Workbook, load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ingest.common import load_config  # noqa: E402
from ingest.merge import DATE_NUMBER_FORMAT, normalize_sheet  # noqa: E402

ap = argparse.ArgumentParser(); ap.add_argument("xlsx"); ap.add_argument("--out", default=None); ap.add_argument("--report", default=None)
a = ap.parse_args()
policy = load_config()["dataset"]["dedupe_policy"]
src = load_workbook(a.xlsx).worksheets[0]
rows = list(src.iter_rows(values_only=True))
header, body = list(rows[0]), [list(r) for r in rows[1:] if r and r[0] is not None]
by_date, dropped = {}, []
for i, r in enumerate(body):
    d = r[0].date() if isinstance(r[0], dt.datetime) else r[0]
    if d in by_date:
        dropped.append(str(d))
        if policy == "first":
            continue
    by_date[d] = r
wb = Workbook(); ws = wb.active; ws.title = src.title
ws.append(header)
for d in sorted(by_date):
    r = by_date[d]; r[0] = dt.datetime(d.year, d.month, d.day); ws.append(r)
fix = normalize_sheet(ws, DATE_NUMBER_FORMAT)
out = a.out or a.xlsx
wb.save(out)
rep = {"source": Path(a.xlsx).name, "rows_before": len(body), "rows_after": len(by_date), "duplicate_dates_removed": len(dropped),
       "duplicates_kept": f"{policy} occurrence per date", "first_date": str(min(by_date)), "last_date": str(max(by_date)),
       "date_number_format": DATE_NUMBER_FORMAT, **fix}
if a.report:
    Path(a.report).write_text(json.dumps(rep, indent=2))
print(json.dumps(rep))
