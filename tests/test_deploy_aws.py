"""The AWS template and bootstrap script: they parse, and the properties that keep the node private stay true. No AWS."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
AWS = ROOT / "deploy" / "aws"


class _Loader(yaml.SafeLoader):
    """Reads CloudFormation's short tags (!Ref, !Sub, ...) as plain data."""


def _tag(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return {suffix: loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {suffix: loader.construct_sequence(node, deep=True)}
    return {suffix: loader.construct_mapping(node, deep=True)}


_Loader.add_multi_constructor("!", _tag)


@pytest.fixture(scope="module")
def template():
    return yaml.load((AWS / "cipherops-node.yaml").read_text(encoding="utf-8"), Loader=_Loader)


def test_the_bootstrap_script_is_valid_bash():
    for script in [*AWS.glob("*.sh"), ROOT / "scripts/publish_images.sh"]:
        assert subprocess.run(["bash", "-n", str(script)]).returncode == 0


def test_one_instance_runs_both_tracks_and_signals_the_stack(template):
    instances = [r for r in template["Resources"].values() if r["Type"] == "AWS::EC2::Instance"]
    assert len(instances) == 1
    assert template["Parameters"]["InstanceType"]["Default"] == "m7i.2xlarge"   # 8 vCPU / 32 GiB, what the lab was sized for
    assert instances[0]["CreationPolicy"]["ResourceSignal"]["Count"] == 1


def test_nothing_is_exposed_unless_ssh_is_requested(template):
    resources = template["Resources"]
    group = resources["NodeSecurityGroup"]["Properties"]
    assert "SecurityGroupIngress" not in group
    ingress = [r for r in resources.values() if r["Type"] == "AWS::EC2::SecurityGroupIngress"]
    assert [r["Condition"] for r in ingress] == ["HasSsh"]
    assert ingress[0]["Properties"]["FromPort"] == 22 and ingress[0]["Properties"]["ToPort"] == 22


def test_the_node_hardening_defaults(template):
    node = template["Resources"]["Node"]["Properties"]
    assert node["MetadataOptions"]["HttpTokens"] == "required"
    assert node["BlockDeviceMappings"][0]["Ebs"]["Encrypted"] is True
    arns = template["Resources"]["NodeRole"]["Properties"]["ManagedPolicyArns"]
    assert arns == ["arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"]


def test_the_template_deploys_main_and_the_bootstrap_script_is_in_this_tree(template):
    """Users should not have to pick a branch: the node clones main. The script it runs must exist in the repo."""
    assert template["Parameters"]["RepoBranch"]["Default"] == "main"
    assert (AWS / "bootstrap.sh").is_file()


def test_the_dashboard_only_listens_on_localhost():
    text = (AWS / "bootstrap.sh").read_text(encoding="utf-8")
    assert "--server.address 127.0.0.1" in text and "0.0.0.0" not in text
    assert "scripts/release.py pull /var/lib/cipherops/current-release.json --activate" in text
    assert "ExecStartPre=-" not in text


def test_bootstrap_waits_for_network_and_selects_an_exact_release(template):
    node = template["Resources"]["Node"]
    assert set(node["DependsOn"]) == {"DefaultRoute", "SubnetRouteTableAssociation"}
    script = node["Properties"]["UserData"]["Fn::Base64"]["Sub"]
    assert "checkout --detach '${ReleaseRevision}'" in script
    assert template["Parameters"]["ReleaseRevision"]["AllowedPattern"] == "^[0-9a-f]{40}$"
    assert "AUTO_UPDATE_ON_BOOT='${AutoUpdateOnBoot}'" in script


@pytest.mark.parametrize("enabled", [True, False])
def test_bootstrap_can_leave_a_candidate_pinned_across_reboots(enabled):
    text = (AWS / "bootstrap.sh").read_text()
    start = text.index('if [ "$AUTO_UPDATE_ON_BOOT" = true ]; then')
    end = text.index("\nfi", start) + len("\nfi")
    stubs = 'systemctl() { printf "%s\\n" "$*"; }\nlog() { :; }\n'
    result = subprocess.run(["bash", "-euo", "pipefail", "-c", stubs + text[start:end]],
                            check=True, text=True, capture_output=True,
                            env={**os.environ, "AUTO_UPDATE_ON_BOOT": str(enabled).lower()})
    assert result.stdout.strip() == f"{'enable' if enabled else 'disable'} cipherops-update"


def test_node_cannot_delete_archived_results_and_automation_is_scoped(template):
    policy = template["Resources"]["NodeRole"]["Properties"]["Policies"][0]["PolicyDocument"]
    actions = set()
    for statement in policy["Statement"]:
        value = statement["Action"]
        actions.update([value] if isinstance(value, str) else value)
    assert actions == {"s3:ListBucket", "s3:GetObject", "s3:PutObject"}
    role = template["Resources"]["GitHubDeploymentRole"]["Properties"]
    trust = role["AssumeRolePolicyDocument"]["Statement"][0]["Condition"]["StringEquals"]
    assert "token.actions.githubusercontent.com:sub" in trust
    send = role["Policies"][0]["PolicyDocument"]["Statement"][0]
    assert len(send["Resource"]) == 2 and send["Action"] == "ssm:SendCommand"


def test_archive_survives_node_deletion_and_protects_overwrites():
    archive = yaml.load((AWS / "results-bucket.yaml").read_text(), Loader=_Loader)["Resources"]["Results"]
    assert archive["DeletionPolicy"] == archive["UpdateReplacePolicy"] == "Retain"
    assert archive["Properties"]["VersioningConfiguration"]["Status"] == "Enabled"
