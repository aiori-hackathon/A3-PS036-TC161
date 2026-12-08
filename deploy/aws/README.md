# CipherOps on AWS: provision, release, refresh, recover

One Amazon Linux 2023 x86_64 node runs the dashboard, offline harness and simulated DNS lab. The full dashboard listens
on `127.0.0.1:8501`, reached through SSM. There is no inbound access unless optional SSH is configured.
Infrastructure is CloudFormation; application updates use a scoped SSM document, not CloudFormation user-data reruns.

## 1. Account setup (once, account owner)

The chosen access model is one account owner and an existing IAM user named **`team-cipherops`**.
No IAM Identity Center or AWS Organization is required. See [ACCESS.md](ACCESS.md) for MFA and team permissions.

- Protect root with MFA, never create root access keys, and never put root credentials in the AWS CLI or GitHub.
  AWS recommends an administrative role for routine work rather than root. If root is your only administrator,
  perform initial provisioning in the **CloudFormation console**; the CLI alternatives below require a separately
  assumed, authorized temporary role, not root access keys.
- Use Mumbai (`ap-south-1`) consistently. Check at least eight available Standard On-Demand vCPUs and instance/AZ capacity.
- Set a monthly AWS Budget (for example $10 with actual/forecast alerts). Alerts do not impose a spending cap.
- Create `team-cipherops`, register its MFA devices, and do not attach AdministratorAccess.
- Install AWS CLI v2 and the Session Manager plugin on operator laptops. Authenticate before running AWS commands.

The default remains `m7i.2xlarge` (8 vCPU/32 GiB). `c7i.2xlarge` (8 vCPU/16 GiB) is a budget option; verify memory
under your lab workload. Use On-Demand for reported measurements and evaluations. Spot interruption/recovery is not
configured by these templates.

Keep the default encrypted 100-GiB gp3 disk initially: releases now include all four profiles, and rollback retains
previous images/environments. The minimum 64 GiB is an option only after measuring usage. EC2, EBS, public IPv4,
S3 requests/storage and monitoring can all incur charges. Check current Mumbai prices rather than relying on old quotes.
There is no NAT gateway, load balancer or Elastic IP.

## 2. Configure publishing before creating EC2

[release.yml](../../.github/workflows/release.yml) validates every merge to `main`, builds affected profiles, publishes
images to **`ghcr.io/aiori-hackathon`** by default, and creates a GitHub release named
`deploy-<full commit SHA>` with `release.json`.
Run it manually on `main` for the first release. No AWS credentials are needed to build/publish.
Before this workflow is merged into `main`, use the candidate-tag flow below instead of manual dispatch.

1. Allow GitHub Actions to create releases (`contents: write`) and packages (`packages: write`).
2. Default GHCR publishing uses the temporary repository **`GITHUB_TOKEN`**, not a personal PAT.
   `github.token` and `github.repository` are supplied by Actions automatically. The `aiori-hackathon` owner is a
   user account, not an organization; same-owner repository-token publishing was verified with a public sample.
   New application packages still need write authorization and public visibility.
3. Make newly created GHCR packages public. The workflow verifies anonymous manifest access and fails otherwise.
   The first publishing attempt may therefore require a visibility change and rerunning the failed publishing job.
4. Choose a sufficiently large amd64 build runner. Each profile builds separately, at most two at once, with a
   three-hour timeout. Set repository variable `IMAGE_BUILD_RUNNER` to a larger/self-hosted runner label if GitHub's
   standard runner runs out of disk/RAM; no automatic deletion of other workloads or runner files is performed.
5. Wait for the complete GitHub release before proceeding. Existing mutable `latest`/`draft06` tags are not a release.

### Publishing registry configuration

The publishing namespace is selected once and shared by planning, login and every publishing job:

1. Manual workflow **`registry`** input, when nonempty.
2. Repository Actions variable **`CIPHEROPS_REGISTRY`**, when set.
3. Default **`ghcr.io/<repository owner>`**, lowercased (`ghcr.io/aiori-hackathon` here).

