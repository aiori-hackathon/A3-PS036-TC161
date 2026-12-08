#!/usr/bin/env python3
"""Activate a published release on an idle node. Invoked as root by SSM or the boot service."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request

REPO = Path("/opt/cipherops")
STATE = Path("/var/lib/cipherops")
CONFIG = Path("/etc/cipherops/node.json")
STAGING = Path("/opt/cipherops-staging")
VENVS = Path("/opt/cipherops-venvs")
UNITS = ("cipherops-dashboard", "cipherops-minimal")


def command(*args: str, user: str | None = None, capture: bool = False) -> str:
    argv = ["runuser", "-u", user, "--", *args] if user else list(args)
    cp = subprocess.run(argv, check=True, text=True, stdout=subprocess.PIPE if capture else None)
    return (cp.stdout or "").strip()


def fetch_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=60) as response:
        return json.load(response)


def published_release(repository: str, revision: str) -> dict:
    if revision == "latest":
        tag = fetch_json(f"https://api.github.com/repos/{repository}/releases/latest")["tag_name"]
        if not re.fullmatch(r"deploy-[0-9a-f]{40}", tag):
            raise ValueError(f"Latest GitHub release is not a node release: {tag}")
        revision = tag.removeprefix("deploy-")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Revision must be latest or a full commit SHA")
    manifest = fetch_json(f"https://github.com/{repository}/releases/download/deploy-{revision}/release.json")
    if manifest.get("revision") != revision:
        raise ValueError("Release asset does not match the requested revision")
    return manifest


def active_jobs(repo: Path, *, now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    active = []
    roots = (repo / "ecosystem/jobs", repo / "ecosystem/results/suites")
    for root in roots:
        for path in root.rglob("status.json"):
            status = json.loads(path.read_text(encoding="utf-8"))
            if status.get("state") not in ("starting", "running"):
                continue
            pid = status.get("pid")
            if pid:
                try:
                    os.kill(int(pid), 0)
                except ProcessLookupError:
                    continue
                active.append(str(path))
            elif now - float(status.get("started") or 0) <= 120:
                active.append(str(path))
    return active


def require_idle(repo: Path) -> None:
    jobs = active_jobs(repo)
    containers = command("docker", "ps", "--format", "{{.Names}}\t{{.Image}}", capture=True)
    busy = [line for line in containers.splitlines()
            if line.startswith("eco-") or "cipherops-" in line]
    if jobs or busy:
        raise RuntimeError("Node is busy; stop the lab and wait for jobs before retrying:\n"
                           + "\n".join(jobs + busy))


def health() -> None:
    for _ in range(60):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8501/_stcore/health", timeout=2) as response:
                if response.read().strip() == b"ok":
                    return
        except OSError:
            # Startup retries are bounded; failure is reported after the final attempt.
            pass
        time.sleep(2)
    raise RuntimeError("Dashboard failed its health check")


def link_venv(target: Path) -> None:
    temporary = REPO / ".venv-next"
    if temporary.is_symlink():
        temporary.unlink()
    temporary.symlink_to(target)
    temporary.replace(REPO / ".venv")


def update(revision: str) -> None:
    maintenance = STATE / "maintenance"
    if maintenance.exists():
        raise RuntimeError(f"Unfinished maintenance detected: {maintenance}; inspect the node before retrying")
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    user = config["user"]
    manifest = published_release(config["repository"], revision)
    if manifest["registry"] != config["registry"]:
        raise ValueError("Release registry differs from node configuration")
    if command("git", "-C", str(REPO), "status", "--porcelain", "--untracked-files=no", user=user, capture=True):
        raise RuntimeError("Checkout has local changes; preserve them before deploying")
    previous = json.loads((STATE / "current-release.json").read_text(encoding="utf-8"))
    previous_sha = command("git", "-C", str(REPO), "rev-parse", "HEAD", user=user, capture=True)
    if previous_sha != previous["revision"]:
        raise RuntimeError("Checkout differs from the recorded deployment")
    if manifest["revision"] == previous_sha:
        if manifest != previous:
            raise ValueError("Published manifest changed for an already deployed revision")
        health()
        print(f"Release {previous_sha} is already active", flush=True)
        return
    require_idle(REPO)
    old_venv = (REPO / ".venv").resolve(strict=True)
    sha = manifest["revision"]
    candidate = STAGING / sha
    venv = VENVS / sha
    command("git", "-C", str(REPO), "fetch", "origin", sha, user=user)
    command("git", "-C", str(REPO), "worktree", "add", "--detach", str(candidate), sha, user=user)
    stopped = []
    activated = False
    can_restart = True
    in_maintenance = False
    old_tags = {}
    pending = STATE / "pending-release.json"
    pending.write_text(json.dumps(manifest), encoding="utf-8")
    try:
        command("python3.12", "-m", "venv", str(venv), user=user)
        command(str(venv / "bin/python"), "-m", "pip", "install", "-r",
                str(candidate / "requirements-dashboard.txt"), user=user)
        command("python3.12", "-B", str(candidate / "scripts/release.py"), "pull", str(pending))
        for stack, profile in previous["profiles"].items():
            for role, record in profile["images"].items():
                repository = record["ref"].split("@")[0].rsplit("/", 1)[1]
                local = f"{repository}:{stack}"
                old_tags[local] = command("docker", "image", "inspect", local,
                                          "--format", "{{.Id}}", capture=True)
        require_idle(REPO)
        with maintenance.open("x", encoding="utf-8") as marker:
            marker.write(f"Activating {sha}\n")
        in_maintenance = True
        for unit in UNITS:
            cp = subprocess.run(["systemctl", "is-active", "--quiet", unit])
            if cp.returncode == 0:
                command("systemctl", "stop", unit)
            elif cp.returncode not in (3, 4):
                raise RuntimeError(f"Cannot determine service state: {unit}")
            if cp.returncode == 0 or unit == "cipherops-dashboard":
                stopped.append(unit)
        # KillMode=process preserves detached workers that raced with the first idle check.
        require_idle(REPO)
        command("systemctl", "start", "cipherops-sync")
        activated = True
        command("git", "-C", str(REPO), "checkout", "--detach", sha, user=user)
        link_venv(venv)
        command("python3.12", "-B", str(REPO / "scripts/release.py"), "activate", str(pending))
        for unit in stopped:
            command("systemctl", "start", unit)
        if "cipherops-dashboard" in stopped:
            health()
        (STATE / "previous-release.json").write_text(json.dumps(previous, indent=2) + "\n", encoding="utf-8")
        pending.replace(STATE / "current-release.json")
        print(f"Activated release {sha}", flush=True)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        if activated:
            print("Activation failed; restoring previous code, environment and image tags", file=sys.stderr)
            can_restart = False
            for unit in stopped:
                command("systemctl", "stop", unit)
            command("git", "-C", str(REPO), "checkout", "--detach", previous_sha, user=user)
            link_venv(old_venv)
            for local, image_id in old_tags.items():
                command("docker", "tag", image_id, local)
            (STATE / "current-release.json").write_text(json.dumps(previous, indent=2) + "\n", encoding="utf-8")
            can_restart = True
        raise
    finally:
        if can_restart:
            for unit in stopped:
                command("systemctl", "start", unit)
            if in_maintenance:
                maintenance.unlink()
        command("git", "-C", str(REPO), "worktree", "remove", str(candidate), user=user)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", nargs="?", default="latest")
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise RuntimeError("Run as root through SSM or sudo")
    with (STATE / "deploy.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another deployment is running") from error
        update(args.revision)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"Deployment failed: {error}")
