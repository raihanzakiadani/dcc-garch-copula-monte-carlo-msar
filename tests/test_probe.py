import datetime as dt, sys
from pathlib import Path
import pandas as pd
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import test_ingest as T
from ingest.common import ProviderError
from ingest.probe import probe, to_markdown

HEADER = T.read_state(T.SEED)["header"]
NOW = T.at(2026, 10, 12)


class Web:
    def get_text(self, url):
        return (T.FIX / "phei_indobex.html").read_text(encoding="utf-8")


def fake_registry(fail=()):
    def mk(p):
        def fn(col, spec, ctx):
            if col in fail:
                raise ProviderError("blocked by Cloudflare")
            return pd.Series([1.0, 2.0], index=[dt.date(2026, 10, 7), dt.date(2026, 10, 8)])
        return fn
    return {p: mk(p) for p in ("yahoo", "stooq", "westmetall", "investing", "mpoc", "sheet_csv", "phei")}


LASTD = T.read_state(T.SEED)["last_date"]


def idx_days_all():
    by = T.read_state(T.SEED)["by_date"]; last = max(by)
    return T.idx_days(last, by, [dt.date(2026, 10, 9), dt.date(2026, 10, 12)])


def test_probe_reports_ok_and_failures_without_leaking_secrets():
    rows = probe(T.CFG, HEADER, {}, lambda: T.FakeIdx(idx_days_all()), Web(), fake_registry(fail=["XAU Curncy"]), NOW, flare_check=lambda: (True, "ready"))
    by = {r["source"]: r for r in rows}
    assert by["JCI Index"]["ok"] and by["JCI Index"]["last_date"] == "2026-10-12"
    stock = next(r for r in rows if r["provider"] == "idx_stock")
    assert stock["ok"] and "of 71 codes" in stock["note"]
    assert by["XAU Curncy"]["ok"] is False and "Cloudflare" in by["XAU Curncy"]["error"]
    assert by["IBPRCPI Index"]["ok"] and by["IBPRCPI Index"]["last_value"] == 114.5095           # parsed from the REAL saved PHEI page
    md = to_markdown(rows)
    assert "FAIL" in md and "sources OK" in md


def test_probe_idx_down_is_reported_not_raised():
    rows = probe(T.CFG, HEADER, {}, lambda: T.FakeIdx({}, fail=True), Web(), fake_registry(), NOW, flare_check=lambda: (True, "ready"))
    assert any(r["provider"] == "idx" and not r["ok"] for r in rows)
    assert all(r["ok"] for r in rows if r["provider"] not in ("idx",))


def test_probe_reports_flaresolverr_down_and_empty_secret_clearly():
    rows = probe(T.CFG, HEADER, {}, lambda: T.FakeIdx(idx_days_all()), Web(), None, NOW, flare_check=lambda: (False, "not reachable (URLError)"))
    by = {r["source"]: r for r in rows}
    assert by["FlareSolverr service"]["ok"] is False and "not reachable" in by["FlareSolverr service"]["error"]
    for src in ("CO1 Comdty", "USDIDR BGN Curncy (alternate 1)"):                 # Yahoo sheet feed: CO1 main, USDIDR last alternate
        assert "SRC_YAHOO_SHEET_CSV is EMPTY" in by[src]["error"] and "Secrets* tab" in by[src]["error"]


def test_probe_shows_whether_each_source_can_bridge_the_gap():
    def reg(oldest):
        def fn(col, spec, ctx):
            return pd.Series([1.0, 2.0], index=[oldest, dt.date(2026, 10, 13)])
        return {p: fn for p in ("investing", "mpoc", "westmetall", "sheet_csv", "phei")}
    ok = probe(T.CFG, HEADER, {"SRC_YAHOO_SHEET_CSV": "x"}, lambda: T.FakeIdx(idx_days_all()), Web(), reg(dt.date(2026, 9, 1)), NOW, flare_check=lambda: (True, "r"), last_date=LASTD)
    short = probe(T.CFG, HEADER, {"SRC_YAHOO_SHEET_CSV": "x"}, lambda: T.FakeIdx(idx_days_all()), Web(), reg(dt.date(2026, 10, 12)), NOW, flare_check=lambda: (True, "r"), last_date=LASTD)
    by = lambda rows: {r["source"]: r for r in rows}
    assert by(ok)["KO1 Comdty"]["gap"].startswith("OK") and by(short)["KO1 Comdty"]["gap"].startswith("TOO SHORT")
    assert by(ok)["JCI Index"]["gap"].startswith("OK: one API call per day") and by(ok)["IBPRCPI Index"]["gap"].startswith("n/a")
    md = to_markdown(short, "info line")
    assert "can it fill the gap?" in md and "TOO SHORT" in md and "info line" in md
