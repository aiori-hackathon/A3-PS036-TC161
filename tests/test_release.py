"""Release planning, publishing provenance and digest verification. No Docker or network."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import release

SHA = "a" * 40
OTHER = "b" * 40
REGISTRY = "ghcr.io/hackchamp25"


def manifest():
    profiles = {}
    for path in (release.images.ECO / "stacks").glob("*.env"):
        stack = path.stem
        profiles[stack] = {
            "pins": release.images.read_pins(stack),
            "images": {
                role: {"ref": f"{REGISTRY}/{release.images.REPOS[role]}@sha256:{'d' * 64}", "revision": SHA}
                for role in release.images.roles_for("all", stack)
            },
        }
    return {"schema": 1, "revision": SHA, "registry": REGISTRY, "profiles": profiles}


def test_profile_change_rebuilds_only_that_profile_and_preserves_others():
    previous = manifest()
    result = release.plan(previous, ["ecosystem/stacks/ietf127.env"], REGISTRY, OTHER)
    assert result["builds"] == [{"stack": "ietf127"}]
    assert result["profiles"]["draft06"] == previous["profiles"]["draft06"]
    assert result["revision"] == OTHER


def test_packaged_code_rebuilds_offline_but_dashboard_does_not_rebuild_images():
    assert release.plan(manifest(), ["src/cipherops/runner.py"], REGISTRY, OTHER)["builds"] == [{"stack": "latest"}]
    result = release.plan(manifest(), ["dashboard/live_lab/app.py"], REGISTRY, OTHER)
    assert result["builds"] == []
    release.validate(result)


def test_first_release_and_shared_docker_change_build_every_profile():
    count = len(manifest()["profiles"])
    assert len(release.plan(None, [], REGISTRY, SHA)["builds"]) == count
    assert len(release.plan(manifest(), ["docker/Dockerfile"], REGISTRY, OTHER)["builds"]) == count


def test_publishing_registry_change_rebuilds_every_profile_without_reusing_old_refs():
    result = release.plan(manifest(), [], "ghcr.io/aiori-hackathon", OTHER)
    assert {row["stack"] for row in result["builds"]} == set(manifest()["profiles"])
    assert not result["profiles"]


@pytest.mark.parametrize("problem", ["pins", "digest", "missing", "registry"])
@pytest.mark.parametrize("registry", [None, "mirror.example/team"])
def test_invalid_release_is_rejected_before_any_pull(monkeypatch, problem, registry):
    value = manifest()
    profile = value["profiles"]["latest"]
    if problem == "pins":
        profile["pins"]["MTL_COMMIT"] = OTHER
    elif problem == "digest":
        profile["images"]["bench"]["ref"] = f"{REGISTRY}/cipherops-bench:latest"
    elif problem == "missing":
        del profile["images"]["bench"]
    else:
        value["registry"] = "elsewhere.example/team"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("Docker must not run"))
    with pytest.raises(ValueError):
        release.pull(value, activate=True, registry=registry)


def test_publish_refuses_stale_application_revision(monkeypatch):
    row = release.images.ImageStatus("bench", "cipherops-bench:latest", state="ok")
    monkeypatch.setattr(release.images, "status", lambda *a: [row])
    monkeypatch.setattr(release, "run", lambda *a: json.dumps([{
        "Config": {"Labels": {"org.opencontainers.image.revision": OTHER}},
    }]))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("Must not push a stale image"))
    with pytest.raises(ValueError, match="rebuild with VCS_REF"):
        release.publish("latest", "offline", REGISTRY, SHA)


@pytest.mark.parametrize("registry", [None, "mirror.example/team"])
def test_pull_does_not_retag_any_image_when_a_later_verification_fails(monkeypatch, registry):
    value = manifest()
    commands = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: commands.append(cmd))
    monkeypatch.setattr(release, "run", lambda *a: json.dumps([{
        "Config": {"Labels": {"io.cipherops.stack": "latest", "org.opencontainers.image.revision": OTHER}},
    }]))
    with pytest.raises(ValueError, match="verification"):
        release.pull(value, activate=True, registry=registry)
    assert commands and all(c[1] == "pull" for c in commands)


@pytest.mark.parametrize("action", ["pull", "activate"])
def test_cli_mirror_override_preserves_digests_labels_and_manifest(tmp_path, monkeypatch, action):
    value = manifest()
    path = tmp_path / "release.json"
    release.write(path, value)
    original = path.read_text()
    mirror = "mirror.example:5000/team/project"
    commands = []
    records = iter(
        (stack, role, record, profile["pins"])
        for stack, profile in value["profiles"].items()
        for role, record in profile["images"].items()
    )
    expected = [
        (f"{mirror}/{release.images.REPOS[role]}@{record['ref'].split('@')[1]}",
         release.images.ref(role, stack))
        for stack, profile in value["profiles"].items()
        for role, record in profile["images"].items()
    ]

    def inspect(*args):
        stack, role, record, pins = next(records)
        remote = f"{mirror}/{release.images.REPOS[role]}@{record['ref'].split('@')[1]}"
        assert args == ("docker", "image", "inspect", remote)
        labels = {release.images._label_name(k): pins[k] for k in release.images.ROLE_PINS[role]}
        labels.update({"io.cipherops.stack": stack, "io.cipherops.role": role,
                       "org.opencontainers.image.revision": record["revision"]})
        return json.dumps([{"Config": {"Labels": labels}}])

    monkeypatch.setattr(release, "run", inspect)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: commands.append(cmd))
    args = ["release.py", action, str(path), "--registry", f"https://{mirror.upper()}/"]
    if action == "pull":
        args.append("--activate")
    monkeypatch.setattr(sys, "argv", args)
    release.main()
    pulls = [["docker", "pull", "--platform", "linux/amd64", remote] for remote, _ in expected]
    tags = [["docker", "tag", remote, local] for remote, local in expected]
    assert commands == (pulls if action == "pull" else []) + tags
    assert path.read_text() == original


@pytest.mark.parametrize("registry", ["", "https://", "mirror.example/team:latest", "mirror.example/team@sha256:abc",
                                      "mirror.example/team\nother", "mirror.example/../team"])
def test_invalid_mirror_namespace_is_rejected_before_docker(monkeypatch, registry):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("Docker must not run"))
    with pytest.raises(ValueError):
        release.pull(manifest(), registry=registry)


def test_missing_mirror_digest_does_not_fall_back_or_activate(monkeypatch):
    commands = []

    def missing(cmd, **kwargs):
        commands.append(cmd)
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(subprocess.CalledProcessError):
        release.pull(manifest(), activate=True, registry="mirror.example/team")
    assert len(commands) == 1
    assert commands[0][1] == "pull" and commands[0][-1].startswith("mirror.example/team/")


spec = importlib.util.spec_from_file_location("node_update", ROOT / "deploy/aws/update.py")
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)


def test_idle_guard_checks_live_jobs_but_not_stale_pids(tmp_path, monkeypatch):
    job = tmp_path / "ecosystem/jobs/_offline/status.json"
    job.parent.mkdir(parents=True)
    job.write_text(json.dumps({"state": "running", "pid": 42}))
    monkeypatch.setattr(update.os, "kill", lambda *args: None)
    assert update.active_jobs(tmp_path) == [str(job)]

    def vanished(*args):
        raise ProcessLookupError

    monkeypatch.setattr(update.os, "kill", vanished)
    assert update.active_jobs(tmp_path) == []
    job.write_text(json.dumps({"state": "starting", "started": 100}))
    assert update.active_jobs(tmp_path, now=101) == [str(job)]


def test_running_lab_blocks_update_even_without_background_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(update, "command", lambda *a, **kw: "eco-unbound\tcipherops-eco-unbound:draft06")
    with pytest.raises(RuntimeError, match="Node is busy"):
        update.require_idle(tmp_path)


def test_ssm_helper_waits_for_execution_and_rejects_failed_invocations(monkeypatch):
    spec = importlib.util.spec_from_file_location("ssm_command", ROOT / "deploy/aws/ssm-command.py")
    ssm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ssm)
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: '{"Command":{"CommandId":"test"}}')
    replies = iter([
        subprocess.CompletedProcess([], 1, "", "InvocationDoesNotExist"),
        subprocess.CompletedProcess([], 0, '{"Status":"InProgress"}', ""),
        subprocess.CompletedProcess([], 0, '{"Status":"Failed","ResponseCode":1,"StandardErrorContent":"busy"}', ""),
    ])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: next(replies))
    monkeypatch.setattr(ssm.time, "sleep", lambda *a: None)
    with pytest.raises(RuntimeError, match="failed: Failed"):
        ssm.execute("i-test", "update-doc")


@pytest.mark.parametrize("service_status", [0, 3])
def test_failed_activation_restores_code_environment_and_images(tmp_path, monkeypatch, service_status):
    repo = tmp_path / "repo"
    state = tmp_path / "state"
    repo.mkdir()
    state.mkdir()
    old_venv = tmp_path / "old-venv"
    old_venv.mkdir()
    (repo / ".venv").symlink_to(old_venv)
    config = tmp_path / "node.json"
    mirror = "mirror.example/team"
    config.write_text(json.dumps({"user": "ec2-user", "repository": "org/repo", "registry": mirror}))
    previous = manifest()
    (state / "current-release.json").write_text(json.dumps(previous))
    next_release = {**previous, "revision": OTHER}
    for key, value in (("REPO", repo), ("STATE", state), ("CONFIG", config),
                       ("STAGING", tmp_path / "staging"), ("VENVS", tmp_path / "venvs")):
        monkeypatch.setattr(update, key, value)
    monkeypatch.setattr(update, "published_release", lambda *a: next_release)
    monkeypatch.setattr(update, "require_idle", lambda *a: None)
    monkeypatch.setattr(update.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, service_status))
    linked = []
    monkeypatch.setattr(update, "link_venv", linked.append)
    monkeypatch.setattr(update, "health", lambda: (_ for _ in ()).throw(RuntimeError("bad health")))
    commands = []

    def command(*args, **kwargs):
        commands.append(args)
        if "rev-parse" in args:
            return SHA
        if "inspect" in args:
            return "sha256:previous"
        return ""

    monkeypatch.setattr(update, "command", command)
    with pytest.raises(RuntimeError, match="bad health"):
        update.update(OTHER)
    assert ("git", "-C", str(repo), "checkout", "--detach", OTHER) in commands
    assert ("git", "-C", str(repo), "checkout", "--detach", SHA) in commands
    assert linked[-1] == old_venv
    assert any(c[:3] == ("docker", "tag", "sha256:previous") for c in commands)
    image_commands = [c for c in commands if any(str(arg).endswith("/scripts/release.py") for arg in c)]
    assert [c[3] for c in image_commands] == ["pull", "activate"]
    assert all(c[-2:] == ("--registry", mirror) for c in image_commands)
    assert json.loads((state / "current-release.json").read_text()) == previous
    assert not (state / "maintenance").exists()


def test_workflow_assembles_complete_manifest_and_rejects_missing_fragments(tmp_path, monkeypatch):
    expected = manifest()
    expected["revision"] = OTHER
    expected["profiles"]["ietf127"]["images"]["tools"]["revision"] = OTHER
    profiles = dict(expected["profiles"])
    planned = {**expected, "profiles": {k: v for k, v in profiles.items() if k != "ietf127"},
               "builds": [{"stack": "ietf127"}]}
    plan_path = tmp_path / "plan.json"
    fragments = tmp_path / "fragments"
    fragments.mkdir()
    output = tmp_path / "release.json"
    release.write(plan_path, planned)
    monkeypatch.setattr(sys, "argv", ["release.py", "assemble", "--plan", str(plan_path),
                                     "--fragments", str(fragments), "--output", str(output)])
    with pytest.raises(ValueError, match="Missing build results"):
        release.main()
    assert not output.exists()
    release.write(fragments / "ietf127.json", {**expected, "profiles": {"ietf127": profiles["ietf127"]}})
    release.main()
    assert release.read(output) == expected


def test_candidate_workflow_plans_every_stack_without_reusing_a_stable_release(tmp_path):
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    script = next(step["run"] for step in workflow["jobs"]["plan"]["steps"] if step.get("id") == "plan")
    output = tmp_path / "outputs"
    stubs = """
    gh() { echo "Candidate must not query or reuse a previous release" >&2; return 99; }
    python() {
      if [ "$1" = scripts/release.py ]; then
        shift
        "$PYTHON_EXECUTABLE" "$RELEASE_SCRIPT" "$@"
      else
        "$PYTHON_EXECUTABLE" "$@"
      fi
    }
    """
    subprocess.run(["bash", "-euo", "pipefail", "-c", stubs + script], cwd=tmp_path, check=True, env={
        **os.environ, "CANDIDATE": "true", "CIPHEROPS_REGISTRY": "ghcr.io/aiori-hackathon",
        "PYTHON_EXECUTABLE": sys.executable, "RELEASE_SCRIPT": str(ROOT / "scripts/release.py"),
        "GITHUB_OUTPUT": str(output),
    })
    result = release.read(tmp_path / "plan.json")
    assert {row["stack"] for row in result["builds"]} == set(manifest()["profiles"])
    assert not result["profiles"]
    outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert outputs["has_builds"] == "true"
    assert outputs["registry"] == result["registry"]
    assert outputs["registry_host"] == "ghcr.io"


@pytest.mark.parametrize("candidate", [True, False])
def test_workflow_keeps_candidates_out_of_production_latest(tmp_path, candidate):
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    script = next(step["run"] for step in workflow["jobs"]["release"]["steps"]
                  if step.get("name") == "Publish the complete deployment manifest")
    stubs = 'python() { :; }\ngh() { printf "%s\\n" "$@"; }\n'
    result = subprocess.run(["bash", "-euo", "pipefail", "-c", stubs + script],
                            cwd=tmp_path, check=True, text=True, capture_output=True,
                            env={**os.environ, "CANDIDATE": str(candidate).lower(), "GITHUB_SHA": SHA})
    args = result.stdout.splitlines()
    assert args[:3] == ["release", "create", f"deploy-{SHA}"]
    assert ("--prerelease" in args) == candidate
    assert ("--latest=false" in args) == candidate
    assert ("--latest" in args) != candidate
