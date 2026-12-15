#!/usr/bin/env python3
"""Publish verified images and assemble digest-pinned node releases. No AWS credentials required."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
from live_lab import images

SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
REGISTRY = re.compile(r"[a-z0-9.-]+(?::[0-9]+)?/[a-z0-9._/-]+")
ROOT = images.REPO


def run(*args: str) -> str:
    return subprocess.check_output(args, text=True).strip()


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def revision() -> str:
    return run("git", "-C", str(ROOT), "rev-parse", "HEAD")


def registry_namespace(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Registry namespace must not be empty")
    try:
        registry = images.normalize_registry(value).lower()
    except RuntimeError as error:
        raise ValueError(f"Invalid registry namespace: {value}") from error
    if not REGISTRY.fullmatch(registry) or any(p in ("", ".", "..") for p in registry.split("/")):
        raise ValueError(f"Invalid registry namespace: {value}")
    return registry


def validate(manifest: dict) -> None:
    if manifest.get("schema") != 1 or not SHA.fullmatch(manifest.get("revision", "")):
        raise ValueError("Invalid release schema or code revision")
    registry = manifest.get("registry", "")
    if registry_namespace(registry) != registry:
        raise ValueError("Invalid release registry namespace")
    profiles = manifest.get("profiles")
    expected_profiles = {p.stem for p in (images.ECO / "stacks").glob("*.env")}
    if not isinstance(profiles, dict) or set(profiles) != expected_profiles:
        raise ValueError("Release must contain every profile in this checkout")
    for stack, profile in profiles.items():
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", stack):
            raise ValueError(f"Invalid profile: {stack}")
        if profile["pins"] != images.read_pins(stack) or not profile["pins"]:
            raise ValueError(f"Release pins differ from checkout: {stack}")
        expected = set(images.roles_for("all", stack))
        if set(profile["images"]) != expected:
            raise ValueError(f"Incomplete image set: {stack}")
        for role, record in profile["images"].items():
            prefix = f"{registry}/{images.REPOS[role]}@"
            ref = record["ref"]
            if not ref.startswith(prefix) or not DIGEST.fullmatch(ref[len(prefix):]):
                raise ValueError(f"Invalid digest reference: {ref}")
            if not SHA.fullmatch(record["revision"]):
                raise ValueError(f"Missing build revision: {stack}/{role}")


def plan(previous: dict | None, changed: list[str], registry: str, sha: str) -> dict:
    profiles = {}
    builds = []
    shared = any(p.startswith("docker/") or p == ".dockerignore" for p in changed)
    bench = shared or any(
        p.startswith(("src/", "harness/", "scripts/", "tests/", "configs/"))
        or p in ("requirements.txt", "pyproject.toml") for p in changed
    )
    for path in sorted((images.ECO / "stacks").glob("*.env")):
        stack = path.stem
        old = (previous or {}).get("profiles", {}).get(stack)
        rebuild = (
            not old or (previous or {}).get("registry") != registry or shared
            or old["pins"] != images.read_pins(stack)
            or f"ecosystem/stacks/{stack}.env" in changed
            or (stack == images.OFFLINE_STACK and bench)
        )
        if rebuild:
            builds.append({"stack": stack})
        else:
            profiles[stack] = old
    return {"schema": 1, "revision": sha, "registry": registry, "profiles": profiles, "builds": builds}


def publish(stack: str, mode: str, registry: str, sha: str) -> dict:
    if not SHA.fullmatch(sha):
        raise ValueError("Publishing requires a full git commit SHA")
    rows = images.status(stack, mode)
    if not images.ready(rows):
        raise ValueError(images.explain(rows, mode))
    records = {}
    for row in rows:
        info = json.loads(run("docker", "image", "inspect", row.ref))[0]
        built = info["Config"].get("Labels", {}).get("org.opencontainers.image.revision")
        if built != sha:
            raise ValueError(f"{row.ref} was built from {built}, not {sha}; rebuild with VCS_REF={sha}")
        if info["Config"]["Labels"].get("io.cipherops.role") != row.role:
            raise ValueError(f"{row.ref} does not record the expected image role {row.role}")
        target = f"{registry}/{row.ref}-sha-{sha}"
        subprocess.run(["docker", "tag", row.ref, target], check=True)
        subprocess.run(["docker", "push", target], check=True)
        digest = run("docker", "buildx", "imagetools", "inspect", target, "--format", "{{.Manifest.Digest}}")
        if not DIGEST.fullmatch(digest):
            raise ValueError(f"Registry returned an invalid digest for {target}: {digest}")
        records[row.role] = {"ref": f"{registry}/{images.REPOS[row.role]}@{digest}", "revision": sha}
    return {"schema": 1, "revision": sha, "registry": registry,
            "profiles": {stack: {"pins": images.read_pins(stack), "images": records}}}


def pull(manifest: dict, *, activate: bool = False, download: bool = True,
         registry: str | None = None) -> None:
    validate(manifest)
    target_registry = registry_namespace(registry) if registry is not None else manifest["registry"]
    pending = []
    for stack, profile in manifest["profiles"].items():
        for role, record in profile["images"].items():
            remote = f"{target_registry}/{images.REPOS[role]}@{record['ref'].split('@', 1)[1]}"
            if download:
                subprocess.run(["docker", "pull", "--platform", "linux/amd64", remote], check=True)
            info = json.loads(run("docker", "image", "inspect", remote))[0]
            state = images.check(role, stack, info, profile["pins"])
            built = (info["Config"].get("Labels") or {}).get("org.opencontainers.image.revision")
            role_label = (info["Config"].get("Labels") or {}).get("io.cipherops.role")
            if state.state != "ok" or built != record["revision"] or role_label != role:
                raise ValueError(f"Image verification failed: {remote}: {state.problems}, revision={built}")
            pending.append((remote, images.ref(role, stack)))
    if activate:
        for remote, local in pending:
            subprocess.run(["docker", "tag", remote, local], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--previous", type=Path)
    p.add_argument("--registry", default=images.DEFAULT_REGISTRY)
    p.add_argument("--output", type=Path, required=True)
    p = sub.add_parser("publish")
    p.add_argument("stack")
    p.add_argument("mode", choices=images.MODES, nargs="?", default="all")
    p.add_argument("--registry", default=images.DEFAULT_REGISTRY)
    p.add_argument("--output", type=Path)
    p = sub.add_parser("assemble")
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--fragments", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p = sub.add_parser("pull")
    p.add_argument("manifest", type=Path)
    p.add_argument("--activate", action="store_true")
    p.add_argument("--registry", help="Pull identical digests from this mirror namespace")
    p = sub.add_parser("activate")
    p.add_argument("manifest", type=Path)
    p.add_argument("--registry", help="Use verified local images pulled from this mirror namespace")
    args = parser.parse_args()
    if args.action == "plan":
        previous = read(args.previous) if args.previous else None
        changed = run("git", "-C", str(ROOT), "diff", "--name-only",
                      previous["revision"], revision()).splitlines() if previous else []
        write(args.output, plan(previous, changed, registry_namespace(args.registry), revision()))
    elif args.action == "publish":
        if run("git", "-C", str(ROOT), "status", "--porcelain"):
            raise ValueError("Refusing to publish from a modified checkout")
        result = publish(args.stack, args.mode, registry_namespace(args.registry), revision())
        if args.output:
            write(args.output, result)
        else:
            print(json.dumps(result, indent=2))
    elif args.action == "assemble":
        result = read(args.plan)
        expected = {b["stack"] for b in result.pop("builds")}
        received = set()
        for path in sorted(args.fragments.glob("*.json")):
            fragment = read(path)
            if fragment["revision"] != result["revision"] or fragment["registry"] != result["registry"]:
                raise ValueError(f"Wrong release fragment: {path}")
            for stack, profile in fragment["profiles"].items():
                if stack not in expected or stack in received:
                    raise ValueError(f"Unexpected or duplicate profile: {stack}")
                received.add(stack)
                result["profiles"][stack] = profile
        if received != expected:
            raise ValueError(f"Missing build results: {expected - received}")
        validate(result)
        write(args.output, result)
    elif args.action == "pull":
        pull(read(args.manifest), activate=args.activate, registry=args.registry)
    else:
        pull(read(args.manifest), activate=True, download=False, registry=args.registry)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Release failed: {error}")
