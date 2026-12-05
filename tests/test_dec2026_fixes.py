"""Tests for the Dec 2026 audit fixes (no network):
  * Investing dates are parsed in the order of THAT page (US page: month first) - no silent day/month swap
  * splice=auto writes the source value as is when it is the same series as the stored history (no chain drift)
  * every new value has the column's own decimals (no 4204.421377145442), dates are real dates shown dd/mm/yyyy
  * a missing chain base re-bases instead of writing NA forever; a rejected main source falls back to its alternate
  * the seed is the user's own raw_data.xlsx (through 3 Dec 2026) in the house format
"""
import copy
import datetime as dt
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from ingest.common import PARTIAL_SUCCESS, SUCCESS, WIB, ProviderError, load_config  # noqa: E402
from ingest.merge import read_state  # noqa: E402
from ingest.providers import web  # noqa: E402
from ingest.run_ingest import run_ingest  # noqa: E402
from test_ingest import FakeIdx, idx_days  # noqa: E402

CFG = load_config()
SEED = ROOT / "seed" / "raw_data.xlsx"
LAST = dt.date(2026, 12, 3)
D = dt.date(2026, 12, 4)
NOW = dt.datetime(2026, 12, 7, 10, 0, tzinfo=WIB)          # Monday morning: Friday 4 Dec is final for every source


@pytest.fixture(scope="module")
def seed_state():
    return read_state(SEED, CFG["dataset"]["dedupe_policy"])


@pytest.fixture()
def wx(tmp_path):
    x = tmp_path / "raw_data.xlsx"
    shutil.copy2(SEED, x)
    return x


def registry(by, scales=None, bump=1.0123456789, noisy=(), broken=(), drop_last=(), extra=None):
    """Sources = stored history x scale (1.0 = same series as Bloomberg) plus one new print on D."""
    scales = scales or {}
    out = {}
    for c, sp in CFG["instruments"].items():
        if sp["provider"] == "idx_index":
            continue
        hist = pd.Series({d: r[c] for d, r in by.items() if r.get(c) is not None and d >= LAST - dt.timedelta(days=80)}).sort_index()
        k = scales.get(c, 1.0)
        s = hist * k
        if c in noisy:
            s = s * pd.Series([1 + (0.03 if i % 2 else -0.03) for i in range(len(s))], index=s.index)
        if c in drop_last:
            s = s[[d < LAST for d in s.index]]
        s.loc[D] = float(hist.iloc[-1]) * k * (bump if sp.get("transform") != "diff" else 1) + (0.0123456 if sp.get("transform") == "diff" else 0)
        out[c] = s
    if extra:
        out.update(extra)

    def make(provider):
        def fn(col, spec, ctx):
            if (col, provider) in broken or col in broken and provider == CFG["instruments"][col]["provider"]:
                raise ProviderError("simulated outage")
            key = (col, provider)
            return out[key] if key in out else out[col]
        return fn
    return {p: make(p) for p in ("investing", "sheet_csv", "mpoc", "westmetall", "phei", "yahoo", "stooq")}


def ingest(wx, by, cfg=None, **kw):
    idx = FakeIdx(idx_days(LAST, by, [D], bump=1.0012345))
    return run_ingest(str(wx), cfg or CFG, {}, lambda: idx, {"http": None, "phei_store": None}, registry(by, **kw), NOW)


# ------------------------------------------------------------------ seed = user's raw_data.xlsx, house format
def test_seed_is_users_file_clean_and_in_house_format(seed_state):
    assert seed_state["last_date"] == LAST and seed_state["n_dup"] == 0
    ws = load_workbook(SEED, read_only=False).worksheets[0]
    fmts = {ws.cell(r, 1).number_format for r in range(2, ws.max_row + 1)}
    assert fmts == {"dd/mm/yyyy"}
    txt = [c.value for row in ws.iter_rows(min_row=2) for c in row[1:] if isinstance(c.value, str) and c.value != "NA"]
    assert txt == []                                                    # no numbers stored as text
    assert seed_state["by_date"][LAST]["JCI Index"] == pytest.approx(5413.13)


def test_seed_models_are_shipped_for_the_first_run():
    for f in ("All_Markov_Models.rds", "JointDistribution_Model.rds"):
        assert (ROOT / "seed" / f).stat().st_size > 1_000_000


# ------------------------------------------------------------------ dates
def test_investing_us_page_numeric_dates_are_month_first():
    html = ("<table><tr><th>Date</th><th>Price</th></tr>" +
            "".join(f"<tr><td>{d}</td><td>{v}</td></tr>" for d, v in
                    [("10/09/2026", "4,195.59"), ("10/08/2026", "4,133.63"), ("10/07/2026", "4,110.89"), ("10/06/2026", "4,164.08"), ("10/05/2026", "4,140.50")]) +
            "</table>")
    s = web.parse_investing(html, ".", "mdy")
    assert dt.date(2026, 10, 9) in s.index and dt.date(2026, 9, 10) not in s.index
    assert s[dt.date(2026, 10, 9)] == 4195.59
    sid = web.parse_investing(html.replace(".", "#").replace(",", ".").replace("#", ","), ",", "dmy")       # Indonesian page: same text means 10 September
    assert dt.date(2026, 9, 10) in sid.index


