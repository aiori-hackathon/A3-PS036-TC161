#!/usr/bin/env bash
# Provision an Amazon Linux 2023 (x86_64) node for CipherOps. Run as root from inside a checkout of the repository;
# deploy/aws/cipherops-node.yaml clones it to /opt/cipherops and calls this script from the instance's user data.
#
#   REGISTRY       public source or digest-preserving mirror       (default ghcr.io/aiori-hackathon)
#   COMPOSE_VERSION  docker compose release to install             (default v5.6.1)
#   AUTO_UPDATE_ON_BOOT  reconcile latest stable release on boot   (default true; false for candidates)
#
# It installs Docker, Compose and Python, pulls the pinned images (instead of compiling them for tens of minutes), and
# runs the dashboard as a service bound to 127.0.0.1:8501. Nothing is exposed to the network: reach it through an SSM
# port-forward or an SSH tunnel. Exits non-zero if anything fails, which fails the CloudFormation stack.
set -euo pipefail

REGISTRY="${REGISTRY:-ghcr.io/aiori-hackathon}"
COMPOSE_VERSION="${COMPOSE_VERSION:-v5.6.1}"
AUTO_UPDATE_ON_BOOT="${AUTO_UPDATE_ON_BOOT:-true}"
case "$AUTO_UPDATE_ON_BOOT" in
  true|false) ;;
  *) echo "AUTO_UPDATE_ON_BOOT must be true or false" >&2; exit 2 ;;
esac
RUN_USER="${RUN_USER:-ec2-user}"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RESULTS_BUCKET="${RESULTS_BUCKET:?Set RESULTS_BUCKET to an existing private results bucket}"
RESULTS_PREFIX="${RESULTS_PREFIX:?Set RESULTS_PREFIX to a unique deployment prefix}"
AWS_REGION="${AWS_REGION:?Set AWS_REGION to the node region}"
REPOSITORY="${REPOSITORY:-aiori-hackathon/A3-PS036-TC161}"
RELEASE_REVISION="$(git -C "$REPO_DIR" rev-parse HEAD)"

log() { echo "[$(date -u +%FT%TZ)] $*"; }

log "node: $(nproc) vCPU, $(awk '/MemTotal/ {printf "%.0f", $2/1048576}' /proc/meminfo) GiB RAM, $(uname -r)"
if [ "$(nproc)" -lt 8 ]; then
  log "WARNING: the simulated lab pins containers to cores 2-5 and wants 8 vCPU; the offline harness needs at least 3."
fi

log "packages"
dnf -y install docker git python3.12 python3.12-pip awscli-2
systemctl enable --now docker
usermod -aG docker "$RUN_USER"

log "docker compose $COMPOSE_VERSION"
install -d /usr/local/lib/docker/cli-plugins
curl -fsSL -o /usr/local/lib/docker/cli-plugins/docker-compose \
  "https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-linux-x86_64"
checksum="$(mktemp)"
curl -fsSL -o "$checksum" \
  "https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-linux-x86_64.sha256"
(cd /usr/local/lib/docker/cli-plugins && sed 's/docker-compose-linux-x86_64/docker-compose/' "$checksum" | sha256sum -c -)
rm "$checksum"
chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
docker compose version

log "python environment in $REPO_DIR/.venv"
chown -R "$RUN_USER": "$REPO_DIR"
install -d -o "$RUN_USER" /opt/cipherops-venvs /opt/cipherops-staging
install -d /etc/cipherops /var/lib/cipherops
runuser -u "$RUN_USER" -- python3.12 -m venv "/opt/cipherops-venvs/$RELEASE_REVISION"
runuser -u "$RUN_USER" -- ln -s "/opt/cipherops-venvs/$RELEASE_REVISION" "$REPO_DIR/.venv"
runuser -u "$RUN_USER" -- "$REPO_DIR/.venv/bin/pip" install --quiet --upgrade pip
runuser -u "$RUN_USER" -- "$REPO_DIR/.venv/bin/pip" install --quiet -r "$REPO_DIR/requirements-dashboard.txt"
runuser -u "$RUN_USER" -- install -d "$REPO_DIR/results"

log "pulling the digest-pinned release from $REGISTRY"
cd "$REPO_DIR"
curl -fsSL "https://github.com/$REPOSITORY/releases/download/deploy-$RELEASE_REVISION/release.json" \
  -o /var/lib/cipherops/current-release.json
