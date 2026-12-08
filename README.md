<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/cipherops-logo-dark.png">
    <img src="docs/media/cipherops-logo-light.png" alt="CipherOps" width="480">
  </picture>

  # CipherOps

  **PQC DNSSEC MTL benchmark using a reference implementation**

  AIORI Hackathon 3 · PS-036 · Team **A3-PS036-TC161**

  <p>
    <a href="https://codespaces.new/aiori-hackathon/A3-PS036-TC161"><img alt="Open in GitHub Codespaces" src="https://github.com/codespaces/badge.svg"></a>
    <a href="https://drive.google.com/file/d/1025mrm1UuBOhKuyuvE1sQzOqRZOkVMDG/view"><img alt="Problem statement PS-036" src="https://img.shields.io/static/v1?label=problem&message=PS-036&color=1E90FF&labelColor=0B1C2C&style=for-the-badge"></a>
    <a href="https://youtu.be/FaVfeO5WTV8"><img alt="Project video" src="https://img.shields.io/static/v1?label=video&message=YouTube&color=3A7BD5&labelColor=0B1C2C&style=for-the-badge&logo=youtube&logoColor=white"></a>
  </p>
</div>

Post-quantum DNSSEC signatures are large, so signed answers stop fitting in one UDP packet.
**Merkle Tree Ladder (MTL) mode** signs a zone once and gives each record a short proof instead.
CipherOps measures what that changes, against classical DNSSEC and against plain SLH-DSA, using the
[Verisign MTL](https://github.com/verisign/MTL) reference stack unmodified. It adds no cryptography of its own.

> **New to DNSSEC, post-quantum signatures or MTL?** Start with [Learn](docs/learn/README.md): three short animated
> walkthroughs and where the IETF drafts stand.

## For the panel

| | |
| :--- | :--- |
| **Solution proposed** | [Revised, 31 Oct 2026](hackathon/presentation/A3-PS036-TC161_2026-10-31.pdf) · [Level 1, 13 Oct 2026](hackathon/presentation/A3-PS036-TC161_2026-10-13.pdf) |
| **Project video** | [Team Intro - level 1](https://youtu.be/FaVfeO5WTV8) . [Level 2 - solution demo](https://youtu.be/rr-2rKe6dZE) . [Level 2 -Deliverables](https://youtu.be/Vj-sbfWenNY) |
| **Try it now (read-only)** | **[eval.cipherops.stream](https://eval.cipherops.stream)**: the saved benchmark results, Compare, Learn, and DNS lookups against the live lab. Nothing there can change the lab ([how it works](deploy/aws/MINIMAL.md)). Reachable while the team's AWS node is running.|
| **Submission** | [Deliverables](DELIVERABLES.md) · [readout](hackathon/readout.md) · [findings](hackathon/feedback.md) · [frozen results](hackathon/results/README.md) |
| **Knowledge Article By Faculty** | [PQC Algorithms - quick overview](https://youtu.be/JHi0ZwhpMB4) |

Numbers live in each run's `report.html` (frozen runs are in [hackathon/results](hackathon/results/README.md)), not in
the documentation, so they cannot go stale.

## What it measures

Five algorithms on zones of 50, 500 and 5,000 names: `slh-dsa-mtl` (SLH-DSA-SHA2-128s in MTL mode,
[Verisign MTL](https://github.com/verisign/MTL)), `slh-dsa` (the same algorithm directly, liboqs) and the classical
`ed25519`, `ecdsa-p256` and `rsa-2048` (OpenSSL). For each: signing time, verification time, signature and response
size, truncation, cache use and the cost of updating a zone.

Two tracks answer different questions and are never drawn on one chart:

| Track | What it is | Steps in the dashboard |
| --- | --- | --- |
| **Offline benchmark** | a C harness on one pinned core, no network: crypto cost and exact message sizes | ① Run → ② Results |
| **Simulated lab** | root, TLD and leaf NSD servers behind a validating Unbound, with packet capture: what a resolver sees | ① Prepare → ② Query → ③ Benchmark |

![CipherOps architecture](docs/architecture.png)

## Run it

You need Docker with Compose v2 and git. The first image build compiles OpenSSL, liboqs and MTL (tens of minutes);
the dashboard can pull ready-made images instead (**Manage images** on its Home page).

| Where | When to use it | How |
| --- | --- | --- |
| **AWS** | the full 5-hour run, or any timing you want to report | below, and [deploy/aws](deploy/aws/README.md) |
| **Local machine** | development, or the quick run | below, and [Getting started](docs/getting-started.md) |
| **Codespaces** | trying it with nothing installed | [Codespaces](docs/codespaces.md) |

**On AWS** (first publish a complete release and create the separate results bucket; see the
[AWS runbook](deploy/aws/README.md). No dashboard port is opened):

```bash
aws cloudformation deploy --region ap-south-1 --stack-name cipherops \
  --template-file deploy/aws/cipherops-node.yaml --capabilities CAPABILITY_IAM \
  --parameter-overrides ReleaseRevision=<full-published-SHA> ResultsBucket=<existing-results-bucket> \
    TeamUserName=team-cipherops
aws cloudformation describe-stacks --region ap-south-1 --stack-name cipherops \
  --query "Stacks[0].Outputs[?OutputKey=='DashboardTunnel'].OutputValue" --output text   # run what it prints, then open http://localhost:8501
```

Use an authorized temporary administrative role for CLI provisioning, never root access keys; console provisioning
is documented for a root-only owner. The node pulls digest-pinned images from `ghcr.io/aiori-hackathon` by default;
override `Registry` to use a digest-preserving public mirror (see the runbook). Main merges
publish releases and can refresh idle EC2 through SSM. Before deleting a stack, complete and verify an S3 backup
(pcaps require separate export). For `team-cipherops` IAM access see [ACCESS.md](deploy/aws/ACCESS.md);
for the full run and freezing its result, see
[results](hackathon/results/README.md#reproduce).

**Locally:**

```bash
git clone --branch main https://github.com/aiori-hackathon/A3-PS036-TC161.git && cd A3-PS036-TC161
python3.13 -m venv .venv && source .venv/bin/activate     # Python 3.12+
python -m pip install -r requirements-dashboard.txt
python -m streamlit run dashboard/live_lab/app.py
```

For dashboard and script workflows, including the `ietf127` and PowerDNS testbeds, follow
[Getting started](docs/getting-started.md).
Setting `CIPHEROPS_MINIMAL=1` starts a read-only copy of the dashboard, as hosted above. Commands for Linux, macOS and
Windows PowerShell: [minimal mode](deploy/aws/MINIMAL.md#run-it-locally).

[Dashboard guide](dashboard/live_lab/README.md) · [Scope and limits](docs/scope-and-limits.md) · all documents:
[docs/README.md](docs/README.md)

## Team and license

**A3-PS036-TC161**: Akash Joshi · Anitha Natarajan · Indu Radhakrishnan (faculty). MIT, see [LICENSE](LICENSE). Verisign
MTL, liboqs, OpenSSL, NSD and the rest keep their own licences and are built at pinned versions, never copied here: see
[third-party notices](THIRD_PARTY_NOTICES.md). CipherOps is not affiliated with or endorsed by Verisign. To cite it, see
[CITATION.cff](CITATION.cff).
