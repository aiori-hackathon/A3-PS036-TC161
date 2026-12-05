"""Check the figures in the rendered draft against the result files.

Usage: python tools/check_numbers.py   (from docs/internet-draft/)

Every expected value is computed from artifacts/ and formatted the way the
draft prints it.  The check passes only if that exact text is in the draft.
"""
import csv
import json
import pathlib
import re
import sys
from statistics import median

HERE = pathlib.Path(__file__).resolve().parent.parent
TXT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "draft-joshi-dnsop-mtl-dnssec-bench-00.txt"
RUN = HERE / "artifacts/run-20261014-142918"
KZ = HERE / "artifacts/ksk-zsk-check"

raw = TXT.read_text(encoding="utf8").replace("\f", "\n")
raw = re.sub(r"\nJoshi.*\[Page \d+\]\n", "\n", raw)
raw = re.sub(r"\nInternet-Draft .*\d{4}\n", "\n", raw)
text = re.sub(r"(?<=\w)- (?=[a-z0-9])", "-", re.sub(r"\s+", " ", raw))
rows_in_draft = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in raw.splitlines() if ln.strip().startswith("|")]


def load(p):
    with open(p, encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


passes, hops = load(RUN / "passes.csv"), load(RUN / "hops.csv")
summary, wl = load(RUN / "summary.csv"), load(RUN / "workload.csv")
sizes, fulls, caps = load(RUN / "response_sizes.csv"), load(RUN / "full_requests.csv"), load(RUN / "capture_check.csv")
run = json.loads((RUN / "run.json").read_text(encoding="utf8"))
results = []


def check(what, ok, source):
    results.append(bool(ok))
    print(f"{'ok  ' if ok else 'FAIL'} {what}  [{source}]")


def says(phrase, source):
    check(f'"{phrase}"', re.sub(r"\s+", " ", phrase) in text, source)


def vals(s, u, p, ps, col):
    v = [float(r[col]) for r in passes if (r["scenario"], r["udp_limit"], r["profile"], r["pass"]) == (s, str(u), p, ps)]
    assert len(v) == 3
    return v


def med(*a):
    return median(vals(*a))


SC = ["ecdsa", "ed25519", "mtl", "mixed-mtl", "slh-dsa"]
# summary.csv is the median of passes.csv
cols = ["median_ms", "p95_ms", "total_ms", "upstream_bytes", "upstream_queries", "upstream_truncated"]
check("summary.csv equals the medians of passes.csv",
      all(abs(float(r[c]) - med(r["scenario"], r["udp_limit"], r["profile"], r["pass"], c)) < 1e-6 for r in summary for c in cols), "summary.csv, passes.csv")
# Tables 3 and 4
for u in (1232, 4096):
    for s in SC:
        m = [med(s, u, "wan", "cold", c) for c in ("upstream_bytes", "upstream_queries", "upstream_truncated", "total_ms", "p95_ms", "median_ms")]
        row = [s, f"{m[0]:,.0f}", f"{m[1]:,.0f}", f"{m[2]:.0f}", f"{m[3] / 1000:.2f}", f"{m[4]:.1f}", f"{m[5]:.2f}"]
        check(f"table row UDP {u}: {' | '.join(row)}", row in rows_in_draft, "passes.csv")


def B(s, c="upstream_bytes", u=1232):
    return med(s, u, "wan", "cold", c)


for s in ("mtl", "mixed-mtl"):
    v = vals(s, 1232, "wan", "cold", "upstream_bytes")
    says(f"from {min(v):,.0f} to {max(v):,.0f} for {s}", "passes.csv")
says(f"moved {B('slh-dsa') / B('ecdsa'):.1f} times as many upstream bytes as ECDSA and {B('slh-dsa') / B('mtl'):.1f} times as many as MTL", "passes.csv")
says(f"was {B('slh-dsa', 'total_ms') / B('ecdsa', 'total_ms'):.1f} times that of ECDSA", "passes.csv")
says(f"MTL moved {B('mtl') / B('ecdsa'):.1f} times as many upstream bytes as ECDSA, and its summed client latency was {100 * (B('mtl', 'total_ms') / B('ecdsa', 'total_ms') - 1):.0f}% higher", "passes.csv")
says(f"about {B('mtl') / B('ecdsa'):.1f} times those of ECDSA P-256", "passes.csv")
check("about one sixteenth of SLH-DSA", round(B("slh-dsa") / B("mtl")) == 16 and "about one sixteenth" in text, "passes.csv")
says(f"mixed-mtl scenario moved {100 * (1 - B('mixed-mtl') / B('mtl')):.1f}% fewer", "passes.csv")
share = [int(r["hop_sld_bytes"]) / int(r["upstream_bytes"]) for r in passes if (r["scenario"], r["udp_limit"], r["profile"], r["pass"]) == ("mtl", "1232", "wan", "cold")]
says(f"because {100 * median(share):.0f}% of the upstream bytes", "passes.csv, hop_sld_bytes")
o = [B(s, "p95_ms") for s in SC if s != "slh-dsa"]
says(f"direct SLH-DSA ({B('slh-dsa', 'p95_ms'):.1f} ms) from the rest ({min(o):.1f} to {max(o):.1f} ms)", "passes.csv")
check("cold medians all about 3.6 ms", all(round(B(s, "median_ms"), 1) in (3.6, 3.7) for s in SC), "passes.csv")
# validity
check("120 passes; all validated, no SERVFAIL, timeout or drop", len(passes) == 120 and all(
    float(r["validated_pct"]) == 100 and r["queries"] == "1000" and not int(r["servfail"]) and not int(r["timeouts"]) and not int(r["capture_dropped"]) for r in passes), "passes.csv")
check("60 cold passes recomputed from captures agree", len(caps) == 60 and all(r["matches_passes_csv"] == "True" for r in caps), "capture_check.csv")
for s in ("ecdsa", "ed25519", "slh-dsa"):
    for u in ("1232", "4096"):
        got = {(r["upstream_bytes"], r["upstream_queries"], r["upstream_truncated"]) for r in passes if r["scenario"] == s and r["udp_limit"] == u and r["pass"] == "cold"}
        check(f"{s}, UDP {u}: identical counts in all 6 cold passes", len(got) == 1, "passes.csv")
check("no upstream queries in warm passes", all(r["upstream_queries"] == "0" for r in passes if r["pass"] == "warm"), "passes.csv")
w = {s: med(s, 1232, "wan", "warm", "median_ms") for s in SC}
says("{ecdsa:.2f} ms for ecdsa, {ed25519:.2f} ms for ed25519, ".format(**w) + f"{w['slh-dsa']:.2f} ms for slh-dsa, {w['mtl']:.2f} ms for mtl, and {w['mixed-mtl']:.2f} ms for mixed-mtl", "passes.csv")
w95 = [med(s, 1232, "wan", "warm", "p95_ms") for s in SC]
says(f"p95 was between {min(w95):.1f} ms and {max(w95):.1f} ms", "passes.csv")
lan = [med(s, u, "lan", "cold", "total_ms") / 1000 for s in SC for u in (1232, 4096)]
says(f"between {min(lan):.2f} and {max(lan):.2f} seconds (medians)", "passes.csv")
# workload
pos = [r for r in wl if r["kind"] == "positive"]
nx = [r for r in wl if r["kind"] != "positive"]
says(f"{len(pos)} queries are for existing records and {len(nx)} are for nonexistent names", "workload.csv")
check("nonexistent names all different", len({r["qname"] for r in nx}) == len(nx), "workload.csv")
d = len({(r["qname"], r["qtype"]) for r in wl})
says(f"contains {d} distinct combinations", "workload.csv")
says(f"The other {len(wl) - d} queries are repeats", "workload.csv")
# response sizes
sz = lambda s, u: [r for r in sizes if r["scenario"] == s and r["udp_limit"] == str(u)]  # noqa: E731
tr = sorted((int(r["udp_truncated"]), int(r["udp_full_option_queries"])) for r in sz("mtl", 1232) if r["profile"] == "wan")
t, f = tr[1]
says(f"Of the {t} truncations in the mtl scenario, {f} were responses to full-signature queries. The other {t - f}", "response_sizes.csv")
check("UDP 4096: truncations equal full-signature queries (mtl, mixed-mtl)", all(r["udp_truncated"] == r["udp_full_option_queries"] for s in ("mtl", "mixed-mtl") for r in sz(s, 4096)), "response_sizes.csv")
says(f"the largest was {max(float(r['udp_response_max']) for s in ('mtl', 'mixed-mtl') for r in sz(s, 4096)):.0f} bytes", "response_sizes.csv")
sl = sz("slh-dsa", 1232) + sz("slh-dsa", 4096)
says(f"between {min(float(r['tcp_response_min']) for r in sl):.0f} and {max(float(r['tcp_response_max']) for r in sl):,.0f} bytes long", "response_sizes.csv")
check("slh-dsa signatures all 7856 bytes", all(set(re.findall(r":(\d+)-(\d+)", r["rrsig_sizes"])) == {("7856", "7856")} for r in sl), "response_sizes.csv")
q = [int(r["udp_full_option_queries"]) for r in sizes if r["scenario"] == "mtl"]
says(f"between {min(q)} and {max(q)} full-signature queries", "response_sizes.csv")
g = {}
for r in fulls:
    if r["scenario"] == "mtl" and r["transport"] == "udp" and r["qname"] == "." and r["qtype"] == "DNSKEY":
        g.setdefault((r["udp_limit"], r["profile"], r["trial"]), []).append(float(r["ms"]))
check("12 mtl cold passes: two root DNSKEY full queries < 0.4 ms apart", len(g) == 12 and all(len(v) == 2 and max(v) - min(v) < 0.4 for v in g.values()), "full_requests.csv")
# versions and settings
env = run["environment"]
for k in ("ECO_UNBOUND_COMMIT", "ECO_MTL_COMMIT", "ECO_LDNS_COMMIT", "ECO_NSD_COMMIT"):
    says(env["client_env"][k], "run.json")
says(f"tag {env['client_env']['ECO_LIBOQS_TAG']}", "run.json")
says(f"{env['docker']['ServerVersion']} (Docker Desktop)", "run.json")
says(env["docker"]["KernelVersion"], "run.json")
lab = run["lab"]
says(f"seed {lab['seed']}", "run.json")
says(f"Zipf distributions with exponents {lab['workload']['zone_zipf_s']} and {lab['workload']['name_zipf_s']}", "run.json")
n = lab["network"]["profiles"]["wan"]
says(f"by {n['client_ms']} ms toward the client, {n['root_ms']} ms toward the root, {n['tld_ms']} ms toward the TLDs, and {n['sld_ms']} ms toward the SLD servers", "run.json")
check("NSEC3 iterations 0, CSK, 3 trials", lab["signing"]["nsec3_iterations"] == 0 and lab["hierarchy"]["key_scheme"] == "csk" and lab["trials"] == 3, "run.json")
# key scheme check
for s in ("ecdsa", "slh-dsa", "mtl"):
    c = {}
    for k in ("csk", "ksk-zsk"):
        n_ok = set()
        for i in (1, 2, 3):
            b = (KZ / f"ordered-queries/smoke-{k}-{i}.txt").read_text(encoding="utf8").split(f"[{s}]")[1].split("\n[")[0]
            n_ok.add((len(re.findall(r"^   ok .*AD=1", b, re.M)), len(re.findall(r"^   (?:ok|FAIL) ", b, re.M))))
        assert len(n_ok) == 1 and list(n_ok)[0][1] == 6
        c[k] = str(list(n_ok)[0][0])
    check(f"Table 5 row: {s} {c['csk']} {c['ksk-zsk']}", [s, c["csk"], c["ksk-zsk"]] in rows_in_draft, "ordered-queries/")
kp = load(KZ / "full-workload/passes.csv")
check("KSK+ZSK full workload: 998 of 1000 in each of 4 passes", len(kp) == 4 and all(float(r["validated_pct"]) == 99.8 for r in kp) and "998 of the 1000" in text, "full-workload/passes.csv")
ff = load(KZ / "full-workload/failed_queries.csv")
check("same two nonexistent names fail in every pass", len(ff) == 8 and len({r["qname"] for r in ff}) == 2 and {r["kind"] for r in ff} == {"nxdomain"}, "full-workload/failed_queries.csv")
ke = json.loads((KZ / "full-workload/run.json").read_text(encoding="utf8"))["environment"]
says(f"Docker Engine {ke['docker']['ServerVersion']}", "full-workload/run.json")
check("key scheme check used the same commits", ke["client_env"] | {"CIPHEROPS_GIT_SHA": 0, "ECO_LAB": 0} == env["client_env"] | {"CIPHEROPS_GIT_SHA": 0, "ECO_LAB": 0}, "full-workload/run.json")
check("no placeholders left", not re.search(r"OPEN-Q|TBD|TODO|FIXME|XXX|\[\[|@@", raw), "draft text")
print(f"\n{sum(results)} of {len(results)} checks passed")
sys.exit(not all(results))
