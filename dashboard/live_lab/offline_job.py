"""Run the offline harness (``scripts/run_benchmark.sh``) as a background job, so the dashboard stays usable.

The harness times every library call on one dedicated core with no network, inside the pinned ``cipherops-bench``
image. The job does the same steps as the script, in a detached worker that outlives the page. It does not build the
image: Setup puts it on the node (built here or pulled) and ``start`` refuses to run without a verified one.

    ecosystem/jobs/_offline/
        params.json    preset, stack, trials
        status.json    state: starting | running | done | failed | cancelled | stopped; step, total, run_id
        progress.log   the harness output, line by line

Only one runs at a time, and nothing CPU-heavy may run beside it (see ``driver.require_no_offline``).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from live_lab import minimal as _minimal
from live_lab import driver, images
from live_lab import jobs as jb

ACTIVE_STATES = jb.ACTIVE_STATES
ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results"
# The offline harness needs the stack whose liboqs has the FIPS 205 SLH-DSA names (see scripts/run_benchmark.sh).
OFFLINE_STACK = images.OFFLINE_STACK
CONTAINER = "cipherops-offline-run"
PRESETS = {
    "quick": {"config": "configs/quick.yaml", "title": "Quick check", "note": "sizes 20, 60, 200 names · 3 trials"},
    "full": {"config": "configs/scenarios.yaml", "title": "Full run",
             "note": "sizes 50, 500, 5,000 names · repeated trials (long)"},
    "custom": {"config": "configs/scenarios.yaml", "title": "Custom",
               "note": "your own zone sizes, trials, algorithms and queries"},
}
STEP_RE = re.compile(r"STEP\s+(\d+)/(\d+)\s+(.*)")
# Custom run: the Full run's config with the user's settings, written where the container can read it (results is mounted).
CUSTOM_CONFIG = "results/.cipherops-custom-config.yaml"
MODES = ("slh-dsa-mtl", "slh-dsa", "ed25519", "ecdsa-p256", "rsa-2048")
MIN_NAMES, MAX_NAMES, MAX_SIZES = 10, 20_000, 3
MAX_TRIALS, MIN_QUERIES, MAX_QUERIES = 20, 100, 5000
DIRECT_CAP = 1000                 # RRsets that direct SLH-DSA signs per zone and trial; the rest is extrapolated
SLH_DSA_S = 0.6                   # about one direct SLH-DSA-SHA2-128s signature on one core
# The changing-zone test of the Quick check: small enough for small zones and short runs.
CUSTOM_EVOLUTION = {"k": [1, 10], "rounds": [4, 4], "ages": [0, 1, 2]}
CUSTOM_DEFAULTS = {"sizes": [50, 500, 0], "trials": 3, "modes": list(MODES), "queries": 300, "update_test": True}
# Written inside the container (results is a bind mount) so the page can see the stage
# without waiting for Docker to flush the container's stdout.
CONTAINER_PROGRESS = "/work/results/.cipherops-progress.json"
PROGRESS_NAME = ".cipherops-progress.json"
HARNESS_STAGES = 7


def job_dir() -> Path:
    return driver.jobs_dir() / "_offline"


def status() -> dict:
    return driver.offline_status()


def is_running() -> bool:
    return driver.active_offline()


def log_text(tail: int = 6000) -> str:
    """Last ``tail`` characters of the harness log, without reading the whole file.

    The log stays open and grows for the whole run. Reading it all on each page click made
    the Results tab wait on that file.
    """
    path = job_dir() / "progress.log"
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - tail * 4))
            data = fh.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return data[-tail:]


def progress_path() -> Path:
    return RESULTS / PROGRESS_NAME


def clear_progress() -> None:
    try:
        progress_path().unlink()
    except OSError:
        pass


def read_harness_progress(started: float) -> dict | None:
    """The stage file the harness writes, if it belongs to this run."""
    try:
        data = json.loads(progress_path().read_text(encoding="utf-8"))
        updated = float(data.get("updated") or 0)
        step, total = int(data["step"]), int(data["total"])
    except (OSError, json.JSONDecodeError, TypeError, ValueError, KeyError):
        return None
    if total < 1 or step < 1 or updated + 30 < float(started or 0):
        return None
    return {"step": step, "total": total, "title": str(data.get("title") or ""), "updated": updated}


def display_progress(status: dict) -> tuple[float, str]:
    """Bar fraction and label for a running offline job.

    ``status["done"]`` is how many harness stages have *finished*, so it is 0 for the whole
    of stage 1 and the bar used to stay empty. The bar shows the stage that is underway.
    A stage file on the results mount wins over the worker's stdout parse: Docker can hold that
    stdout until the container exits, which left the bar empty for the whole run.
    """
    snap = read_harness_progress(float(status.get("started") or 0))
    total = HARNESS_STAGES
    title = status.get("step") or "running"
    if snap is not None:
        total = max(1, snap["total"])
        current = min(max(snap["step"], 1), total)
        title = snap["title"] or title
    elif "done" in status and status.get("total"):
        total = max(1, int(status.get("total") or 1))
        current = min(max(0, int(status.get("done") or 0)) + 1, total)
    else:
        return 0.0, str(title)
    return min(1.0, current / total), f"Step {current} of {total} · {title}"


def _output_lines(stdout):
    """Yield text lines as soon as a newline arrives.

    A text-mode pipe buffers about 8 KiB before the first line is visible, and Docker may not
    fill that until the command exits. Reading the raw pipe returns whatever has already been
    written. Test doubles that are plain iterators are yielded as they are.
    """
    read = getattr(stdout, "read", None)
    if not callable(read):
        yield from stdout
        return
    pending = b""
    while True:
        chunk = read(4096)
        if not chunk:
            break
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8", "replace")
        pending += chunk
        while True:
            cut = len(pending)
            for sep in (b"\n", b"\r"):
                at = pending.find(sep)
                if at >= 0:
                    cut = min(cut, at)
            if cut == len(pending):
                break
            line = pending[:cut].decode("utf-8", "replace").strip("\r")
            pending = pending[cut + 1:]
            if line:
                yield line + "\n"
    rest = pending.decode("utf-8", "replace").strip("\r")
    if rest:
        yield rest + "\n"


def mark_handled() -> None:
    jb.mark_handled(job_dir())


def run_ids() -> set[str]:
    runs = RESULTS / "runs"
    return {p.name for p in runs.iterdir() if p.is_dir()} if runs.is_dir() else set()


def preset_config(preset: str) -> dict:
    import yaml
    return yaml.safe_load((ROOT / PRESETS[preset]["config"]).read_text(encoding="utf-8"))


def custom_config(settings: dict) -> dict:
    """The config of a Custom run. ``settings``: sizes (up to three numbers of names, 0 = not used), trials, modes,
    queries (per run of the wire model), update_test. Raises ValueError with a plain message.

    Everything else is as in the Full run. A zone of n names has 2n + 5 RRsets; direct SLH-DSA signs at most
    DIRECT_CAP of them per zone and trial, and the rest is extrapolated, as in the Full run."""
    sizes = sorted({int(n) for n in settings.get("sizes") or [] if int(n or 0) > 0})
    if not sizes:
        raise ValueError("Enter at least one zone size.")
    if len(sizes) > MAX_SIZES:
        raise ValueError(f"Choose at most {MAX_SIZES} zone sizes.")
    if sizes[0] < MIN_NAMES or sizes[-1] > MAX_NAMES:
        raise ValueError(f"Each zone size must be between {MIN_NAMES} and {MAX_NAMES:,} names.")
    trials = int(settings.get("trials") or 0)
    if not 1 <= trials <= MAX_TRIALS:
        raise ValueError(f"Trials must be between 1 and {MAX_TRIALS}.")
    modes = [m for m in MODES if m in set(settings.get("modes") or [])]
    if not modes:
        raise ValueError("Choose at least one algorithm.")
    queries = int(settings.get("queries") or 0)
    if not MIN_QUERIES <= queries <= MAX_QUERIES:
        raise ValueError(f"Queries per run must be between {MIN_QUERIES} and {MAX_QUERIES:,}.")
    cfg = preset_config("custom")
    cfg["run_name"] = "custom"
    cfg["trials"] = trials
    cfg["modes"] = modes
    cfg["control"] = "ed25519" if "ed25519" in modes else None     # the noise check needs its own copy of Ed25519
    cfg["datasets"] = [{"name": f"{n}-names", "n_names": n} for n in sizes]
    cfg["direct_sign_limit"] = {f"{n}-names": (DIRECT_CAP if 2 * n + 5 > DIRECT_CAP else None) for n in sizes}
    cfg["full_verify_sample"] = min(int(cfg.get("full_verify_sample") or 64), 2 * sizes[0] + 5)
    cfg.setdefault("wire", {}).setdefault("workload", {})["n_queries"] = queries
    if settings.get("update_test") and {"slh-dsa", "slh-dsa-mtl"} <= set(modes):
        cfg["evolution"] = dict(CUSTOM_EVOLUTION)
    else:
        cfg.pop("evolution", None)
    return cfg


def direct_minutes(cfg: dict) -> float:
    """About how long direct SLH-DSA alone signs in a run, in minutes (0 without it). The rest is much faster."""
    if "slh-dsa" not in cfg["modes"]:
        return 0.0
    signed = [min(2 * d["n_names"] + 5, cfg["direct_sign_limit"].get(d["name"]) or 10**9) for d in cfg["datasets"]]
    ev = cfg.get("evolution") or {}
    per_trial = sum(signed) + sum(k * n for k, n in zip(ev.get("k", []), ev.get("rounds", [])))
    warm_up = int(cfg.get("warmup_trials") or 0) * min(signed)        # the warm-up runs on the smallest zone only
    return (int(cfg["trials"]) * per_trial + warm_up) * SLH_DSA_S / 60


def start(preset: str, *, trials: int | None = None, stack: str = OFFLINE_STACK, custom: dict | None = None) -> None:
    """Launch the harness as a detached worker. Returns at once. ``custom``: the settings of a Custom run."""
    _minimal.refuse('Starting an offline benchmark')
    if preset not in PRESETS:
        raise RuntimeError(f"unknown preset {preset!r}")
    if is_running():
        raise driver.LabBusy("An offline benchmark is already running.")
    driver.require_no_suite()
    driver.require_no_build()
    if driver.active_prepare_tags():
        raise driver.LabBusy("Signing is running in the lab. Wait for it to finish or cancel it first: it would "
                             "share the CPU and distort the timings.")
    if not (driver.ECO / "stacks" / f"{stack}.env").is_file():
        raise RuntimeError(f"missing stack env for {stack}")
    rows = images.status(stack, "offline")
    if not images.ready(rows):
        raise images.ImagesNotReady(images.explain(rows, "offline"))
    config = None
    if preset == "custom":
        import yaml
        text = yaml.safe_dump(custom_config(custom or CUSTOM_DEFAULTS), sort_keys=False)
        (ROOT / CUSTOM_CONFIG).parent.mkdir(parents=True, exist_ok=True)
        (ROOT / CUSTOM_CONFIG).write_text(text, encoding="utf-8")
        config = CUSTOM_CONFIG
    d = job_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "progress.log").write_text("", encoding="utf-8")
    clear_progress()
    params = {"preset": preset, "stack": stack, "trials": trials, "started": time.time(), "config": config}
    jb.write_status(d, {"state": "starting", "preset": preset, "stack": stack, "started": params["started"],
                        "phase": "harness", "step": "Starting the harness", "done": 0, "total": HARNESS_STAGES})
    jb.spawn_worker("live_lab.offline_job", d, params)


def _remove_container() -> None:
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True, creationflags=driver.NO_WINDOW)


def cancel() -> None:
    """Stop the worker and the container it started."""
    _minimal.refuse('Cancelling an offline benchmark')
    st = jb.read_json(job_dir() / "status.json")
    jb.stop_worker(st.get("pid"), wait_s=10, alive=driver.pid_alive)
    _remove_container()
    st = jb.read_json(job_dir() / "status.json") or st
    st.update(state="cancelled", finished=time.time(), handled=True)
    jb.write_status(job_dir(), st)


# ───────────────────────────── worker ─────────────────────────────

def compose_base(stack: str) -> list[str]:
    return ["docker", "compose", "--env-file", str(driver.ECO / "stacks" / f"{stack}.env"),
            "-f", str(ROOT / "docker" / "compose.yml")]


def harness_command(preset: str, trials: int | None, config: str | None = None) -> str:
    """The command run inside the container (one string, as ``scripts/run_benchmark.sh`` passes it)."""
    cmd = f"python3 -m cipherops.runner run --config {config or PRESETS[preset]['config']}"
    return cmd + (f" --trials {int(trials)}" if trials else "")


def _capture(cmd: list[str]) -> str:
    try:
        cp = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=30,
                            creationflags=driver.NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return ""
    return cp.stdout.strip() if cp.returncode == 0 else ""


def run_environment(stack: str) -> dict:
    """What the harness records about where it ran (same values as the shell script)."""
    sha = _capture(["git", "rev-parse", "HEAD"]) or "unknown"
    if _capture(["git", "status", "--porcelain"]):
        sha += "-dirty"
    image = _capture(["docker", "image", "inspect", f"cipherops-bench:{stack}", "--format", "{{.Id}}"]) or "unknown"
    return {"CIPHEROPS_GIT_SHA": sha, "CIPHEROPS_HOST_IMAGE_ID": image,
            "CIPHEROPS_CPUSET": os.environ.get("CIPHEROPS_CPUSET", "2")}


def run(params: dict, *, popen=subprocess.Popen) -> int:
    stack, preset = params["stack"], params["preset"]
    d = job_dir()
    before = run_ids()
    clear_progress()
    st = {"state": "running", "pid": os.getpid(), "preset": preset, "stack": stack, "started": params["started"],
          "phase": "harness", "step": "Starting the harness", "done": 0, "total": HARNESS_STAGES}
    jb.write_status(d, st)
    proc = None

    def stop() -> None:
        if proc is not None and proc.poll() is None:
            proc.terminate()
        _remove_container()

    jb.install_sigterm(stop)
    tail: list[str] = []

    def note(line: str) -> None:
        m = STEP_RE.search(line)
        if m:
            st.update(phase="harness", step=m.group(3).strip(),
                      done=int(m.group(1)) - 1, total=int(m.group(2)))
            jb.write_status(d, st)

    def stream(cmd: list[str], env: dict) -> int:
        nonlocal proc, tail
        log.write("$ " + " ".join(cmd) + "\n")
        log.flush()
        # bufsize=0: a text pipe hides the first lines until ~8 KiB arrives, so the bar never moved.
        proc = popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
                     env=env, creationflags=driver.NO_WINDOW)
        for line in _output_lines(proc.stdout):
            log.write(line)
            log.flush()
            tail = (tail + [line])[-40:]
            note(line)
        return proc.wait()

    code = 1
    try:
        with open(d / "progress.log", "a", encoding="utf-8", errors="replace") as log:
            env = {**os.environ, **run_environment(stack)}
            code = stream(compose_base(stack) + [
                "run", "--rm", "-T", "--name", CONTAINER,
                "-e", "PYTHONUNBUFFERED=1",
                "-e", f"CIPHEROPS_PROGRESS_FILE={CONTAINER_PROGRESS}",
                "bench", harness_command(preset, params.get("trials"), params.get("config")),
            ], env)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        st.update(state="failed", error=str(e)[-1500:], finished=time.time())
        jb.write_status(d, st)
        return 1
    new = sorted(run_ids() - before)
    if code == 0:
        st.update(state="done", finished=time.time(), returncode=0, run_id=new[-1] if new else None)
    else:
        st.update(state="failed", finished=time.time(), returncode=code,
                  error=f"The harness exited with {code}\n{''.join(tail)[-1500:]}")
    jb.write_status(d, st)
    return 0 if code == 0 else 1


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    return run(json.loads(Path(argv[0]).read_text(encoding="utf-8")))


if __name__ == "__main__":
    sys.exit(main())
