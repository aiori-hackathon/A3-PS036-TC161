# Team access: `team-cipherops`

The account owner is the only account administrator. The team uses the IAM user **`team-cipherops`** with the
node stack's scoped policy; Identity Center is not required.

## Owner setup

1. Secure root with MFA and never create root access keys. AWS recommends an administrative role for daily work;
   root-only owners should use the console for initial provisioning, not configure root CLI credentials.
2. Create `team-cipherops` in IAM, enable console access if needed, and register MFA devices. Do not attach broad
   administrative policies. A shared IAM identity loses per-person attribution and individual revocation; separate
   identities are preferable beyond this short-lived setup.
3. Deploy the node with `TeamUserName=team-cipherops`. CloudFormation owns the inline policy; do not patch the node
   role or team policy manually after each deployment.
4. By default the team can tunnel, start/stop this instance, read/upload this stack's results, and run only its
   update/backup SSM documents. Operational grants require MFA-authenticated credentials. No IAM management, stack
   deletion, arbitrary `AWS-RunShellScript` permission or object deletion is granted.
5. `AllowTeamShell=true` additionally allows an SSM shell. This normally has `sudo` and is **root-equivalent on
   the node**, including use of the instance's AWS role. Enable only if that control is intended.
   Even without a shell the full dashboard controls Docker, so dashboard access is trusted operator access.
6. Console MFA does not make long-term access-key CLI calls MFA-authenticated. For CLI use obtain an MFA-backed
   temporary STS session. Never send credentials in chat, commit them, or copy them onto the EC2 node.

For an IAM-user access-key bootstrap, configure an owner-approved local profile with `aws configure --profile
team-cipherops-base` using the secure prompts. Obtain a temporary session:

```bash
aws sts get-session-token --profile team-cipherops-base \
  --serial-number arn:aws:iam::<account-id>:mfa/<registered-device> \
  --token-code <current-MFA-code> --duration-seconds 3600
```

Treat all three returned credentials as secrets. Put them into a local session profile using your credential manager
or secure prompts, including `aws_session_token`; do not paste them into shell history or shared terminals.
Use `AWS_PROFILE=team-cipherops-session` for the commands below. Sessions expire; obtain a new MFA session when needed.
Console users instead sign in through the account's IAM sign-in URL as `team-cipherops` and complete MFA.
Do not use `aws configure sso` for this IAM-user setup.

The shared user's members can manage sessions attributed to that same identity; "own session" does not distinguish
individual humans sharing the login. Revoke/rotate the shared credentials and remove access when team membership changes.

## Connect

Install AWS CLI v2 and the Session Manager plugin. Use the actual stack output values, not the placeholders:

```bash
export AWS_PROFILE=team-cipherops-session
export AWS_REGION=ap-south-1
ID=<InstanceId-output>
aws sts get-caller-identity
session-manager-plugin --version
aws ssm start-session --target "$ID" --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["8501"],"localPortNumber":["8501"]}'
```

Leave the command running and open <http://localhost:8501>. If that local port is in use, choose another
`localPortNumber` (for example `8601`). Never expose or share the forwarded operator dashboard.
AWS authorization is its access boundary; the dashboard has no separate operator login.

## Refresh code and images

Coordinate maintenance with everyone. Finish benchmarks/signing/captures, stop the lab in the full dashboard, and warn
evaluators that queries will be unavailable. A release refresh stages dependencies/images and then briefly stops the
dashboard services. Busy-node refusal is intentional, including a running but otherwise idle lab.

```bash
UPDATE=<UpdateDocument-output>
python3 deploy/aws/ssm-command.py --instance "$ID" --document "$UPDATE" --revision latest
```

The helper runs on your laptop from a repository checkout and waits for successful node execution.
Use a full published commit SHA instead of `latest` for a specific release. The team does not need broad Run Command.
After success, reload the browser and prepare/start the lab. Pulling an image or restarting a container alone does
not replace a running container's image; starting the lab recreates containers with the activated aliases.
Regenerate signed lab material when algorithm formats or signing pins changed.

Do not run `git pull`, switch branches, build images, or use legacy profile-tag image pulls on the managed node.
The checkout is intentionally detached at the release SHA. Make changes through pull requests on developer machines.

## Backup, stop and start

```bash
BACKUP=<BackupDocument-output>
python3 deploy/aws/ssm-command.py --instance "$ID" --document "$BACKUP"
aws ec2 stop-instances --instance-ids "$ID"
# Next session:
aws ec2 start-instances --instance-ids "$ID"
```

Finish/stop work before the backup, verify important run objects in S3, and export required pcaps separately.
The scheduled backup excludes pcaps; shutdown backup is best-effort. The bucket is versioned, but upload permission
still permits overwriting current objects. The team cannot permanently delete archived versions.
Only the account owner deletes stacks. See [README.md](README.md) for backup verification and recovery.

## Optional shell diagnostics

Only when the owner enabled `AllowTeamShell`:

```bash
aws ssm start-session --target "$ID"
systemctl status cipherops-dashboard cipherops-update --no-pager
curl -fsS http://127.0.0.1:8501/_stcore/health
sudo -A journalctl -u cipherops-update -u cipherops-sync --no-pager -n 80
sudo -A tail -n 80 /var/log/cipherops-bootstrap.log
```

Do not run Git as root or alter deployed files. Preserve any accidental local changes elsewhere before an update;
the updater refuses modified tracked files rather than discarding them.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| `AccessDenied` | Correct account/region/instance, MFA-backed session, stack's team policy; shell is disabled by default |
| `ExpiredToken` | Obtain a new MFA-backed temporary session |
| `SessionManagerPlugin is not found` | Install the Session Manager plugin |
| `TargetNotConnected` | Instance state, region, SSM agent registration and outbound access |
| Tunnel works but page is unavailable | Port choice, maintenance in progress, dashboard health/service logs |
| Refresh reports busy | Stop the lab through the UI and wait for jobs; do not kill someone else's workload |
| Refresh failed after submission | Inspect the command ID/output; do not assume submitting a command deployed anything |
