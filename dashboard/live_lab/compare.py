"""Side-by-side comparison of scenarios (signing, size, bytes on the wire, cache).

Pure functions over what the lab already writes to disk: the Prepare manifests (signing and
verification time, signed size) and a saved benchmark run's ``summary.csv`` (bytes per hop,
truncation, cache memory, cold and warm latency). Nothing here talks to Docker.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

_SRC = Path(__file__).resolve().parents[2] / "src"
if str(_SRC) not in sys.path:
    sys.path.append(str(_SRC))
from cipherops import analytical  # noqa: E402  (formula module: draft section 12 maxima)
from cipherops.codepoints import MTL_SECURITY_PARAMETER_N, SLH_DSA_SHA2_128S_SIG_BYTES  # noqa: E402

ORDER = ["rsa", "ecdsa", "ed25519", "slh-dsa", "mixed-mtl", "mtl"]
COLORS = {
    "rsa": "#7f8fa9", "ecdsa": "#4c78a8", "ed25519": "#9aa9c4",
    "slh-dsa": "#e4572e", "mixed-mtl": "#8e6bbf", "mtl": "#2e9e6f",
}


def order_scenarios(names) -> list[str]:
    names = list(dict.fromkeys(names))
    known = [s for s in ORDER if s in names]
    return known + sorted(s for s in names if s not in ORDER)


def bench_by_scenario(summary: pd.DataFrame, profile: str | None = None,
                      udp_limit: int | None = None) -> pd.DataFrame:
    """One row per scenario from a benchmark ``summary.csv`` (cold and warm pass side by side)."""
    cols = ["scenario", "cold_ms", "cold_p95_ms", "warm_ms", "upstream_bytes", "upstream_queries", "truncated", "tcp_conns",
            "client_bytes", "root_bytes", "tld_bytes", "sld_bytes", "cache_rrset", "cache_message"]
    if summary is None or summary.empty:
        return pd.DataFrame(columns=cols)
    s = summary
    if profile is not None and "profile" in s:
        s = s[s["profile"] == profile]
    if udp_limit is not None and "udp_limit" in s:
        s = s[s["udp_limit"] == udp_limit]

    def pick(frame: pd.DataFrame, col: str) -> float | None:
        if col not in frame or frame[col].dropna().empty:
            return None
        return float(frame[col].dropna().iloc[0])

    rows = []
    for scenario, g in s.groupby("scenario", sort=False):
        cold, warm = g[g["pass"] == "cold"], g[g["pass"] == "warm"]
        rows.append({
            "scenario": scenario,
            "cold_ms": pick(cold, "median_ms"),
            "cold_p95_ms": pick(cold, "p95_ms"),
            "warm_ms": pick(warm, "median_ms"),
            "upstream_bytes": pick(cold, "upstream_bytes"),
            "upstream_queries": pick(cold, "upstream_queries"),
            "truncated": pick(cold, "upstream_truncated"),
            "tcp_conns": pick(cold, "upstream_tcp_connections"),
            "client_bytes": pick(cold, "hop_client_bytes"),
            "root_bytes": pick(cold, "hop_root_bytes"),
            "tld_bytes": pick(cold, "hop_tld_bytes"),
            "sld_bytes": pick(cold, "hop_sld_bytes"),
            "cache_rrset": pick(cold, "mem.cache.rrset"),
            "cache_message": pick(cold, "mem.cache.message"),
        })
    return pd.DataFrame(rows, columns=cols)


def lookup_problems(summary: pd.DataFrame | None) -> list[str]:
    """Plain-language notes about passes in which lookups failed. Such passes are left out of every figure, so a
    scenario that cannot be resolved shows no numbers instead of misleadingly fast ones."""
    if summary is None or summary.empty or "failed" not in summary:
        return []
    out = []
    for _, r in summary.iterrows():
        failed = int(r.get("failed") or 0)
        trials, valid = int(r.get("trials") or 0), int(r.get("valid_trials") if "valid_trials" in r else r.get("trials") or 0)
        if failed or valid < trials:
            out.append(f"**{r['scenario']}** ({r.get('profile', '?')}, {r.get('pass', '?')} pass): {failed} lookup(s) "
                       f"failed (SERVFAIL {int(r.get('servfail') or 0)}, timeouts {int(r.get('timeouts') or 0)}); "
                       f"{valid} of {trials} passes valid and used for the figures")
    return out


def analytical_by_scenario(rows: list[dict]) -> pd.DataFrame:
    """Formula-derived (draft section 12) signature storage per scenario; never measured.

    Per zone: direct SLH-DSA is N x 7,856 B; MTL is N maximum condensed signatures plus one maximum
    signed ladder. N is the zone's RRSIG count. Classical scenarios are left out.
    """
    n = MTL_SECURITY_PARAMETER_N
    total: dict[str, float] = {}
    for r in rows:
        alg, cnt = str(r.get("algorithm", "")), int(r.get("rrsig_count") or 0)
        if cnt <= 0 or not alg.upper().startswith("SLH-DSA"):
            continue
        if "MTL" in alg.upper():
            b = cnt * analytical.max_condensed_signature(n, cnt) + analytical.max_signed_ladder(
                n, cnt, SLH_DSA_SHA2_128S_SIG_BYTES)
        else:
            b = cnt * SLH_DSA_SHA2_128S_SIG_BYTES
        total[r["scenario"]] = total.get(r["scenario"], 0) + b
    return pd.DataFrame({"scenario": list(total), "analytic_sig_bytes": list(total.values())},
                        columns=["scenario", "analytic_sig_bytes"])


# ─────────────────────────── benchmark suites (several dataset sizes) ───────────────────────────

ECO = Path(__file__).resolve().parents[2] / "ecosystem"


def load_suite(suite_dir: Path) -> dict | None:
    """Everything a finished suite stored: parameters, signing trials, full-zone signing, per-size runs."""
    meta = suite_dir / "suite.json"
    if not meta.is_file():
        return None
    suite = json.loads(meta.read_text(encoding="utf-8"))
    parts = [pd.read_csv(f).assign(dataset=int(f.stem.rsplit("_", 1)[1]))
             for f in sorted(suite_dir.glob("signing_trials_*.csv"))]
    trials = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    full_csv = suite_dir / "signing_full.csv"
    full = pd.read_csv(full_csv).rename(columns={"size": "dataset"}) if full_csv.is_file() else pd.DataFrame()
    bench, runs = {}, {}
    for key, d in (suite.get("sizes_detail") or {}).items():
        run_dir = ECO / "results" / d["tag"] / d["run_folder"]
        f = run_dir / "summary.csv"
        if f.is_file():
            bench[int(key)] = pd.read_csv(f)
        rj = run_dir / "run.json"
        if rj.is_file():
            try:
                runs[int(key)] = json.loads(rj.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
    return {"path": suite_dir, "suite": suite, "trials": trials, "full": full, "bench": bench, "runs": runs,
            "datasets": sorted(int(k) for k in (suite.get("sizes_detail") or {}))}


def signing_trial_stats(trials: pd.DataFrame, full: pd.DataFrame) -> pd.DataFrame:
    """Per dataset and scenario: the dataset-wide sign and verify time estimated from the repeated sample trials
    (median over trials, distribution-free CI of the median), next to the single full signing run that was actually served.

    Each trial signs two sample zones. A straight line through them gives a fixed cost per zone and a cost
    per RRSIG; applying it to every zone of the dataset gives the estimate. It is an extrapolation and is
    labelled as one wherever it is shown."""
    from cipherops.stats import median_ci

    cols = ["dataset", "scenario", "trials", "sample_names", "sample_rrsigs", "sign_ms_per_rrsig", "sign_fixed_s",
            "dataset_rrsigs", "est_sign_s", "est_sign_lo", "est_sign_hi", "est_verify_s", "est_verify_lo",
            "est_verify_hi", "full_sign_s", "full_verify_s", "signed_bytes", "zones"]
    if trials is None or trials.empty:
        return pd.DataFrame(columns=cols)
    def line(points: list[tuple[float, float]]) -> tuple[float, float]:
        """(fixed seconds per zone, seconds per RRSIG) through the sample points; origin line if only one."""
        (r1, t1), (r0, t0) = max(points), min(points)
        slope = (t1 - t0) / (r1 - r0) if len(points) > 1 and r1 != r0 else t1 / r1
        if slope <= 0:                                   # noise at tiny sizes: fall back to a pure per-RRSIG cost
            return 0.0, t1 / r1
        return max(t1 - slope * r1, 0.0), slope

    rows = []
    for (ds, sc), g in trials.groupby(["dataset", "scenario"], sort=False):
        f = full[(full["dataset"] == ds) & (full["scenario"] == sc)] if not full.empty else full
        zone_rr = [float(x) for x in f["rrsig_count"]] if len(f) else [float(g["rrsigs"].max())]
        est_sign, est_ver, per_sign, fixed_sign = [], [], [], []
        for _, tg in g.groupby("trial"):
            s_fix, s_per = line(list(zip(tg["rrsigs"].astype(float), tg["sign_s"].astype(float))))
            v_fix, v_per = line(list(zip(tg["rrsigs"].astype(float), tg["verify_s"].astype(float))))
            est_sign.append(sum(s_fix + s_per * r for r in zone_rr))
            est_ver.append(sum(v_fix + v_per * r for r in zone_rr))
            per_sign.append(s_per * 1000)
            fixed_sign.append(s_fix)
        s_lo, s_hi = median_ci(est_sign)
        v_lo, v_hi = median_ci(est_ver)
        big = g[g["names"] == g["names"].max()]
        rows.append({
            "dataset": int(ds), "scenario": sc, "trials": int(g["trial"].nunique()),
            "sample_names": " and ".join(str(int(x)) for x in sorted(g["names"].unique(), reverse=True)),
            "sample_rrsigs": int(big["rrsigs"].iloc[0]),
            "sign_ms_per_rrsig": float(pd.Series(per_sign).median()),
            "sign_fixed_s": float(pd.Series(fixed_sign).median()),
            "dataset_rrsigs": float(sum(zone_rr)), "est_sign_s": float(pd.Series(est_sign).median()),
            "est_sign_lo": s_lo, "est_sign_hi": s_hi, "est_verify_s": float(pd.Series(est_ver).median()),
            "est_verify_lo": v_lo, "est_verify_hi": v_hi,
            "full_sign_s": float(f["sign_seconds"].sum()) if len(f) else None,
            "full_verify_s": float(f["verify_seconds"].sum()) if len(f) else None,
            "signed_bytes": float(f["signed_bytes"].sum()) if len(f) else None, "zones": len(f),
        })
    return pd.DataFrame(rows, columns=cols)


def suite_frame(sd: dict, dataset: int, profile: str | None = None, udp_limit: int | None = None) -> pd.DataFrame:
    """One dataset of a suite shaped like the single-lab frame, so cards, charts and tables are shared."""
    st = signing_trial_stats(sd["trials"], sd["full"])
    st = st[st["dataset"] == dataset]
    sign = pd.DataFrame({
        "scenario": st["scenario"], "zones": st["zones"], "sign_s": st["est_sign_s"], "verify_s": st["est_verify_s"],
        "signed_bytes": st["signed_bytes"], "rrsigs": st["dataset_rrsigs"], "sign_ms_per_rrsig": st["sign_ms_per_rrsig"],
        "sign_lo_s": st["est_sign_lo"], "sign_hi_s": st["est_sign_hi"], "sign_trials": st["trials"],
        "full_sign_s": st["full_sign_s"], "full_verify_s": st["full_verify_s"],
    })
    bench = bench_by_scenario(sd["bench"].get(dataset), profile, udp_limit)
    full = sd["full"][sd["full"]["dataset"] == dataset] if not sd["full"].empty else sd["full"]
    return merge(sign.reset_index(drop=True), bench, analytical_by_scenario(full.to_dict("records")))


def scaling_frame(sd: dict, profile: str | None = None, udp_limit: int | None = None) -> pd.DataFrame:
    """All datasets of a suite stacked, with a ``dataset`` column (data names)."""
    parts = [suite_frame(sd, d, profile, udp_limit).assign(dataset=d) for d in sd["datasets"]]
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def merge(signing: pd.DataFrame, bench: pd.DataFrame, analytic: pd.DataFrame | None = None) -> pd.DataFrame:
    df = signing.merge(bench, on="scenario", how="outer")
    if analytic is not None and not analytic.empty:
        df = df.merge(analytic, on="scenario", how="left")
    if "analytic_sig_bytes" not in df:
        df["analytic_sig_bytes"] = float("nan")
    if df.empty:
        return df
    df["_o"] = df.scenario.map({s: i for i, s in enumerate(order_scenarios(df.scenario))})
    return df.sort_values("_o").drop(columns="_o").reset_index(drop=True)


def _num(df: pd.DataFrame, scenario: str, col: str) -> float | None:
    if df.empty or col not in df:
        return None
    r = df[df.scenario == scenario]
    if r.empty or pd.isna(r.iloc[0][col]):
        return None
    return float(r.iloc[0][col])


def ratio_text(base: float | None, cand: float | None, better: str, worse: str) -> str:
    """'39× faster' when the candidate is lower than the baseline, '2.1× slower' when higher."""
    if not base or not cand or base <= 0 or cand <= 0:
        return "—"
    r = base / cand
    if abs(r - 1) < 0.05:
        return "about the same"
    n = r if r >= 1 else 1 / r
    word = better if r >= 1 else worse
    return f"{n:,.1f}× {word}" if n < 10 else f"{n:,.0f}× {word}"


def fmt_seconds(s: float | None) -> str:
    if s is None or pd.isna(s):
        return "—"
    if s < 1:
        return f"{s * 1000:.0f} ms"
    if s < 90:
        return f"{s:.1f} s"
    return f"{s / 60:.1f} min"


def fmt_bytes(n: float | None) -> str:
    if n is None or pd.isna(n):
        return "—"
    n = float(n)
    if n < 1024:
        return f"{n:.0f} B"
    if n < 1024 ** 2:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 ** 2:.2f} MB"


def headline(df: pd.DataFrame, base: str, cand: str) -> list[dict]:
    """The five 'candidate vs baseline' cards."""
    spec = [
        ("Signing time", "sign_s", "faster", "slower", fmt_seconds, "Whole-zone signing during Prepare"),
        ("Verification time", "verify_s", "faster", "slower", fmt_seconds,
         "ldns-verify-zone over every signed zone (offline check, not the resolver)"),
        ("Signed zone size", "signed_bytes", "smaller", "larger", fmt_bytes, "Total size of the signed zone files"),
        ("Response size", "upstream_bytes", "less data", "more data", fmt_bytes,
         "Resolver ↔ authoritative traffic, cold pass"),
        ("Cache size", "cache_rrset", "less memory", "more memory", fmt_bytes,
         "Measured: RRset cache memory in Unbound after the cold pass"),
    ]
    out = []
    for label, col, better, worse, fmt, help_ in spec:
        b, c = _num(df, base, col), _num(df, cand, col)
        out.append({
            "label": label,
            "value": ratio_text(b, c, better, worse),
            "delta": f"{fmt(c)} vs {fmt(b)}" if b is not None and c is not None else "no data",
            "help": help_,
        })
    return out