Use a namespace such as `ghcr.io/aiori-hackathon`, `ghcr.io/another-owner/project` or
`registry.example.com:5000/team`. The login host is derived from that namespace.
For another registry, configure Actions secrets **`REGISTRY_USERNAME`** and **`REGISTRY_TOKEN`** for a dedicated,
least-privileged publishing identity. The repository token is used only for the exact `ghcr.io` host, never sent to a
custom registry. Another GHCR owner's namespace requires explicit package authorization; do not assume the repository
token can publish there. If separate credentials are necessary, use a dedicated publisher, not your broad maintainer PAT.
The former `GHCR_USERNAME`/`GHCR_TOKEN` secrets are no longer read.

Choose the namespace before publishing a **new commit**: changing it rebuilds all profiles. Do not republish a
previously released SHA to change its registry; deployment mirrors below preserve the existing release instead.
Neither custom credentials nor this setting make packages public automatically. Nodes currently support only
anonymous pulls from trusted HTTPS registries; private-registry authentication is not provisioned.

Build rules:

| Input change | Rebuilt profiles |
| --- | --- |
| First release, or changed registry | All profiles |
| Any `docker/` or `.dockerignore` change | All profiles |
| A profile under `ecosystem/stacks/*.env` | That entire profile |
| `src/`, `harness/`, `scripts/`, `tests/`, `configs/`, `requirements.txt`, `pyproject.toml` | `latest` (contains the offline application) |
| Dashboard/ecosystem Python only, docs, AWS scripts | Reuse unchanged images; publish a new code release |

`latest` builds bench + NSD + Unbound + tools. Other profiles build their simulated roles; PowerDNS replaces NSD
for `powerdns-draft06`. Compose reads the profile as dotenv, never as executable Bash.

The publisher requires matching profile pins and an image revision equal to the current clean checkout. Tags look like
`cipherops-eco-tools:ietf127-sha-<full SHA>`; the manifest records **digest references**, not these mutable registry tags.
Unchanged images retain their own previous build revision/digest. A partial build never becomes a deployment release.
Application releases reserve GitHub's "latest release" pointer; do not mark unrelated releases latest.
Do not overwrite a published `release.json`. Retry a failed deployment job rather than rebuilding an existing release.

Manual build/publish example (on an authenticated amd64 builder, in a clean committed checkout):

```bash
export VCS_REF="$(git rev-parse HEAD)"
export VCS_URL=https://github.com/aiori-hackathon/A3-PS036-TC161
export CIPHEROPS_REGISTRY=ghcr.io/aiori-hackathon
python3 scripts/images.py build --stack draft06 --mode simulated
bash scripts/publish_images.sh draft06 simulated --output /tmp/draft06-images.json
```

That file is a profile fragment, not a complete node release. The workflow plans and assembles the complete manifest.
CLI `--registry host/namespace` overrides `CIPHEROPS_REGISTRY` for publishing.
The dashboard's legacy **Pull from registry** still uses profile tags on unmanaged developer nodes.
Managed AWS services set `CIPHEROPS_MANAGED_NODE=1` and refuse ad-hoc builds/profile-tag pulls; use the SSM refresh below.
Starting a lab after refresh recreates containers using the activated images.

### Publish and test a branch before merging

GitHub requires a manually dispatched workflow to exist on the default branch. For the first pre-merge release,
push the reviewed branch, then explicitly tag its clean committed HEAD:

```bash
git switch fix/aws-release-deployment
git push origin fix/aws-release-deployment
SHA="$(git rev-parse HEAD)"
git tag "candidate-$SHA" "$SHA"
git push origin "refs/tags/candidate-$SHA"
```

Only a `candidate-<full SHA>` tag pointing to that exact SHA passes the candidate tag gate. Ordinary PR branch
pushes do not publish images. Once the workflow is on `main`, manual dispatch on a non-main ref also produces a candidate.
Candidates run validation, rebuild **all four profiles**, and publish a complete `deploy-SHA` **prerelease**.
They never change GitHub's production "latest" pointer and never run the AWS deployment job.
Wait for the release job to succeed and verify `release.json` before provisioning. All image packages must be public.

For the AWS test node, use this candidate's template and set:

- `RepoBranch=fix/aws-release-deployment` (or `candidate-<full SHA>`).
- `ReleaseRevision=<the full candidate SHA>`.
- `AutoUpdateOnBoot=false`, so reboot cannot switch to an older or unrelated stable release.
- Leave `GitHubOidcProviderArn`/`GitHubOidcSubject` empty and `AWS_ROLE_ARN` unset until initial testing is complete.
- Keep other region, results bucket, registry and node requirements below unchanged.