.venv/bin/python - "$RELEASE_REVISION" <<'PY'
import json
import sys
from pathlib import Path
m = json.loads(Path("/var/lib/cipherops/current-release.json").read_text())
if m["revision"] != sys.argv[1]:
    raise SystemExit("Release identity differs from the requested deployment")
PY
.venv/bin/python -B scripts/release.py pull /var/lib/cipherops/current-release.json --activate --registry "$REGISTRY"
.venv/bin/python - "$RUN_USER" "$REPOSITORY" "$REGISTRY" <<'PY'
import json
import sys
from pathlib import Path
Path("/etc/cipherops/node.json").write_text(json.dumps(
    dict(zip(("user", "repository", "registry"), sys.argv[1:]))) + "\n")
PY
printf 'RESULTS_BUCKET=%s\nRESULTS_PREFIX=%s\nAWS_DEFAULT_REGION=%s\n' \
  "$RESULTS_BUCKET" "$RESULTS_PREFIX" "$AWS_REGION" > /etc/cipherops/sync.env
chmod 600 /etc/cipherops/sync.env
cat > /etc/systemd/system/cipherops-sync.service <<EOF
[Unit]
Description=Back up CipherOps results to S3
Wants=network-online.target
After=network-online.target
[Service]
Type=oneshot
EnvironmentFile=/etc/cipherops/sync.env
ExecStart=/bin/bash $REPO_DIR/deploy/aws/sync-results.sh
EOF
cat > /etc/systemd/system/cipherops-sync.timer <<'EOF'
[Unit]
Description=Back up CipherOps results every 30 minutes
[Timer]
OnBootSec=15min
OnUnitActiveSec=30min
[Install]
WantedBy=timers.target
EOF
cat > /etc/systemd/system/cipherops-sync-shutdown.service <<EOF
[Unit]
Description=Best-effort results backup before shutdown
Wants=network-online.target
After=network-online.target
[Service]
Type=oneshot
RemainAfterExit=yes
EnvironmentFile=/etc/cipherops/sync.env
ExecStart=/bin/true
ExecStop=/bin/bash $REPO_DIR/deploy/aws/sync-results.sh
TimeoutStopSec=300
[Install]
WantedBy=multi-user.target
EOF
cat > /etc/systemd/system/cipherops-update.service <<EOF
[Unit]
Description=Reconcile the latest published CipherOps release on boot
Wants=network-online.target
After=network-online.target docker.service cipherops-dashboard.service
[Service]
Type=oneshot
ExecStart=/usr/bin/python3.12 $REPO_DIR/deploy/aws/update.py latest
TimeoutStartSec=1800
[Install]
WantedBy=multi-user.target
EOF

log "dashboard service"
cat > /etc/systemd/system/cipherops-dashboard.service <<EOF
[Unit]
Description=CipherOps dashboard
After=docker.service network-online.target
Requires=docker.service

[Service]
User=$RUN_USER
SupplementaryGroups=docker
WorkingDirectory=$REPO_DIR
Environment=CIPHEROPS_REGISTRY=$REGISTRY
Environment=CIPHEROPS_MANAGED_NODE=1
Environment=CIPHEROPS_MAINTENANCE_FILE=/var/lib/cipherops/maintenance
Environment=STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
ExecStart=$REPO_DIR/.venv/bin/python -m streamlit run dashboard/live_lab/app.py --server.address 127.0.0.1 --server.port 8501 --server.headless true
Restart=on-failure
KillMode=process

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now cipherops-sync.timer cipherops-sync-shutdown
systemctl start cipherops-sync
# Start the known-good release first. Future boots attempt reconciliation; a failure stays visible in systemd.
if [ "$AUTO_UPDATE_ON_BOOT" = true ]; then
  systemctl enable cipherops-update
else
  systemctl disable cipherops-update
  log "Boot reconciliation disabled; keeping the candidate until an explicit update"
fi
systemctl enable --now cipherops-dashboard

for _ in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8501/_stcore/health >/dev/null 2>&1; then
    log "dashboard is up on 127.0.0.1:8501"
    exit 0
  fi
  sleep 2
done
log "dashboard did not answer on 127.0.0.1:8501"
journalctl -u cipherops-dashboard --no-pager -n 40 || true
exit 1
