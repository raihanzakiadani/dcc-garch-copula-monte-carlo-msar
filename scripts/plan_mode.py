#!/usr/bin/env python3
"""Decide what this run does. The day comes from the WIB clock at RUN time (not from the cron string): GitHub often starts
scheduled runs hours late (this repo measured 5-12 h in Oct-Dec 2026), so only the WIB date of the actual start counts.

strategy (what the jobs do):
  daily          DAILY small update only (ingest + DAILY regime filtering + publish), one hosted job          [other days; FULL day once FULL is done]
  daily+sharded  FULL day: the DAILY job runs FIRST (the daily data update is never skipped), THEN the FULL re-estimation
                 split into joint + N shard jobs + merge on GitHub-hosted runners (each job < 6 h)
  sharded        manual FULL (workflow_dispatch mode=FULL): only the sharded FULL jobs
  monolith       FULL in ONE job on a self-hosted runner (FULL_RUNNER_LABEL, limit 5 days) or, if explicitly accepted, hosted
  skipped        scheduled FULL not possible (no shards, no runner) -> DAILY runs and the Summary says "FULL SKIPPED"

FULL runs at most once per FULL day (config full_pipeline_weekday_wib, default Saturday WIB = the run that brings
Friday's close): when the published manifest says the last FULL already happened today, a second
(backup) run that day is DAILY only.
"""
import datetime as dt, json, os, re, sys
from pathlib import Path
from zoneinfo import ZoneInfo

WIB = ZoneInfo("Asia/Jakarta")
MAX_SHARDS = 100          # GitHub matrix limit is 256 jobs; keep a wide safety margin
ROOT = Path(__file__).resolve().parents[1]


def version_wib_date(version_id):
    """'20261204T072134Z-123' (UTC) -> WIB date; anything else -> None."""
    m = re.match(r"^(\d{8}T\d{6})Z", str(version_id or ""))
    if not m:
        return None
    return dt.datetime.strptime(m.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=dt.timezone.utc).astimezone(WIB).date()


def plan(event, inputs, now, repo, expected_repo, ref, default_branch, full_weekday=5,
         full_runner="", allow_hosted_full=False, runner="ubuntu-24.04", full_shards=0, last_full_date=None):
    reasons, ok, full_skipped = [], True, False
    if not expected_repo:
        ok, _ = False, reasons.append("expected repository unknown (repository variable EXPECTED_REPOSITORY and config 'repository' both empty)")
    elif repo != expected_repo:
        ok, _ = False, reasons.append(f"repo {repo} != expected {expected_repo} (fork / copy: nothing runs)")
    wib_now = now.astimezone(WIB)
    wd = wib_now.isoweekday()
    if full_shards and not (2 <= full_shards <= MAX_SHARDS):
        ok, _ = False, reasons.append(f"FULL_SHARDS must be between 2 and {MAX_SHARDS} (got {full_shards})")
        full_shards = 0

    if event == "schedule":
        dry = False
        want_full = wd == full_weekday
        if want_full and last_full_date == wib_now.date():
            want_full = False
            reasons.append(f"FULL already ran today ({last_full_date}); this backup run is DAILY only")
        manual_full = False
    else:
        mode_in = (inputs.get("mode") or "DAILY").upper()
        dry = str(inputs.get("dry_run", "true")).lower() != "false"
        if mode_in not in ("DAILY", "FULL"):
            ok, _ = False, reasons.append(f"invalid mode {mode_in}")
        want_full = manual_full = mode_in == "FULL"

    strategy, mode, use_runner, timeout = "daily", "DAILY", runner, 120
    if want_full:
        if full_shards >= 2:
            strategy, mode = ("sharded", "FULL") if manual_full else ("daily+sharded", "DAILY")
        elif full_runner:
            strategy, mode, use_runner, timeout = "monolith", "FULL", full_runner, 7000      # self-hosted: limit 5 days
        elif allow_hosted_full:
            strategy, mode, timeout = "monolith", "FULL", 350                              # user accepted the 6 h risk
        elif not manual_full:
            strategy, full_skipped = "skipped", True
            reasons.append("FULL_SKIPPED: set FULL_SHARDS (>=2) or config full.default_shards to split FULL into short jobs, "
                           "or FULL_RUNNER_LABEL for a self-hosted runner; ran DAILY only.")
        else:
            ok, _ = False, reasons.append("FULL requested but no FULL_SHARDS / full.default_shards / FULL_RUNNER_LABEL / ALLOW_FULL_ON_HOSTED")
    if ref != default_branch and not dry:
        dry = True
        reasons.append(f"ref {ref} is not default branch {default_branch}: forced DRY RUN (nothing published)")
    full_jobs = strategy in ("sharded", "daily+sharded")
    run_job = strategy != "sharded"
    matrix = list(range(1, full_shards + 1)) if full_jobs else []
    # A DAILY job never silently starts a multi-hour FULL fallback (hosted jobs are cut at 6 h).
    return {"ok": ok, "mode": mode, "strategy": strategy, "run_job": run_job, "full_jobs": full_jobs, "dry_run": dry,
            "full_skipped": full_skipped, "runner": use_runner, "timeout": timeout, "shards": full_shards if full_jobs else 0,
            "matrix": matrix, "allow_daily_fallback": False, "wib_date": wib_now.date().isoformat(), "wib_weekday": wd,
            "last_full_date": last_full_date.isoformat() if last_full_date else None, "notes": reasons}


