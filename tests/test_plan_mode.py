import datetime as dt, json, os, subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from plan_mode import plan, version_wib_date
U = dt.timezone.utc
P = dict(repo="me/x", expected_repo="me/x", ref="main", default_branch="main", allow_hosted_full=True)
FRI_AM = dt.datetime(2026, 12, 4, 2, 23, tzinfo=U)        # Fri 09:23 WIB (morning cron)
THU = dt.datetime(2026, 12, 3, 2, 23, tzinfo=U)


def test_friday_runs_daily_first_then_sharded_full():
    r = plan("schedule", {}, FRI_AM, **{**P, "allow_hosted_full": False, "full_shards": 36})
    assert (r["strategy"], r["mode"], r["run_job"], r["full_jobs"], r["shards"]) == ("daily+sharded", "DAILY", True, True, 36)
    assert r["matrix"] == list(range(1, 37)) and r["dry_run"] is False


def test_other_days_are_daily_only_and_cheap():
    for day in range(1, 4):                                   # Mon..Wed ; Thu ; Sat
        r = plan("schedule", {}, FRI_AM - dt.timedelta(days=day), **{**P, "full_shards": 36})
        assert (r["strategy"], r["run_job"], r["full_jobs"], r["matrix"], r["timeout"]) == ("daily", True, False, [], 120)
    r = plan("schedule", {}, FRI_AM + dt.timedelta(days=1), **{**P, "full_shards": 36})
    assert r["strategy"] == "daily"


def test_full_at_most_once_per_friday():
    r = plan("schedule", {}, FRI_AM + dt.timedelta(hours=9), **{**P, "full_shards": 36}, last_full_date=dt.date(2026, 12, 4))
    assert r["strategy"] == "daily" and any("already ran today" in n for n in r["notes"])
    r = plan("schedule", {}, FRI_AM + dt.timedelta(hours=9), **{**P, "full_shards": 36}, last_full_date=dt.date(2026, 11, 27))
    assert r["strategy"] == "daily+sharded"


def test_delayed_run_still_uses_wib_day():
    late_fri = dt.datetime(2026, 12, 4, 16, 59, tzinfo=U)    # 23:59 WIB Friday (very late) -> still Friday
    assert plan("schedule", {}, late_fri, **{**P, "full_shards": 4})["full_jobs"] is True
    sat_wib = dt.datetime(2026, 12, 4, 17, 5, tzinfo=U)      # 00:05 WIB Saturday: not Friday anymore
    assert plan("schedule", {}, sat_wib, **{**P, "full_shards": 4})["full_jobs"] is False


def test_manual_defaults_to_dry_run_and_respects_mode():
    r = plan("workflow_dispatch", {"mode": "FULL"}, THU, **P)
    assert r["mode"] == "FULL" and r["strategy"] == "monolith" and r["dry_run"] is True
    r = plan("workflow_dispatch", {"mode": "FULL", "dry_run": "false"}, THU, **{**P, "full_shards": 8})
    assert (r["strategy"], r["run_job"], r["full_jobs"], r["dry_run"]) == ("sharded", False, True, False)
    assert plan("workflow_dispatch", {"mode": "DAILY", "dry_run": "false"}, THU, **P)["dry_run"] is False


def test_wrong_repo_or_branch_guards():
    assert plan("schedule", {}, THU, **{**P, "repo": "fork/x"})["ok"] is False
    assert plan("schedule", {}, THU, **{**P, "expected_repo": ""})["ok"] is False
    r = plan("workflow_dispatch", {"mode": "DAILY", "dry_run": "false"}, THU, **{**P, "ref": "feature"})
    assert r["dry_run"] is True and r["ok"]


def test_strategies_without_shards():
    Q = {**P, "allow_hosted_full": False}
    r = plan("schedule", {}, FRI_AM, **Q)
    assert (r["strategy"], r["run_job"], r["full_jobs"], r["full_skipped"]) == ("skipped", True, False, True)
    r = plan("schedule", {}, FRI_AM, **{**Q, "full_runner": "my-vps"})
    assert (r["strategy"], r["mode"], r["runner"], r["timeout"], r["matrix"]) == ("monolith", "FULL", "my-vps", 7000, [])
    assert plan("schedule", {}, FRI_AM, **{**Q, "full_runner": "my-vps", "full_shards": 8})["strategy"] == "daily+sharded"
    assert plan("workflow_dispatch", {"mode": "FULL"}, FRI_AM, **Q)["ok"] is False


def test_bad_shard_counts_are_rejected():
    for n in (1, 101, 500):
        assert plan("schedule", {}, FRI_AM, **{**P, "allow_hosted_full": False, "full_shards": n})["ok"] is False


def test_daily_never_allows_full_fallback_on_hosted():
    assert plan("schedule", {}, THU, **P)["allow_daily_fallback"] is False


def test_version_id_to_wib_date():
    assert version_wib_date("20261204T200000Z-99") == dt.date(2026, 12, 5)      # 20:00 UTC = 03:00 WIB next day
    assert version_wib_date("unknown") is None and version_wib_date(None) is None


def test_cli_falls_back_to_config_repository_when_variable_missing(tmp_path):
    """Root cause of every failed scheduled run Oct-Dec 2026: EXPECTED_REPOSITORY was never set -> plan exited 1 daily."""
    cfg = json.loads((ROOT / "config/pipeline.json").read_text())
    out = tmp_path / "out"
    env = {**os.environ, "GITHUB_EVENT_NAME": "schedule", "GITHUB_REPOSITORY": cfg["repository"], "EXPECTED_REPOSITORY": "",
           "GITHUB_REF_NAME": "main", "DEFAULT_BRANCH": "main", "GITHUB_OUTPUT": str(out), "FULL_SHARDS": "", "LAST_FULL_VERSION": ""}
    r = subprocess.run([sys.executable, str(ROOT / "scripts/plan_mode.py")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    o = dict(l.split("=", 1) for l in out.read_text().splitlines())
    assert o["ok"] == "true" and o["run_job"] == "true"
    env["GITHUB_REPOSITORY"] = "someone/fork"
    assert subprocess.run([sys.executable, str(ROOT / "scripts/plan_mode.py")], env=env, capture_output=True, text=True).returncode == 1
