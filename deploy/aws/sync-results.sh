#!/usr/bin/env bash
# Invoked by systemd with /etc/cipherops/sync.env. Never deletes remote objects.
set -euo pipefail
exec 9>/var/lib/cipherops/sync.lock
flock -w 300 9
bucket="${RESULTS_BUCKET:?RESULTS_BUCKET is required}"
prefix="${RESULTS_PREFIX:?RESULTS_PREFIX is required}"
cd /opt/cipherops
aws s3 sync results/ "s3://$bucket/$prefix/offline/" --only-show-errors --exclude "work/*"
if [ -d ecosystem/results ]; then
  aws s3 sync ecosystem/results/ "s3://$bucket/$prefix/simulated/" \
    --only-show-errors --exclude "*.pcap" --exclude "*/pcap/*"
fi