def _flag(v):
    return str(v).lower() if isinstance(v, bool) else v


if __name__ == "__main__":
    e = os.environ
    cfg = json.loads((ROOT / "config" / "pipeline.json").read_text())
    inputs = json.loads(e.get("INPUTS_JSON", "{}") or "{}")
    try:
        shards = int(e.get("FULL_SHARDS", "").strip() or cfg.get("full", {}).get("default_shards", 0) or 0)
    except ValueError:
        shards = -1
    expected = e.get("EXPECTED_REPOSITORY", "").strip() or cfg.get("repository", "")
    r = plan(e["GITHUB_EVENT_NAME"], inputs, dt.datetime.now(dt.timezone.utc), e["GITHUB_REPOSITORY"], expected,
             e.get("GITHUB_REF_NAME", ""), e.get("DEFAULT_BRANCH", "main"),
             full_weekday=int(cfg.get("full_pipeline_weekday_wib", 6)),
             full_runner=e.get("FULL_RUNNER_LABEL", "").strip(), allow_hosted_full=e.get("ALLOW_FULL_ON_HOSTED", "").lower() == "true",
             runner=e.get("RUNNER_LABEL", "").strip() or "ubuntu-24.04", full_shards=shards,
             last_full_date=version_wib_date(e.get("LAST_FULL_VERSION", "")))
    r["max_parallel"] = int(e.get("FULL_MAX_PARALLEL", "").strip() or cfg.get("full", {}).get("max_parallel", 20))
    print(json.dumps(r))
    with open(e.get("GITHUB_OUTPUT", os.devnull), "a") as fh:
        for k in ("ok", "mode", "strategy", "run_job", "full_jobs", "dry_run", "full_skipped", "runner", "timeout", "shards",
                  "allow_daily_fallback", "max_parallel"):
            fh.write(f"{k}={_flag(r[k])}\n")
        fh.write("matrix=" + json.dumps(r["matrix"]) + "\n")
        fh.write("notes=" + " | ".join(r["notes"]) + "\n")
    with open(e.get("GITHUB_STEP_SUMMARY", os.devnull), "a") as fh:
        fh.write(f"### Plan: {r['strategy']} (WIB {r['wib_date']}, weekday {r['wib_weekday']}, dry_run={r['dry_run']})\n")
        for n in r["notes"]:
            fh.write(f"- {n}\n")
    sys.exit(0 if r["ok"] else 1)