With boot reconciliation disabled, manual SSM updates remain available: always select the explicit candidate SHA,
not `latest`. Test dashboard/lab behavior, backup/restore and reboot before merging.
Then merge through a normal merge/squash commit (a new SHA), let `main` publish its stable release, and explicitly
update the test node to that SHA. Do not overwrite or repurpose the existing candidate's manifest/tag.
After acceptance, an authorized administrator can run `sudo -A systemctl enable cipherops-update` on the idle node
and configure the main-only OIDC deployment role. Merely changing `AutoUpdateOnBoot` in CloudFormation does not
rerun bootstrap on an existing node; new stacks should use its default `true`.

## 3. Persistent results stack (once)

Create a separate stack named `cipherops-results` using [results-bucket.yaml](results-bucket.yaml).
In the console: CloudFormation -> Create stack -> Upload template -> review -> Create.
Its `BucketName` output is the node's required `ResultsBucket` parameter.

CLI alternative, with authorized temporary administrative credentials:

```bash
export AWS_REGION=ap-south-1
aws cloudformation deploy --stack-name cipherops-results --template-file deploy/aws/results-bucket.yaml
BUCKET="$(aws cloudformation describe-stacks --stack-name cipherops-results \
  --query 'Stacks[0].Outputs[?OutputKey==`BucketName`].OutputValue' --output text)"
```

The bucket is private, encrypted, TLS-only and versioned, and retained if its stack is deleted or replaced.
Old noncurrent versions expire after 30 days; current results do not. `PutObject` can overwrite a key even without
`DeleteObject`, so versioning matters. Each node-stack creation uses a separate `<stack>/<deployment-id>/` prefix.

## 4. Create the node

Use the template from the same commit as the published release. In the console upload
[cipherops-node.yaml](cipherops-node.yaml), name the stack `cipherops`, and set:

| Parameter | Value |
| --- | --- |
| `ReleaseRevision` | Required full SHA from the successful `deploy-SHA` release |
| `AutoUpdateOnBoot` | Default `true`; set `false` for pre-merge candidate testing |
| `ResultsBucket` | Bucket output from step 3 |
| `TeamUserName` | `team-cipherops` (must already exist) |
| `InstanceType` | `c7i.2xlarge` for the budget option, or default `m7i.2xlarge` |
| `VolumeSizeGiB` | Default `100`, minimum `64` |
| `Registry` | Default `ghcr.io/aiori-hackathon`; set the publishing namespace or a digest-preserving public mirror |
| `RepoUrl`, `RepoBranch` | Default public repository, `main`; the exact checkout is `ReleaseRevision` |
| `AllowTeamShell` | Default `false`; `true` grants root-equivalent node shell access |
| `KeyName`, `SshCidr` | Leave empty for SSM-only access |
| `GitHubOidcProviderArn`, `GitHubOidcSubject` | Optional initially; configure in step 5 |

Review the change set/resources and acknowledge IAM creation. First boot checks the Compose download checksum,
installs dependencies, verifies/pulls the release's image digests, configures backups, and waits for dashboard health.
The stack succeeds only after a resource signal. Allow up to 45 minutes for initial setup.

CLI alternative:

```bash
SHA=<full-published-commit-SHA>
aws cloudformation deploy --stack-name cipherops \
  --template-file deploy/aws/cipherops-node.yaml --capabilities CAPABILITY_IAM \
  --parameter-overrides ReleaseRevision="$SHA" ResultsBucket="$BUCKET" \
    TeamUserName=team-cipherops InstanceType=c7i.2xlarge
```

Read stack output `DashboardTunnel`, run it and open <http://localhost:8501>. Start with a small offline smoke run and
a prepared lab DNSSEC query. These are account-side acceptance checks, not guarantees from local template lint.
For evaluator sharing see [MINIMAL.md](MINIMAL.md), which is **read-mostly**, not strictly read-only.

### Override the image registry during deployment

Set CloudFormation **`Registry`** to the public source or mirror namespace to use on this node:

```bash
aws cloudformation deploy --stack-name cipherops \
  --template-file deploy/aws/cipherops-node.yaml --capabilities CAPABILITY_IAM \
  --parameter-overrides ReleaseRevision="$SHA" ResultsBucket="$BUCKET" \
    TeamUserName=team-cipherops InstanceType=c7i.2xlarge Registry=registry.example.com/team
```

