# Internet-Draft: draft-joshi-dnsop-mtl-dnssec-bench-00

*Measuring and Operating SLH-DSA-MTL DNSSEC in a Multi-Zone Hierarchy*

**Status: not submitted.** Before submission:

1. Make sure that everyone named in the draft agrees to it.
2. Commit this directory and push it to the public repository. Appendix B of
   the draft points to the files here.
3. If the draft is submitted on a later day, update `<date>` in the `.xml`
   file and render it again.

## Files

| Path | Content |
| --- | --- |
| `draft-joshi-dnsop-mtl-dnssec-bench-00.xml` | Editable source (RFCXML v3). Change only this file. |
| `draft-joshi-dnsop-mtl-dnssec-bench-00.txt`, `.html` | Rendered from the source |
| `artifacts/run-20261014-142918/` | Results of the run in Section 6, and the lab source code used for it |
| `artifacts/ksk-zsk-check/` | Results of the key scheme test in Section 7.1 |
| `tools/analyse_captures.py` | Derives three of the CSV files from the packet captures |
| `tools/check_numbers.py` | Compares the figures in the draft with the result files |

## Render and check

```
pip install xml2rfc
xml2rfc --text --html draft-joshi-dnsop-mtl-dnssec-bench-00.xml
python tools/check_numbers.py
npx @ietf-tools/idnits -m submission draft-joshi-dnsop-mtl-dnssec-bench-00.xml
```

Last checked on 5 December 2026 with xml2rfc 3.35.0 and idnits 3.3.0: no
errors, no nits, and all checks of `check_numbers.py` passed.

## Where each number comes from

Files are in `artifacts/run-20261014-142918/` unless another directory is
given. Unless the draft says otherwise, a figure is the median of three trials.

| Draft | Figures | Source |
| --- | --- | --- |
| Abstract, 6.1 | Ratios 35.0, 15.9, 2.2 and 1.9; 14%; 6.5% | `passes.csv`: `upstream_bytes`, `total_ms` |
| 3.1 | Hosts, addresses, zones, zone sizes | `lab-source/src/ecolab/config.py`, `run.json` |
| 3.2 | Resolver settings | `lab-source/src/ecolab/topology.py`, `run.json` |
| 3.2 | liboqs algorithm name | Source of the pinned MTL library, ldns and Unbound commits |
| 4.1 | Seed, Zipf exponents | `run.json` |
| 4.1 | 914, 86, 344 and 656 queries | `workload.csv` |
| 4.2 | Delays, UDP limits, trials | `run.json` |
| 6 | 120 passes, all validated, no drops | `passes.csv` |
| Tables 3 and 4 | All cells | `summary.csv`, recomputed from `passes.csv` |
| 6.1 | Ranges of upstream bytes; 93% to the SLD servers | `passes.csv`: `upstream_bytes`, `hop_sld_bytes` |
| 6.1 | 114 truncations = 23 + 91 | `response_sizes.csv` |
| 6.2 | Warm medians and p95 | `passes.csv` |
| 6.3 | 2322, 7856, 7961 and 31,940 bytes | `response_sizes.csv` |
| 6.3 | 0.48 to 0.88 seconds (lan) | `passes.csv`: `total_ms` |
| 7.1.1, 7.1.4 | Behavior of the code | mtl-mode-unbound, `src/validator/validator.c`, at the commits named there |
| Table 5 | Validated answers | `artifacts/ksk-zsk-check/ordered-queries/` |
| 7.1.3 | 998 of 1000; the two failed queries | `artifacts/ksk-zsk-check/full-workload/` |
| 7.3 | 21 to 24 full-signature queries | `response_sizes.csv` |
| 7.3 | Two root DNSKEY queries within 0.4 ms | `full_requests.csv` |
| Appendix A | Commits, Docker and kernel versions | `run.json` |

The packet captures (120 files, 248 MB) and the per-query log `queries.csv`
(19 MB) are too large for this directory. `capture_sha256.txt` lists their
digests. Keep the originals: they are needed to run `analyse_captures.py`.

## Key scheme test

The test used the lab code in `lab-source/` with `harness-changes.diff`
applied. The changes are a separate address range and container names, so that
the test could run beside the normal lab, and a higher Unbound log level.

To repeat it, build the images with `lab-source/docker/` and apply the diff in
`lab-source/`. Create a lab directory with the content of `lab-source/` in
`ecosystem/` and `lab-source/src/cipherops` in `src/cipherops`. Copy
`configs/*.yaml` to `ecosystem/configs/` and run `run-check.sh <lab directory>`.
The script signs the zones, sends the ordered queries three times for each key
scheme, and then runs the full workload once with separate KSKs and ZSKs. The
test on 3 December 2026 used prebuilt copies of the NSD and Unbound images with
the same commits; `full-workload/run.json` records the image identifiers.

## Relation to the older text

`ecosystem/drafts/` holds an earlier version of this draft, with figures from an
earlier run. Use the version in this directory.