def test_every_investing_url_declares_its_date_order():
    for c, sp in CFG["instruments"].items():
        if sp["provider"] == "investing":
            assert sp["date_order"] == ("dmy" if sp["decimal"] == "," else "mdy"), c
            for f in sp.get("fallbacks", []):
                assert f["date_order"] == ("dmy" if f["decimal"] == "," else "mdy"), c


def test_appended_rows_are_real_dates_dd_mm_yyyy_and_real_numbers(wx, seed_state):
    r = ingest(wx, seed_state["by_date"])
    assert r.status in (SUCCESS, PARTIAL_SUCCESS) and r.new_dates == [D.isoformat()], (r.status, r.reason)
    ws = load_workbook(wx).worksheets[0]
    last_row = list(ws.iter_rows(min_row=ws.max_row, max_row=ws.max_row))[0]
    assert isinstance(last_row[0].value, dt.datetime) and last_row[0].value.date() == D
    assert last_row[0].number_format == "dd/mm/yyyy"
    assert all(isinstance(c.value, (int, float)) or c.value == "NA" for c in last_row[1:])
    assert {ws.cell(i, 1).number_format for i in range(2, ws.max_row + 1)} == {"dd/mm/yyyy"}


# ------------------------------------------------------------------ values
def test_same_series_is_written_as_is_and_rounded_like_history(wx, seed_state):
    by = seed_state["by_date"]
    r = ingest(wx, by)
    row = read_state(wx)["by_date"][D]
    # XAU: same level as Bloomberg -> the source value itself, 2 decimals like the history
    assert r.instruments["XAU Curncy"].diag["splice_used"] == "level"
    assert row["XAU Curncy"] == round(by[LAST]["XAU Curncy"] * 1.0123456789, 2)
    # yields keep their 3 decimals; JCI 2 decimals (IDX sends 3, the user's Bloomberg rows have 2); stocks integers
    assert row["GTIDR1Y Govt"] == round(by[LAST]["GTIDR1Y Govt"] + 0.0123456, 3)
    assert row["JCI Index"] == round(by[LAST]["JCI Index"] * 1.0012345, 2)
    assert float(row["BBCA IJ EQUITY"]).is_integer()
    # nothing anywhere has more decimals than the column's history
    for c, v in row.items():
        if v is not None:
            assert len(repr(float(v)).split(".")[1].rstrip("0")) <= 4, (c, v)


def test_different_vendor_scale_is_chained_and_rounded(wx, seed_state):
    by = seed_state["by_date"]
    r = ingest(wx, by, scales={"XAU Curncy": 1.037})
    assert r.instruments["XAU Curncy"].diag["splice_used"] == "chain_return"
    v = read_state(wx)["by_date"][D]["XAU Curncy"]
    assert v == round(by[LAST]["XAU Curncy"] * 1.0123456789, 2)            # stored level x source return, 2 decimals


def test_missing_chain_base_rebases_instead_of_NA_forever(wx, seed_state):
    by = seed_state["by_date"]
    # PHEI history does not cover the seed's last date (3 Dec): only 4 Dec is known
    phei_only_new = pd.Series({D: 113.9})
    r = ingest(wx, by, extra={("IBPRCPI Index", "phei"): phei_only_new})
    assert "IBPRCPI Index" not in r.na_written
    assert read_state(wx)["by_date"][D]["IBPRCPI Index"] == by[LAST]["IBPRCPI Index"]     # first day repeats the last level
    assert any("IBPRCPI Index: chain re-based" in w for w in r.warnings)


def test_rejected_main_source_falls_back_to_alternate(wx, seed_state):
    by = seed_state["by_date"]
    hist = pd.Series({d: rr["USDIDR BGN Curncy"] for d, rr in by.items() if d >= LAST - dt.timedelta(days=80)}).sort_index()
    good = hist.copy(); good.loc[D] = 18450.0
    r = ingest(wx, by, noisy=("USDIDR BGN Curncy",), scales={"USDIDR BGN Curncy": 1.05},
               extra={("USDIDR BGN Curncy", "sheet_csv"): good})
    u = r.instruments["USDIDR BGN Curncy"]
    assert u.provider == "sheet_csv" and not u.status.startswith("FAILED"), (u.status, u.detail)
    assert read_state(wx)["by_date"][D]["USDIDR BGN Curncy"] == 18450
    assert any("used alternate#1 sheet_csv" in w for w in r.warnings)


