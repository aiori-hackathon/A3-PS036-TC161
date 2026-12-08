"""Unit tests for resource-monitor aggregation (no Docker, no rsrcsamp binary required)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cipherops import rsrcmon  # noqa: E402


def test_summarize_peaks_and_labels():
    samples = [
        {"label": "sign_verify", "cpu_pct": 80.0, "rss_bytes": 1000, "hwm_bytes": 1200,
         "cgroup_memory_current": -1, "cgroup_memory_peak": -1, "source": "proc"},
        {"label": "sign_verify", "cpu_pct": 90.0, "rss_bytes": 2000, "hwm_bytes": 2200,
         "cgroup_memory_current": -1, "cgroup_memory_peak": -1, "source": "proc"},
        {"label": "wire_cache", "cpu_pct": 10.0, "rss_bytes": 1500, "hwm_bytes": 2200,
         "cgroup_memory_current": 5000, "cgroup_memory_peak": 6000, "source": "cgroup_v2"},
    ]
    s = rsrcmon.summarize(samples)
    assert s["n_samples"] == 3
    assert s["by_label"]["sign_verify"]["cpu_pct_peak"] == 90.0
    assert s["by_label"]["sign_verify"]["mem_bytes_peak"] == 2000
    assert s["by_label"]["wire_cache"]["mem_bytes_peak"] == 5000  # prefers cgroup current
    assert s["overall"]["cpu_pct_peak"] == 90.0


def test_summarize_weights_by_wall_time_and_keeps_run_order():
    samples = [
        {"label": "zones", "wall_ms": 100.0, "cpu_pct": 50.0, "host_cpu_pct": 10.0,
         "host_mem_total_bytes": 8_000_000_000, "host_mem_available_bytes": 4_000_000_000},
        {"label": "sign_verify", "wall_ms": 1000.0, "cpu_pct": 100.0, "host_cpu_pct": 20.0,
         "host_mem_total_bytes": 8_000_000_000, "host_mem_available_bytes": 3_500_000_000},
        {"label": "sign_verify", "wall_ms": 250.0, "cpu_pct": 20.0, "host_cpu_pct": 5.0,
         "host_mem_total_bytes": 8_000_000_000, "host_mem_available_bytes": 3_800_000_000},
    ]
    s = rsrcmon.summarize(samples)
    assert list(s["by_label"]) == ["zones", "sign_verify"]            # order of first appearance, not alphabetical
    sv = s["by_label"]["sign_verify"]
    assert sv["wall_s"] == 1.25
    assert sv["cpu_seconds"] == 1.05                                   # 1.0 s at 100% + 0.25 s at 20%
    assert sv["cpu_pct_mean"] == 84.0                                  # not the plain mean of 100 and 20
    assert sv["cpu_pct_peak"] == 100.0
    assert s["overall"]["cpu_seconds"] == 1.1
    # Host: 0.1s@10% + 1.0s@20% + 0.25s@5% = 0.2225 busy-seconds / 1.35 s wall
    assert s["overall"]["host_cpu_pct_peak"] == 20.0
    assert s["overall"]["host_mem_available_bytes_min"] == 3_500_000_000
    assert s["overall"]["host_cpu_pct_mean"] == round(100.0 * 0.2225 / 1.35, 3)


def test_memory_in_use_leaves_out_inactive_file_cache():
    row = {"cgroup_memory_current": 300, "cgroup_memory_inactive_file": 180, "cgroup_memory_anon": 100,
           "rss_bytes": 90}
    assert rsrcmon.memory_in_use(row) == (120, "cgroup_working_set")
    assert rsrcmon.memory_in_use({"cgroup_memory_current": 300, "rss_bytes": 90}) == (300, "cgroup_current")
    assert rsrcmon.memory_in_use({"cgroup_memory_current": -1, "rss_bytes": 90}) == (90, "proc_rss")
    agg = rsrcmon.summarize([row])["overall"]
    assert agg["mem_bytes_peak"] == 120 and agg["mem_kind"] == "cgroup_working_set"
    assert agg["mem_anon_bytes_peak"] == 100


def _kernel_text(*, busy: int, idle: int, uptime: float, usage: int | None) -> str:
    """What one `cat` of rsrcmon.KERNEL_FILES prints (abridged)."""
    cgroup = "" if usage is None else (f"usage_usec {usage}\nuser_usec 5\nsystem_usec 5\n"
                                       "5000\nanon 1000\nfile 4000\ninactive_file 3000\n")
    return (f"cpu  {busy} 0 0 {idle} 0 0 0 0 0 0\ncpu0 1 0 0 1 0 0 0 0 0 0\ncpu1 1 0 0 1 0 0 0 0 0 0\nintr 99 1 2\n"
            f"{uptime:.2f} 8852.26\nMemTotal:        8000 kB\nMemFree:  10 kB\nMemAvailable:    6000 kB\n"
            f"Name:\tcat\nCpus_allowed_list:\t0,2-3\n{cgroup}")


def test_lab_sampler_reads_the_kernel_files():
    row = rsrcmon.parse_kernel_files(_kernel_text(busy=100, idle=900, uptime=10.0, usage=1_000_000))
    assert (row["host_cpu_busy"], row["host_cpu_total"], row["cpus_online"], row["cpus_allowed"]) == (100, 1000, 2, 3)
    assert row["host_mem_total_bytes"] == 8000 * 1024 and row["host_mem_available_bytes"] == 6000 * 1024
    assert row["cpu_total_usec"] == 1_000_000 and rsrcmon.memory_in_use(row) == (2000, "cgroup_working_set")
    assert rsrcmon.parse_kernel_files("") is None                       # container not running
    assert "cpu_total_usec" not in rsrcmon.parse_kernel_files(_kernel_text(busy=1, idle=1, uptime=1, usage=None))


def test_lab_sampler_uses_cpu_time_between_polls():
    poll = lambda **k: rsrcmon.parse_kernel_files(_kernel_text(**k))  # noqa: E731
    first = poll(busy=100, idle=900, uptime=10.0, usage=1_000_000)
    second = poll(busy=150, idle=1050, uptime=12.0, usage=2_500_000)
    assert rsrcmon.DockerLabSampler._rate_since_last_poll(second, first)
    assert second["wall_ms"] == 2000.0 and second["cpu_pct"] == 75.0 and second["host_cpu_pct"] == 25.0
    # A restarted container counts from zero again: no CPU % for it on that row, but the host figure stays.
    third = poll(busy=160, idle=1240, uptime=14.0, usage=40_000)
    assert rsrcmon.DockerLabSampler._rate_since_last_poll(third, second)
    assert "cpu_pct" not in third and third["host_cpu_pct"] == 5.0
    assert not rsrcmon.DockerLabSampler._rate_since_last_poll(dict(third), third)


def test_lab_sampler_summary_feeds_the_dashboard(tmp_path: Path, monkeypatch):
    sys.path.insert(0, str(ROOT / "dashboard"))
    from live_lab import compare_hub

    n = {"polls": 0}

    def fake_once(self, container):
        n["polls"] += 1
        return rsrcmon.parse_kernel_files(
            _kernel_text(busy=100 * n["polls"], idle=300 * n["polls"], uptime=n["polls"], usage=500_000 * n["polls"]))

    monkeypatch.setattr(rsrcmon.DockerLabSampler, "_once", fake_once)
    s = rsrcmon.DockerLabSampler(tmp_path / "rsrc_lab_50.jsonl", interval_s=0.01)
    s.start()
    import time
    time.sleep(0.3)
    (tmp_path / "rsrc_lab_50_summary.json").write_text(json.dumps(s.stop()), encoding="utf-8")
    load = compare_hub.suite_load(tmp_path, 50)
    assert load["host_cpu_mean"] == 25.0 and load["work_cpu_mean"] == 50.0 and load["host_cpus"] == 2
    assert load["host_mem_peak"] == 2000 * 1024 and load["work_mem_peak"] == 2000
    assert compare_hub.suite_load(tmp_path, 500) is None                 # a run from before this was recorded


def test_offline_load_is_the_timed_stage_only(tmp_path: Path):
    sys.path.insert(0, str(ROOT / "dashboard"))
    from live_lab import compare_hub

    assert compare_hub.offline_load(tmp_path) is None
    host = {"host_cpu_pct": 8.0, "host_mem_total_bytes": 1000, "host_mem_available_bytes": 900, "wall_ms": 1000.0}
    rows = [{"label": "sign_verify", "cpu_pct": 99.0, "cgroup_memory_current": 80, **host},
            {"label": "report", "cpu_pct": 50.0, "cgroup_memory_current": 200, **host}]   # drawing charts, not crypto
    (tmp_path / "rsrc_summary.json").write_text(json.dumps(rsrcmon.summarize(rows)), encoding="utf-8")
    load = compare_hub.offline_load(tmp_path)
    assert load["work_mem_peak"] == 80 and load["work_cpu_mean"] == 99.0 and load["host_mem_peak"] == 100


def test_benchmark_process_can_import_the_sampler():
    """Regression: the dashboard starts the suite with only dashboard/ on its path, so the sampler never ran."""
    import os
    import subprocess

    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    cp = subprocess.run([sys.executable, "-c", "from live_lab import suite; print(suite.rsrcmon.__name__)"],
                        cwd=ROOT / "dashboard", env=env, capture_output=True, text=True, timeout=120)
    assert cp.stdout.strip() == "cipherops.rsrcmon", cp.stderr[-800:]


def test_load_jsonl(tmp_path: Path):
    p = tmp_path / "s.jsonl"
    p.write_text('{"label":"a","cpu_pct":1}\nnot-json\n{"label":"b","cpu_pct":2}\n', encoding="utf-8")
    rows = rsrcmon.load_jsonl(p)
    assert len(rows) == 2
    assert rows[1]["label"] == "b"


def test_find_sampler_missing(monkeypatch):
    monkeypatch.setattr(rsrcmon, "SAMPLER", "/nonexistent/rsrcsamp")
    monkeypatch.setattr(rsrcmon.shutil, "which", lambda _n: None)
    # Inside the benchmark image the sampler is installed, so "missing" means "none of the candidates can be run".
    monkeypatch.setattr(rsrcmon.os, "access", lambda *_a, **_k: False)
    assert rsrcmon.find_sampler() is None


@pytest.mark.skipif(sys.platform == "win32", reason="rsrcsamp is a Linux /proc + cgroup tool")
def test_rsrcsamp_builds_and_once():
    import os
    import subprocess

    harness = ROOT / "harness"
    if not (harness / "rsrcsamp.c").is_file():
        pytest.skip("no rsrcsamp.c")
    subprocess.run(["make", "-C", str(harness), "rsrcsamp"], check=True, capture_output=True)
    bin_path = harness / "rsrcsamp"
    assert bin_path.is_file()
    cp = subprocess.run(
        [str(bin_path), "--once", "--pid", str(os.getpid()), "--label", "test"],
        capture_output=True, text=True, check=True,
    )
    row = json.loads(cp.stdout.strip().splitlines()[-1])
    assert row["label"] == "test"
    assert "cpu_pct" in row
    assert row["rss_bytes"] > 0
    assert row["cpu_total_usec"] >= 0 and row["cpus_allowed"] >= 1


@pytest.mark.skipif(sys.platform == "win32", reason="rsrcsamp is a Linux /proc + cgroup tool")
def test_rsrcsamp_keeps_every_label_sent_together(tmp_path: Path):
    """Two labels written in one go must both take effect: the second one used to stay unread."""
    import os
    import subprocess
    import time

    harness = ROOT / "harness"
    subprocess.run(["make", "-C", str(harness), "rsrcsamp"], check=True, capture_output=True)
    out = tmp_path / "s.jsonl"
    proc = subprocess.Popen([str(harness / "rsrcsamp"), "--out", str(out), "--interval-ms", "100",
                             "--pid", str(os.getpid()), "--label", "start"], stdin=subprocess.PIPE, text=True)
    time.sleep(0.25)
    proc.stdin.write("LABEL first\nLABEL second\n")
    proc.stdin.flush()
    time.sleep(0.25)
    proc.stdin.write("QUIT\n")
    proc.stdin.flush()
    assert proc.wait(timeout=5) == 0
    labels = [r["label"] for r in rsrcmon.load_jsonl(out)]
    assert labels[0] == "start" and labels[-1] == "second"
    assert "first" not in labels            # it lasted no time at all, so no row carries it
