#!/usr/bin/env python3
"""Accuracy test against the user's own Bloomberg rows (read-only, nothing is published).

Cuts the last N weekdays off a COPY of seed/raw_data.xlsx, lets the real ingestion fill them again from the live sources,
then compares every refilled cell with the value the user typed from Bloomberg.
  python scripts/compare_ingest.py --seed seed/raw_data.xlsx --days 5 --phei-store work/phei_history.csv --out work/compare.json
Exit code is always 0 (it is a report); the Markdown table goes to stdout and the job summary.
"""
import argparse, datetime as dt, json, os, shutil, statistics, sys, tempfile
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ingest.common import load_config  # noqa: E402
from ingest.merge import read_state  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", default=str(ROOT / "seed/raw_data.xlsx"))
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--phei-store", default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    cfg = load_config()
    truth = read_state(a.seed, cfg["dataset"]["dedupe_policy"])
    cut = sorted(truth["by_date"])[-a.days:]
    tmp = Path(tempfile.mkdtemp()) / "raw_data.xlsx"
    shutil.copy2(a.seed, tmp)
    wb = load_workbook(tmp); ws = wb.worksheets[0]
    for r in range(ws.max_row, 1, -1):
        v = ws.cell(r, 1).value
        if isinstance(v, dt.datetime) and v.date() in cut:
            ws.delete_rows(r)
    wb.save(tmp)

    from ingest.http import WebClient
    from ingest.run_ingest import run_ingest
    res = run_ingest(str(tmp), cfg, ctx_extra={"http": WebClient(), "phei_store": a.phei_store})
    got = read_state(tmp, cfg["dataset"]["dedupe_policy"])["by_date"]
    cols = [c for c in truth["header"][1:]]
    macro = [c for c in cols if c in cfg["instruments"]]
    stocks = [c for c in cols if c not in cfg["instruments"]]
    rows, eq_exact, eq_n, eq_bad = [], 0, 0, []
    for c in macro:
        diffs, cells = [], []
        for d in cut:
            t, g = truth["by_date"][d].get(c), (got.get(d) or {}).get(c, "missing row")
            cells.append(f"{d:%d/%m}: {t} vs {g}")
            if isinstance(t, float) and isinstance(g, float) and t:
                diffs.append(abs(g / t - 1) * 100 if cfg["instruments"][c].get("transform") != "diff" else abs(g - t))
        diag = res.instruments[c].diag if c in res.instruments else {}
        ir = res.instruments.get(c)
        rows.append({"instrument": c, "status": (f"{ir.status} {ir.detail[:90]}".strip() if ir else "?"),
                     "splice": diag.get("splice_used", "level_exact" if cfg["instruments"][c]["provider"] == "idx_index" else ""),
                     "max_diff": round(max(diffs), 4) if diffs else None, "median_diff": round(statistics.median(diffs), 4) if diffs else None,
                     "unit": "pp" if cfg["instruments"][c].get("transform") == "diff" else "%", "cells": cells})
    for c in stocks:
        for d in cut:
            t, g = truth["by_date"][d].get(c), (got.get(d) or {}).get(c)
            if isinstance(t, float):
                eq_n += 1
                if isinstance(g, float) and abs(g - t) < 1e-9:
                    eq_exact += 1
                else:
                    eq_bad.append(f"{c.split()[0]} {d:%d/%m}: {t} vs {g}")
    rep = {"cut_dates": [str(d) for d in cut], "ingest_status": res.status, "ingest_reason": res.reason, "new_dates": res.new_dates,
           "macro": rows, "stocks_exact": f"{eq_exact}/{eq_n}", "stocks_mismatch_examples": eq_bad[:15], "warnings": res.warnings}
    md = [f"## Accuracy vs your Bloomberg rows ({cut[0]:%d/%m/%Y} - {cut[-1]:%d/%m/%Y} refilled from live sources)", "",
          f"ingest status **{res.status}** {res.reason or ''} | refilled: {res.new_dates}", "",
          "| instrument | status | splice | median diff | max diff | Bloomberg vs refilled |", "|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['instrument']} | {r['status']} | {r['splice']} | {r['median_diff']} {r['unit']} | {r['max_diff']} {r['unit']} | {'; '.join(r['cells'])} |")
    md += ["", f"**Stocks (71 IJ EQUITY): exactly equal {eq_exact}/{eq_n} cells.**"] + [f"- {x}" for x in eq_bad[:15]]
    if res.warnings:
        md += ["", "### Warnings"] + [f"- {w}" for w in res.warnings[:20]]
    s = "\n".join(md)
    print(s)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a").write(s + "\n")
    if a.out:
        Path(a.out).write_text(json.dumps(rep, indent=2, default=str))


if __name__ == "__main__":
    main()
