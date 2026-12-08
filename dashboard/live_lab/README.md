# Dashboard guide

The CipherOps dashboard is one Streamlit app for building the lab, querying it, benchmarking, comparing results and
learning the background. Hover the ⓘ icons for what each setting and measurement means.

```bash
python -m pip install -r requirements-dashboard.txt
python -m streamlit run dashboard/live_lab/app.py
```

For the Python virtual environment and local verification, start with [Getting started](../../docs/getting-started.md).
Needs Docker (except for **Learn** and for viewing saved results). On AWS or in Codespaces: [AWS](../../deploy/aws/README.md), [Codespaces](../../docs/codespaces.md).
For a first visit use the **Small** zone size, and use the **`draft06`** image version for any MTL-versus-plain
comparison: on `latest` the lab's Unbound answers SERVFAIL for plain SLH-DSA (the dashboard warns about it).
A read-only copy for visitors (`CIPHEROPS_MINIMAL=1`: results, Compare, Learn and lookups against a running lab, nothing
that changes it) is described in [minimal mode](../../deploy/aws/MINIMAL.md#run-it-locally), with the commands for Linux,
macOS and Windows PowerShell.

## Tracks and pages

The home page says what the lab is for, then lists the pages in the order a newcomer needs them: Learn, DNS testbed,
Offline benchmark, Compare.
The sidebar has this node's status and **Reset**. The two ways of benchmarking are tracks. A track is one page:
a **prerequisite panel** on top, then numbered steps; the sidebar shows the settings of the step you are on, and a tick
marks a finished step. Explanations are hidden unless **Help text** (sidebar) is on.

| Track / step | What it is for | Needs |
| --- | --- | --- |
| **Prerequisite** (offline) | `cipherops-bench:latest` is on this node and matches its stack profile; build or pull it | Docker |
| **Offline benchmark** ① Run | the harness on one pinned core, no network; pick *Quick check* or *Full run* | the image |
| ② Results | tables, charts and downloads of a saved run | a finished run |
| **Prerequisite** (DNS testbed) | the three lab images for the chosen version are on this node | Docker |
| **DNS testbed** · Live lab → Prepare | choose zone size and algorithms, **Sign zones**, **Start** the lab | the lab images |
| **DNS testbed** · Live lab → Query | switch algorithm, dig, cold/warm cache, packets (same session as Prepare; minimal keeps lookups) | a started lab |
| **DNS testbed** · Benchmark | independent suite: signs/measures its own lab per zone size (Live lab not required) | the lab images |
| **Compare** | *Algorithms side by side*, *Run against run*, and *Zone updates* | a finished benchmark |
| **Learn** | post-quantum DNSSEC and how MTL can help; what an operator does | nothing |
| **Adoption** | plugin contract for AIORI: shipped stacks and extension slots (other PQC / DNS stacks / drafts) | nothing |
| **Node images** (*Manage images* on Home) | both image sets in one place, with details, stack pins and terminal commands | Docker |
| **Reset** (the red circle in Home's sidebar) | clear only the scopes you pick (session, captures, runs, signed zones, cache) | nothing |

Old links still work: `?tile=lab`, `?tile=live` and `?tile=benchmark` open the matching DNS testbed step, and
`?tile=offline&step=run` opens a step directly.

### Topology depiction in Overview

**DNS testbed → Live lab → Prepare → Overview** includes a collapsed **How this lab maps to real-world DNS**
section above the readiness metrics. The left diagram explains the Internet roles; the right uses this lab's container status snapshot.
Select a role to see every matching container, its address (once signing generates Compose), image and state.
Use the existing sidebar **Refresh** to update; no extra polling or automatic queries are introduced.
Running means a container process is up, not that DNS queries or validation have succeeded. Unknown status and
zones requiring a restart are explicitly labelled. The existing container table is under **Container details**.

**How the lab models real networks** explains benchmark-only `tc netem` shaping, outgoing delays and loss.
It does not claim that configured benchmark profiles are applied to the interactive lab.

### Standalone topology preview

Open [the topology preview](assets/topology_preview.html) in a browser, or serve it locally from the repository root:

```bash
python3 -m http.server 8766 --bind 127.0.0.1 --directory dashboard/live_lab/assets
```

Visit `http://127.0.0.1:8766/topology_preview.html`. This independent page needs neither Streamlit nor Docker and is
not connected to lab controls. It depicts real-world DNS roles on the left and their Docker
counterparts on the right; selecting a role highlights both and explains the mapping. The `test.` hierarchy,
container names and addresses illustrate the default NSD topology, not current running state. Leaf authoritative
servers are included to complete the lookup path. Overview embeds the same depiction with the lab's status data;
opening this file directly still shows the illustrative, non-live preview.

## Chitti, the helper robot

The small robot at the bottom right answers questions about this project. It works without
extra software. With [Ollama](https://ollama.com) and a model on the same computer, for example `ollama pull llama3.2`, it also
understands casual wording. A green antenna and **AI on** in the chat show that it is connected. Without Ollama the antenna is
grey and the words are not there. Both change by themselves, at most half a minute after Ollama starts or stops.

- **Where answers come from.** Numbers are read from the saved runs with the same code as **Compare**. Common questions have
  a hand-written answer. Anything else is looked up in the project's documents, and the local model only puts the paragraph
  into words. Every answer names its source, and questions stay on this computer.
- **Casual questions.** When the code is not sure what was meant, the model picks the closest of about 30 questions that have a
  ready answer. It replies with a number only, so it cannot make up an answer. The robot shows how it took the question ("I
  took that as: …"). When the model is not sure either, the robot asks which one was meant.
- **When something fails, it offers to look.** After a failed action, or a lookup with SERVFAIL or no reply, it asks "Want me to
  look?". You can also ask why something does not work, or paste an error message. It reads the error, the container list, the
  last lookup, the resolver's log and the lab version, and says what happened, why, and what to do, with the line that shows
  it. It knows about 30 problems (`PROBLEMS` in `doctor.py`). When the code does not recognise a message, the model may pick one of
  them, and the answer is then marked as a guess. Otherwise it says that it does not know and shows the message.
- **What it will not do.** It only reads: it cannot change the lab, start a run or delete anything. It does not guess numbers
  or put offline and lab timings side by side, and it says so when it does not know. If the model adds a number, a negation
  or an explanation the paragraph does not have, the paragraph itself is shown. That check is careful, not perfect.
- **It explains the Live lab without being asked.** A note beside it says which algorithms are signed, which containers Start
  launches, when they are all ready, and which single algorithm is answering. It comes back when something changes, and warns
  when a container is missing or the zones were signed again while the old ones are still being served. This is plain code
  over the lab's real state (`lab_guide.py`), not the model, and Prepare → **Overview** shows the same with every container by
  name.
- **It sleeps while a benchmark runs**, because the model would use the CPU that is being timed.

Every 45 seconds it walks along the bottom of the page and back, unless the chat is open (`WALK_EVERY` in
`assets/robot.html`; it stays put for visitors whose system asks for reduced motion).

Settings: `CIPHEROPS_BOT=0` turns it off, `CIPHEROPS_BOT_MODEL` picks another model, `OLLAMA_HOST` another address. The code is
`bot.py` (what it says), `doctor.py` (what went wrong), `ui/robot.py` (the panel) and `assets/robot.html` (the robot); tests are
in `tests/test_bot.py` and `tests/test_doctor.py`.

## Benchmark

### Offline (harness)

Times every signing and verification call on one dedicated core with no network, and counts DNS message bytes. Choose a
**Quick check** (20 / 60 / 200 names, 3 runs) or the **Full run** (50 / 500 / 5,000 names, 10 runs, about 5 hours) and
press **Run offline benchmark**. It builds the pinned image on first use, then runs as a background job: you can leave
the page, and **Results** fills in when it finishes. While it runs, image builds, signing and the DNS testbed benchmark
are refused, because anything else on the CPU would distort the timings.

It is the same harness as `scripts/run_benchmark.sh`; the output is `results/runs/<id>/`
([outputs reference](../../docs/outputs-reference.md)).

The Run step has a collapsed **How offline code maps to DNS operations** depiction, available before and during
a run. A flow diagram shows workload inputs, the C harness, three library paths, measured artifacts and Python analysis.
The detailed mapping is collapsed beneath it and maps zone preparation, signing, verification, response/cache accounting and zone updates to the Python
runner and C harness. It distinguishes Verisign MTL from liboqs's plain SLH-DSA and OpenSSL's classical baselines,
and measured cryptographic calls/encoded message sizes from modelled transport. The cache measurement uses
dnspython, not Unbound; the offline path does not run live servers or validate a delegation chain.

### DNS testbed (Verisign stack)

For each zone size (default 50, 500 and 5,000 names) one press of **Run benchmark** builds the hierarchy, signs it with
every chosen algorithm (timed), repeats signing and verification on sample zones, starts the lab, replays the same
seeded query workload with repeated cold-cache and warm-cache runs, and stops the lab. It needs only the built images,
runs in the background, and writes `ecosystem/results/suites/<id>/`.

- **Algorithms:** SLH-DSA-SHA2-128s with MTL (`mtl`) and without (`slh-dsa`), using Verisign's MTL-mode ldns, NSD and
  Unbound. `ecdsa` is an optional classical reference.
- **Signing and verification time:** each signing repeat signs two sample zones; a straight line through them gives a
  fixed cost per zone and a cost per signature, applied to every zone of the size. This is an extrapolation and is
  labelled as one. The full zones are also signed once, and that time is shown next to it.
- **Response size, truncation, cache size, latency:** measured in the resolver run, per tier (root, TLD, leaf), cold and
  warm. Latency is reported as p50 and p95.
- **Runs and statistics:** default 5 runs and 5 signing repeats, each preceded by one discarded warm-up. The bracketed
  interval is a distribution-free interval of the median; its real coverage is 94% for 5 runs (75% for 3; at least 6
  are needed for 95%). See [methodology §6.2](../../docs/methodology.md#62-statistics).
- **Failed queries are not data.** Latency counts answered queries only (NOERROR, NXDOMAIN). A run with any SERVFAIL,
  timeout or other failure is marked invalid and left out of every figure; its failures stay counted and a warning is
  shown. An algorithm the resolver cannot validate therefore shows no numbers.
- **Not core-pinned.** Lab containers share all host CPUs and the CPU governor is recorded, not changed. Use bytes and
  relative comparisons; treat absolute milliseconds as indicative.
- **Recorded.** Every setting, the workload, network profiles, pinned images and host are stored in `suite.json` (git
  commit and whether the tree was modified, CPU, memory, kernel, governor, Docker version, component versions, image
  IDs) and shown under *Settings and environment recorded*. A finished benchmark also writes `report.md`, `report.html`
  and `figures/`; regenerate with `python -m live_lab.suite_report <suite-id>` from a shell with `dashboard` on
  `PYTHONPATH`.

Compare says under each chart how its figure was obtained. The analytical figures (signature storage from the draft's
size formulas) are only in the suite report, apart from the measured cache.

### The prerequisite: images on this node

Each track's panel (and the **Node images** page) only makes sure the pinned images are on the benchmark node; it signs
and measures nothing. There are two independent image sets:

- **Offline benchmark**: `cipherops-bench:latest`. The version is fixed, because the harness needs the stack whose
  liboqs has the FIPS 205 names.
- **DNS testbed**: `cipherops-eco-{nsd,unbound,tools}:<version>`, or `pdns` instead of `nsd` for
  `powerdns-draft06`. Pick `draft06`, `latest`, `ietf127`, or `powerdns-draft06` in the lab version selector.

When something is missing the panel shows what and offers, inline, how to get it:

- **Build locally** compiles OpenSSL, liboqs and MTL once (tens of minutes) and the lab servers on top, all from
  `docker/Dockerfile`.
- **Pull from registry** downloads images someone published (default
  `ghcr.io/aiori-hackathon`, or the `CIPHEROPS_REGISTRY` environment variable) and tags them with the
  local names. This is the legacy profile-tag path for unmanaged developer nodes. The release publisher
  `scripts/publish_images.sh <stack>` now requires images built with `VCS_REF` equal to the current clean commit and
  publishes commit-qualified tags/digest fragments, not mutable profile aliases. Managed AWS dashboards set
  `CIPHEROPS_MANAGED_NODE=1` and refuse ad-hoc image builds/pulls: refresh a complete release through SSM instead.
  See [AWS publishing and refresh](../../deploy/aws/README.md). A new GitHub package starts private; enable public pulls.

Both run as a background job with a live log. Afterwards each image is checked against the stack profile
(`ecosystem/stacks/<stack>.env`) through the `io.cipherops.*` labels it carries; the **Images** tab shows ready,
missing or does-not-match for each, and Benchmark and Lab only use images that pass. The same is available as
`python scripts/images.py status|build|pull`. The offline harness needs the `latest` stack (its liboqs has the FIPS
205 names); the lab uses the selected version. For a concise verification checklist, see
[Getting started](../../docs/getting-started.md#test-the-new-dns-testbed-versions).

### Numbers you can change

| Where | Numbers | Needs signing again |
| --- | --- | --- |
| DNS testbed · Live lab → Prepare → Zone size → **Custom…** | TLDs, leaf zones, names per leaf zone, leaf servers, seed | yes |
| DNS testbed ③ Benchmark → **Workload mix** | NXDOMAIN share, zone and name popularity skew, query timeout | no |
| DNS testbed ③ Benchmark → **Network profiles** | delay to client, root, TLD and leaf, and loss, for WAN and lossy | no |

Prepare shows a **Planned lab** card (zones, names, containers, rough signing time) and the exact YAML. A custom shape
gets its own lab folder named after a hash of its numbers (`eco-ui-custom-<hash>`), so results from different shapes
never mix. Only one lab runs at a time: Start stops any other.

Name a benchmark in the sidebar; it is stored with the date and time (`<YYYYMMDD-HHMMSS>_<name>`). Live captures take an
optional name the same way. Names keep letters, digits, `-` and `_`.

## Compare

- **Algorithms side by side:** one run. The result in a sentence, four figures for the focus pair, one chart (pick the
  metric) and one table with every algorithm.
- **Run against run:** two saved runs, or one DNS testbed run on two networks (LAN against WAN, LAN against LAN). One line
  says what differs; across two networks only what the network can change is compared.
- **Zone updates:** what a zone change costs, from the offline zone-update experiment
  ([methodology §6.4](../../docs/methodology.md#64-evolving-zone-mtl-on-a-series-that-keeps-growing)): re-sign time and
  signature bytes per answer.

Offline and DNS testbed data are never drawn together. Intervals, zone growth, earlier signatures, bytes by tier and the
other detail are in each run's report and CSV files.

## Signing replay and live progress

After **Sign zones**, Live lab → Prepare opens an animated replay of how the hierarchy was signed (also under its **Signing
replay**). It plays bottom-up: leaf zones, TLDs, then the root, with each DS record travelling to its parent. For `mtl`
the RRsets become leaves of a Merkle tree, the ladder is signed once and each RRset keeps a short path; for the other
algorithms every RRset is signed on its own, with a bar per signature on one scale. Counts, times and bytes are
**measured** from the signing manifest, signature and ladder sizes are **analytical**, and the tree shape is
**illustrative** (drawn from each zone's real signature count, because the signing library does not report its tree).
Code: `prepare_story.py`, `assets/prepare_player.html`.

Building images, signing and the offline run are background jobs (`build_job.py`, `prepare_job.py`, `offline_job.py`;
state in `ecosystem/jobs/`). The page shows their progress and log live, offers **Cancel**, and can be reloaded or
closed and picked up again.

A signature count is the number of real RRSIG records in the signed zone: a leaf zone has 2 per name (its record and its
NSEC3 proof) plus 7 of its own, a TLD 2 per child plus 7, the root 2 per TLD plus 8 (Small = 55, Medium = 353).