# ------------------------------------------------------------------ cleaning a raw_data.xlsx like the user's
def test_clean_raw_data_dedupes_first_sorts_and_formats(tmp_path):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active
    ws.append(["Dates", "JCI Index"])
    ws.append([dt.datetime(2026, 9, 16), 6436.853]); ws.append([dt.datetime(2026, 9, 17), 6444.854])
    ws.append([dt.datetime(2026, 9, 16), 1.0]); ws.append([dt.datetime(2026, 9, 18), "6441.16"]); ws.append([dt.datetime(2026, 9, 21), None])
    for r in range(2, 7):
        ws.cell(r, 1).number_format = "mm-dd-yy"
    p = tmp_path / "in.xlsx"; wb.save(p)
    out = tmp_path / "out.xlsx"
    r = subprocess.run([sys.executable, str(ROOT / "scripts/clean_raw_data.py"), str(p), "--out", str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    ws2 = load_workbook(out).worksheets[0]
    rows = [(c[0].value.date(), c[1].value, c[0].number_format) for c in ws2.iter_rows(min_row=2)]
    assert rows == [(dt.date(2026, 9, 16), 6436.853, "dd/mm/yyyy"), (dt.date(2026, 9, 17), 6444.854, "dd/mm/yyyy"),
                    (dt.date(2026, 9, 18), 6441.16, "dd/mm/yyyy"), (dt.date(2026, 9, 21), "NA", "dd/mm/yyyy")]


def test_dedupe_policy_matches_the_original_script():
    # the stored models were estimated with the ORIGINAL 15092026.R, which keeps the FIRST row of a duplicated date
    assert CFG["dataset"]["dedupe_policy"] == "first"


def test_lagging_source_without_print_for_last_day_is_carried_not_failed(wx, seed_state):
    """Live 5 Dec: MPOC still showed 1 Dec as newest print while the seed ends 3 Dec. That is 'not published yet', not a wrong
    series: no NA and no FAILED (tail-carry rules apply); the chain resumes once MPOC prints a day on/after the last stored day."""
    by = seed_state["by_date"]
    olds = sorted(d for d in by if d < LAST and by[d].get("KO1 Comdty") not in (None, by[LAST]["KO1 Comdty"]))
    old = olds[-1]
    r = ingest(wx, by, extra={("KO1 Comdty", "mpoc"): pd.Series({old: 4000.0})})
    k = r.instruments["KO1 Comdty"]
    assert not k.status.startswith("FAILED"), (k.status, k.detail)
    assert "KO1 Comdty" not in r.na_written
    assert "waiting_for_source" in k.diag


def test_idx_anchor_tolerates_vendor_rounding_of_the_last_digit():
    # Bloomberg JCI 3 Dec 5413.13 vs IDX 5413.136 (rounds to 5413.14) must not block the whole daily update
    from ingest.merge import rel_diff
    assert rel_diff(5413.14, 5413.13) <= CFG["dataset"]["anchor_rel_tolerance"]
    assert rel_diff(5450.0, 5413.13) > CFG["dataset"]["anchor_rel_tolerance"]


def test_morning_run_brings_every_close_of_the_previous_weekday():
    """Owner request (5 Dec 2026): compute overnight, model ready in the morning. The 06:37 WIB run must finalise the previous
    weekday for EVERY required column (no column may push the row to the next day), and a 16:37 WIB run cannot finalise today."""
    from ingest.run_ingest import eligible_date
    lags = [sp["final_lag_hours_wib"] for sp in CFG["instruments"].values() if sp.get("required")]
    sat_0637 = dt.datetime(2026, 12, 5, 6, 37, tzinfo=ZoneInfo("Asia/Jakarta"))
    assert min(eligible_date(sat_0637, l) for l in lags) == dt.date(2026, 12, 4)          # Friday's row, complete
    fri_1637 = dt.datetime(2026, 12, 4, 16, 37, tzinfo=ZoneInfo("Asia/Jakarta"))
    assert min(eligible_date(fri_1637, l) for l in lags) == dt.date(2026, 12, 3)


def test_full_runs_on_the_saturday_run_that_brings_fridays_close():
    sys.path.insert(0, str(ROOT / "scripts"))
    from plan_mode import plan
    assert CFG["full_pipeline_weekday_wib"] == 6
    P = dict(repo="me/x", expected_repo="me/x", ref="main", default_branch="main", full_shards=36, full_weekday=6)
    sat = dt.datetime(2026, 12, 4, 23, 37, tzinfo=dt.timezone.utc)           # 06:37 WIB Saturday
    assert plan("schedule", {}, sat, **P)["strategy"] == "daily+sharded"
    assert plan("schedule", {}, sat - dt.timedelta(days=1), **P)["strategy"] == "daily"
    assert plan("schedule", {}, sat + dt.timedelta(hours=10), **P, last_full_date=dt.date(2026, 12, 5))["strategy"] == "daily"