This does **not** rebuild or copy images. Populate the mirror first with every image in `release.json`, under the
same image repository names and **identical manifest digests**. A digest-preserving copy tool such as `skopeo` can
copy the complete image without rebuilding (authenticate the copying machine with a scoped publisher credential):

```bash
gh release download "deploy-$SHA" --pattern release.json --dir /tmp/cipherops-mirror
MIRROR=registry.example.com/team
set -euo pipefail
jq -r '.profiles[].images[].ref' /tmp/cipherops-mirror/release.json | sort -u |
while IFS= read -r source; do
  image="${source##*/}"
  repository="${image%@*}"
  digest="${image#*@}"
  skopeo copy --all --preserve-digests "docker://$source" \
    "docker://$MIRROR/$repository:mirror-${digest#sha256:}"
  skopeo inspect --no-creds "docker://$MIRROR/$repository@$digest"
done
```

The final inspection uses `--no-creds` so cached credentials do not hide private images.
Some registries transform manifests; if the digest cannot be preserved, that registry is not a suitable mirror.
No mutable-tag fallback is used. Missing digests or mismatched profile/build labels fail before activation.
The original release manifest remains unchanged; only the pull location changes.

The chosen namespace is persisted in `/etc/cipherops/node.json` and reused for SSM updates and boot reconciliation.
Copy each subsequent release's images to the mirror **before** its deployment; otherwise the update fails visibly
and keeps the known-good release. Automatic mirror synchronization is not included.
Changing CloudFormation `Registry` on an existing stack does not rerun bootstrap; this is a provisioning setting.
Reprovision after a verified results backup to change an existing node's mirror.

For manual release tooling, `python3 scripts/release.py pull release.json --registry "$MIRROR" --activate` uses the
same override. Separate `pull` and `activate` invocations must both receive the same `--registry`.
These commands only manage images; use the SSM updater, not ad-hoc commands, on a managed node.

## 5. Enable automatic deployment (once the node exists)

1. In IAM, add/reuse an OIDC provider `https://token.actions.githubusercontent.com`, audience `sts.amazonaws.com`.
2. Update the node stack with its ARN in `GitHubOidcProviderArn` and the **exact main-branch subject**
   in `GitHubOidcSubject`. Legacy form:
   `repo:aiori-hackathon/A3-PS036-TC161:ref:refs/heads/main`.
   New/opted-in immutable subjects include owner/repository IDs: check your repository's actual format.
   This workflow does not select a GitHub environment; an environment subject will not match.
3. Set GitHub repository **variables** from stack outputs:
   - `AWS_REGION=ap-south-1`
   - `AWS_ROLE_ARN` = `GitHubDeploymentRoleArn`
   - `AWS_INSTANCE_ID` = `InstanceId`
   - `AWS_UPDATE_DOCUMENT` = `UpdateDocument`
4. Do not configure AWS access-key secrets. The role can send only the update document to this node, inspect its
   state and read command results. It cannot create infrastructure or run arbitrary SSM shell commands.

Every `main` merge validates, publishes and then attempts deployment. A stopped node stays stopped; its next boot
attempts the latest published release. A running **busy** node fails visibly without activating anything: stop the
lab/wait for jobs and retry the deployment job or use manual refresh. GitHub serializes releases and the node holds a
deployment lock. GitHub concurrency may coalesce pending runs; the latest validated main includes intervening commits.
Update repository variables after recreating the node.

## 6. Refresh, rollback and health checks

First wait for benchmarks/signing/pulls/captures to finish and **stop the simulated lab**, including evaluator use.
An active lab counts as busy even when CPU is low. The updater does not stop or recreate an in-use lab.
Frontends briefly stop during activation; detached workers are preserved and checked again before checkout.
While activation/health checks run, a maintenance marker blocks dashboard controls, including on the restarted frontend.

```bash
ID=<instance-id>
UPDATE=<UpdateDocument-output>
python3 deploy/aws/ssm-command.py --instance "$ID" --document "$UPDATE" --revision latest
```

The helper waits up to 30 minutes and requires node exit code zero; submission alone is not success.
It stages the exact code in a Git worktree, installs a separate versioned Python environment, pulls/verifies all
images, backs up results, activates code/environment/image aliases, restarts previously active frontends and checks
dashboard health. An activation failure restores old code, environment and image tags. If rollback itself fails,
frontends stay stopped and the command fails: an administrator must inspect it.

