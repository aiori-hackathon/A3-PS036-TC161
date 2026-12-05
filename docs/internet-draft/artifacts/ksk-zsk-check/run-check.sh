#!/usr/bin/env bash
# Key scheme check (Section 7.1 of the draft).  Usage: run-check.sh <lab directory>
# <lab directory> holds the lab source (ecosystem/ and src/) with
# harness-changes.diff applied and the three files of configs/ copied
# to ecosystem/configs/.  See the README for details.
export MSYS_NO_PATHCONV=1
ROOT="$(cygpath -m "$(cygpath -l -w "$1")")"; cd "$ROOT/ecosystem"
for k in csk ksk-zsk; do
  docker run --rm --network none -v "$ROOT/ecosystem:/eco" -v "$ROOT/src:/work/src:ro" -e ECO_STACK=draft06 cipherops-eco-tools:draft06 "python3 -m ecolab prepare configs/$k.yaml" || exit 1
  C="work/kz-$k-draft06/compose.yml"
  docker compose -f "$C" up -d 2>/dev/null; sleep 4
  for i in 1 2 3; do docker exec kz-client /bin/bash -c "cd /eco && python3 -m ecolab smoke configs/$k.yaml" > "smoke-$k-$i.txt" 2>&1; done
  docker logs kz-unbound > "smoke-unbound-$k.log" 2>&1
  docker compose -f "$C" down -v 2>/dev/null
done
docker run --rm --network none -v "$ROOT/ecosystem:/eco" -v "$ROOT/src:/work/src:ro" -e ECO_STACK=draft06 cipherops-eco-tools:draft06 "python3 -m ecolab prepare configs/full.yaml --scenarios mtl" | tail -3
C="work/kz-full-draft06/compose.yml"
docker compose -f "$C" up -d 2>/dev/null; sleep 4
docker exec kz-client /bin/bash -c "cd /eco && python3 -m ecolab run configs/full.yaml --scenarios mtl --udp 1232 --profiles lan,wan --trials 1"
docker logs kz-unbound > unbound-full.log 2>&1
docker compose -f "$C" down -v 2>/dev/null
grep -h 'SMOKE' smoke-*.txt
