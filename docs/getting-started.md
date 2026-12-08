# Local setup and verification

Run these commands from the repository root. This guide uses Linux/macOS; for Windows, use the PowerShell activation
command below and the existing [benchmark](../scripts/run_benchmark.ps1) and [testbed](../ecosystem/scripts/eco.ps1)
scripts.

## 1. Set up

You need Git, **Python 3.12 or newer** (Python 3.13 is verified), and Docker with Compose v2 running. Allow at least
3 CPU cores and 6 GB RAM; the testbed smoke configuration uses CPU IDs 2–5. Image builds can take tens of minutes.
On a shared Docker host, check with other users before starting the testbed: it uses fixed container names and a
private `10.53.0.0/24` network.

```bash
# If you already have this checkout, cd into it instead of cloning.
git clone --branch main https://github.com/aiori-hackathon/A3-PS036-TC161.git
cd A3-PS036-TC161
git status --short --branch

python3.13 -m venv .venv              # or another supported Python 3.12+ executable
source .venv/bin/activate
python -m pip install -r requirements-dashboard.txt
docker compose version
docker info
```

In Windows PowerShell, create the environment with `py -3.13 -m venv .venv` and activate it with
`.\.venv\Scripts\Activate.ps1`. Use `python -m pip install -r requirements-dashboard.txt` afterwards.
Reactivate the environment in each new terminal. In an existing checkout, check `git status` before switching to `main`;
do not discard uncommitted changes. The testbed versions described here are available on `main` after they are merged.

## 2. Run the dashboard

```bash
python -m streamlit run dashboard/live_lab/app.py
```

Open [http://localhost:8501](http://localhost:8501). On **Home → Manage images**, pull or build the required images:
`latest` for the offline benchmark and your chosen DNS testbed version below. Check that they show as ready; pulls require
registry access, and builds need internet access and time.

| Use case | Steps | Check |
| --- | --- | --- |
| Offline benchmark | **Offline benchmark → Run** → **Quick check** → **Run offline benchmark** → **Results** | A finished run has tables, charts and a report. |
| DNS testbed | **DNS testbed → Live lab → Prepare** → choose a version, **Small** and algorithms → **Sign zones** → **Start** → **Query** | A lookup returns `NOERROR` and `AD=yes`, not SERVFAIL or a timeout. |
| DNS testbed benchmark | **DNS testbed → Benchmark** → choose a small run → **Run benchmark** | Review results and failures; invalid runs are excluded from figures. |
| Compare | **Compare** → choose a finished run | Charts and tables appear for that track. |

Use **Stop** in Live lab → Prepare when finished. Stop Streamlit with `Ctrl+C`. Offline and testbed results are separate
tracks and are not compared on the same chart. See the [dashboard guide](../dashboard/live_lab/README.md) for details.

### Test the new DNS testbed versions

Select the version above the testbed steps, then sign and start fresh zones for each:

| Version in dashboard | Profile | Try in **Algorithms** |
| --- | --- | --- |
| Newest Verisign (Nov 2026) | `ietf127` (experimental) | `mtl`, `slh-dsa`, `ecdsa` |
| PowerDNS · Condensed MTL | `powerdns-draft06` | `mtl`, `slh-dsa`, `ecdsa`; or `ml-dsa-mtl`, `ml-dsa` |

In **Query**, select a signed **Active algorithm** and run the preset lookup through Unbound. Check `NOERROR` and
`AD=yes`; repeat for the other algorithms. Stop the lab before switching versions. The same choices are also available
under **Home → Adoption → Playable lanes**.

## 3. Run from scripts

Keep the virtual environment active. Check image status first; if needed, build the images with the commands below
(or pull them via **Manage images**). The offline script normally builds the image itself; `CIPHEROPS_SKIP_BUILD=1`
uses the already checked image.

```bash
python scripts/images.py status --stack latest
python scripts/images.py status --stack draft06
python scripts/images.py status --stack ietf127
python scripts/images.py status --stack powerdns-draft06
# If missing or mismatched:
python scripts/images.py build --stack latest --mode offline
python scripts/images.py build --stack draft06 --mode simulated
python scripts/images.py build --stack ietf127 --mode simulated
python scripts/images.py build --stack powerdns-draft06 --mode simulated
```

### Offline benchmark

```bash
CIPHEROPS_STACK=latest CIPHEROPS_SKIP_BUILD=1 bash scripts/run_benchmark.sh preflight
# Continue only if the verdict is GO:
CIPHEROPS_STACK=latest CIPHEROPS_SKIP_BUILD=1 bash scripts/run_benchmark.sh configs/quick.yaml
```

Open `results/runs/<run-id>/report.html`, or the run in **Offline benchmark → Results** and **Compare**. The default
full run (`bash scripts/run_benchmark.sh`) takes about 5 hours. Both commands pin CPU ID 2; if unavailable, pass an
available CPU ID as the second argument, e.g. `bash scripts/run_benchmark.sh configs/quick.yaml 0`.

Optional: replay a completed offline run against a real NSD with one network profile:

```bash
RUN_ID=REPLACE_WITH_RUN_FOLDER_NAME
bash scripts/run_live.sh "$RUN_ID" lan 1232 1
```

Replace `RUN_ID` with the folder name, not the full path. This requires Docker's `NET_ADMIN` capability.

### DNS testbed smoke test

This small script-driven run signs zones, starts the lab and checks validated DNS answers for `ecdsa`, `slh-dsa`
and `mtl`. It can conflict with another running testbed. Choose `draft06`, `ietf127` or `powerdns-draft06`;
make sure that version's images are ready first.

```bash
STACK=ietf127  # or draft06 or powerdns-draft06
docker run --rm --network none -e "ECO_STACK=$STACK" \
  -v "$PWD/ecosystem:/eco:z" -v "$PWD/src:/work/src:ro,z" \
  "cipherops-eco-tools:$STACK" 'python3 -m ecolab prepare configs/smoke.yaml --jobs 2'
docker compose -f "ecosystem/work/eco-smoke-$STACK/compose.yml" up -d
docker compose -f "ecosystem/work/eco-smoke-$STACK/compose.yml" exec -T client \
  python3 -m ecolab smoke configs/smoke.yaml
docker compose -f "ecosystem/work/eco-smoke-$STACK/compose.yml" down
```

Expect `SMOKE PASSED`; failures or timeouts mean the testbed is not ready. Run the final `down` command even after a
failed smoke test. The lab uses CPU IDs from [smoke.yaml](../ecosystem/configs/smoke.yaml); adjust those to available
IDs if needed. For a script-driven testbed benchmark, replace `smoke` with `run` in the `exec` command; output is under
`ecosystem/results/eco-smoke-<stack>/`. It is separate from dashboard benchmark suites.

## 4. Verify and troubleshoot

```bash
python -m pytest -m "not harness" -q
```

The host tests should pass; skips are reported separately. The preflight above checks the compiled reference library.

| Problem | What to check |
| --- | --- |
| Install fails on Python 3.11 | Use Python 3.12+; the pinned NumPy requires it. |
| Image missing or mismatched | Build or pull the matching stack in **Manage images**, then check status again. |
| `cpuset` error | Use available CPU IDs for the offline command or the testbed config. |
| Plain SLH-DSA returns SERVFAIL | Use `draft06` for the testbed; this is a known limitation of `latest`. |
| Docker-created files have permission errors | Use the dashboard's scoped **Reset**; check what it will remove before confirming. |

More: [outputs reference](outputs-reference.md) · [scope and limits](scope-and-limits.md) · [AWS](../deploy/aws/README.md) ·
[Codespaces](codespaces.md).