On the next boot the known-good dashboard starts first; `cipherops-update.service` then attempts reconciliation.
A busy lab, registry/network failure or invalid release leaves that update service failed, not silently successful.
Do not use `git pull`, manually switch branches or use dashboard image pulls on this release-managed node.

For rollback, pass a previous published SHA instead of `latest`. Boot reconciliation otherwise returns to the latest
published release: disable `cipherops-update.service` and pause/reconfigure the workflow during an investigation.
This rollback covers application code, Python dependencies and image aliases, **not infrastructure/service-unit changes
or lab result/schema migrations**. Changes to provisioning scripts require explicit reprovisioning after verified backup.
When changing lab signing pins/formats, regenerate the lab before starting it on new images.

With authorized shell access:

```bash
systemctl status cipherops-dashboard cipherops-update --no-pager
curl -fsS http://127.0.0.1:8501/_stcore/health
sudo -A cat /var/lib/cipherops/current-release.json
sudo -A journalctl -u cipherops-update -u cipherops-sync --no-pager -n 80
df -h /opt/cipherops
docker system df
```

Retain previous image IDs and `/opt/cipherops-venvs/<SHA>` until rollback is no longer needed. No automatic Docker prune
is used: it could remove rollback images or unrelated workloads. Remove only explicitly identified obsolete versions.

## 7. Backups, stopping and deletion

[sync-results.sh](sync-results.sh) uploads offline `results/` (excluding scratch `work/`) and `ecosystem/results/`
to this deployment's S3 prefix. The timer first runs after 15 minutes, then every 30 minutes.
Packet captures are intentionally excluded: export required captures separately **before** terminating the node.
Uploads do not use `--delete`. A shutdown service tries a final backup, but abrupt termination may lose recent data.
This is periodic backup, not a zero-data-loss guarantee.

Before stopping or deleting: finish jobs, stop the lab, run the scoped backup document and wait for success:

```bash
BACKUP=<BackupDocument-output>
python3 deploy/aws/ssm-command.py --instance "$ID" --document "$BACKUP"
aws s3 ls "s3://$BUCKET/cipherops/" --recursive
```

Verify the expected run IDs/files (and separately exported pcaps), not just the last listing line. Download an important
run and check its contents. Only then stop for the night or, as administrator, delete the node stack:

```bash
aws ec2 stop-instances --instance-ids "$ID"
# Later:
aws ec2 start-instances --instance-ids "$ID"
# End of the work block, after verified backup and with administrator authorization:
aws cloudformation delete-stack --stack-name cipherops
aws cloudformation wait stack-delete-complete --stack-name cipherops
```

The node's root disk is deleted with the stack; the separate S3 archive survives. Stopped EC2 still incurs disk charges.
There is no automatic low-CPU stop alarm: low CPU can be an active measurement or evaluator session. Use explicit
stop/backup operations; budgets are alerts, not a shutdown mechanism.

Past results are not blindly restored at bootstrap. Select the required deployment prefix and restore as `ec2-user`
to `results/` or `ecosystem/results/`, from an authorized shell. The instance can read only this stack name's prefixes.
Do not restore while a run is writing those directories.

## Troubleshooting and acceptance

- Failed first boot: inspect CloudFormation Events. Preserve resources on creation failure in the console to retain
  `/var/log/cipherops-bootstrap.log`; keep billing in mind and delete them after diagnosis.
- GHCR denied: check package visibility using an empty Docker config; stale local credentials can cause misleading 403s.
- Missing release/manifest: publish a complete release first; profile tags alone are insufficient.
- Busy node: stop the lab through the full dashboard and wait for workers, then retry. Do not kill another user's work.
- Failed boot reconciliation: inspect `journalctl -u cipherops-update`; the known-good release remains available unless
  activation and rollback both failed. Verify the manifest and health before resuming measurements.
  - Interrupted activation: `/var/lib/cipherops/maintenance` intentionally blocks subsequent updates and dashboard
    controls. An administrator must inspect code SHA, Python environment, image aliases and the recorded manifest,
    restore a consistent release and only then remove the marker. Abrupt power loss is not a transactional rollback.
- Exercise one dashboard-only merge, one profile change, busy-node refusal, failed-health rollback, reboot and verified
  backup before relying on automation. Local tests do not exercise your AWS account, OIDC trust or real image compilation.
