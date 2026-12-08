#!/usr/bin/env bash
# Publish the images of one stack to a registry, so a node can "Pull from registry" in the dashboard's Setup instead of
# building them. Run it on a machine that has the images (built or pulled) and is logged in to the registry:
#   docker login ghcr.io -u <user>          # a token with write:packages
#   scripts/publish_images.sh latest                       # offline + lab images of the `latest` stack
#   scripts/publish_images.sh draft06 simulated            # the lab images only (the offline harness needs `latest`)
#   CIPHEROPS_REGISTRY=ghcr.io/me/benchmark scripts/publish_images.sh latest
# Build with VCS_REF=$(git rev-parse HEAD) and VCS_URL set first. Publishes <stack>-sha-<full commit>, not mutable
# profile tags. Pass --output fragment.json to record registry digests for a release (see deploy/aws/README.md).
# A new GHCR package starts private; its owner must enable public pulls before provisioning a node.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "$#" -eq 0 ]; then
  echo "usage: scripts/publish_images.sh <stack> [offline|simulated|all] [--registry host/namespace] [--output fragment.json]" >&2
  exit 2
fi
export CIPHEROPS_REGISTRY="${CIPHEROPS_REGISTRY:-ghcr.io/aiori-hackathon}"
export CIPHEROPS_REGISTRY="${CIPHEROPS_REGISTRY,,}"
exec python3 scripts/release.py publish "$@"
