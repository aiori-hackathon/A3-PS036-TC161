"""Compare tile: algorithms side by side, run against run, and the cost of zone updates."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from cipherops import evolution
from cipherops.codepoints import SLH_DSA_SHA2_128S_SIG_BYTES
from live_lab import compare, compare_hub, driver
from live_lab import glossary as gl
from live_lab import suite as suite_mod
from live_lab.ui.common import ROOT, _go, _page_header, _sidebar_brand, box, sb

CMP_VIEWS = {"algorithms": "Algorithms side by side", "runs": "Run against run", "evolution": "Zone updates"}
CMP_SOURCES = {"offline": "Offline (harness)", "live": "DNS testbed (Verisign stack)"}
CMP_SOURCE_NOTE = {
    "offline": "Reference timings: one dedicated core, repeated trials.",
    "live": "Real Unbound and NSD in containers: real packets and cache, indicative timings.",
}
MUTED = "#5d6a80"                    # algorithms outside the focus pair
RUN_COLORS = ("#3987e5", "#c98500")  # Run A, Run B: not used for any algorithm


def _cmp_catalogue(source: str) -> list[dict]:
    """The runs one source can offer, newest first, each with the facts used to judge comparability."""
    if source == "offline":
        return compare_hub.offline_catalogue(ROOT / "results")
    return [compare_hub.live_suite_entry(s) for s in suite_mod.list_suites() if s["complete"]]


@st.cache_resource(show_spinner=False)
def _cmp_offline_run(path: str, mtime: float):
    return compare_hub.load_offline(Path(path))


@st.cache_resource(show_spinner=False)
def _cmp_suite(path: str, mtime: float):
    return compare.load_suite(Path(path))


def _cmp_ds_label(source: str):
    return (lambda d: f"{d:,} names") if source == "live" else (lambda d: str(d))


def _cmp_data(entry: dict, ds, prof, udp) -> dict:
    """One run reduced to the shared frame, with the offline run or the simulated lookup summary behind it."""
    if entry["source"] == "offline":
        run = _cmp_offline_run(str(entry["path"]), (entry["path"] / "summary.json").stat().st_mtime)
        return {"frame": compare_hub.offline_frame(run, ds), "run": run, "summary": None}
    sd = _cmp_suite(str(entry["path"]), (entry["path"] / "suite.json").stat().st_mtime)
    s = sd["bench"].get(int(ds))
    if s is not None and "profile" in s:
        s = s[s["profile"] == prof]
    return {"frame": compare_hub.live_frame(compare.suite_frame(sd, int(ds), prof, udp)), "run": None, "summary": s}


def _cmp_net_choices(entry: dict, ds) -> tuple[list, list]:
    """Network profiles and UDP limits a simulated run has numbers for."""
    sd = _cmp_suite(str(entry["path"]), (entry["path"] / "suite.json").stat().st_mtime)
    summary = sd["bench"].get(int(ds)) if sd else None
    if summary is None or summary.empty:
        return [], []
    profiles = [str(p) for p in summary["profile"].dropna().unique()] if "profile" in summary else []
    udps = [int(u) for u in summary["udp_limit"].dropna().unique()] if "udp_limit" in summary else []
    return profiles, udps


def sidebar_compare(h: driver.LabHandle, stt: dict) -> None:
    _sidebar_brand("compare")  # the pickers are drawn by compare_page once it knows the view and the source


def _cmp_pickers(view: str, source: str, cat: list[dict]) -> dict:
    """Sidebar: which run(s), which dataset, which pair. Returns the choices with the data loaded."""
    by = {e["id"]: e for e in cat}
    ids = list(by)
    st.sidebar.markdown("### Compare")
    if view == "runs":
        ids = [i for i in ids if compare_hub.partners(cat, by[i])]  # only runs that have something to compare with
    a_id = sb(st.sidebar.selectbox, f"cmp_a_{source}", ids[0], "Run A" if view == "runs" else "Run",
              options=ids, format_func=lambda i: by[i]["title"])
    ea, eb = by[a_id], None
    if view == "runs":
        others = [e["id"] for e in compare_hub.partners(cat, ea)]
        b_id = sb(st.sidebar.selectbox, f"cmp_b_{source}", next((i for i in others if i != a_id), others[0]), "Run B",
                  options=others, format_func=lambda i: by[i]["title"],
                  help="Runs that share a zone size with Run A. A run that recorded several networks can be compared "
                       "with itself.")
        eb = by[b_id]
    datasets = [d for d in ea["datasets"] if eb is None or d in eb["datasets"]]
    ds = sb(st.sidebar.selectbox, f"cmp_ds_{source}", datasets[len(datasets) // 2], gl.label("zone_size"),
            options=datasets, format_func=_cmp_ds_label(source), help=gl.tip("zone_size"))
    prof = udp = prof_b = udp_b = None
    if source != "offline":
        profiles, udps = _cmp_net_choices(ea, ds)
        name = gl.label("network_profile")
        if profiles:
            prof = sb(st.sidebar.selectbox, f"cmp_profile_{source}", profiles[0], f"{name} · Run A" if eb else name,
                      options=profiles, help=gl.tip("network_profile"))
        if eb:
            profiles_b, udps_b = _cmp_net_choices(eb, ds)
            if profiles_b:
                # Same network when Run B has it, except for a run against itself, where that would compare nothing.
                same = prof in profiles_b and eb["id"] != ea["id"]
                prof_b = sb(st.sidebar.selectbox, f"cmp_profile_b_{source}",
                            prof if same else next((p for p in profiles_b if p != prof), profiles_b[0]),
                            f"{name} · Run B", options=profiles_b, help=gl.tip("network_profile"))
            udp_b = udps_b[0] if udps_b else None
            udps = [u for u in udps if u in udps_b] or udps
        if udps:
            udp = sb(st.sidebar.selectbox, f"cmp_udp_{source}", udps[0], gl.label("edns_buffer"), options=udps,
                      help=gl.tip("edns_buffer"))
            if eb and udp in udps_b:
                udp_b = udp
    a = _cmp_data(ea, ds, prof, udp)
    b = _cmp_data(eb, ds, prof_b, udp_b) if eb else None
    out = {"ea": ea, "eb": eb, "ds": ds, "prof": prof, "udp": udp, "prof_b": prof_b, "udp_b": udp_b, "a": a, "b": b}
    if view == "algorithms":
        keys = list(a["frame"].key)
        if len(keys) >= 2:
            st.sidebar.markdown("---")
            st.sidebar.markdown("**Focus pair**", help="Pick the algorithm to evaluate and what to compare it with.")
            cand = sb(st.sidebar.selectbox, f"cmp_cand_{source}", next((k for k in ("slh-dsa-mtl", "mtl") if k in keys), keys[-1]),
                      "Candidate", options=keys, format_func=compare_hub.short,
                      help="The algorithm being evaluated.")
            others = [k for k in keys if k != cand]
            base = sb(st.sidebar.selectbox, f"cmp_base_{source}", "slh-dsa" if "slh-dsa" in others else others[0],
                      "against baseline", options=others, format_func=compare_hub.short,
                      help="The algorithm the candidate is compared with. Every ratio is relative to it; lower is better.")
            out.update(cand=cand, base=base)
    st.sidebar.markdown("---")
    if st.sidebar.button("Refresh", width="stretch", key="sb_refresh_cmp"):
        _cmp_offline_run.clear()
        _cmp_suite.clear()
        st.rerun()
    return out


def _metric_picker(name: str, cols: list[str], default: str) -> str:
    return sb(st.segmented_control, name, default, "Metric", options=cols,
              format_func=lambda c: compare_hub.ALL_METRICS[c][0]) or default


def _bars(title: str, labels: list[str], series: list[tuple[str, list, list[str], str | list[str]]]) -> None:
    """Horizontal bars in real units on a linear axis, each with its value written at the end.
    ``series`` holds (name, values, value texts, colour); one series needs no legend."""
    fig = go.Figure()
    for name, values, texts, color in series:
        fig.add_bar(y=labels, x=values, text=texts, name=name, orientation="h", textposition="outside",
                    cliponaxis=False, marker=dict(color=color, cornerradius=4),
                    hovertemplate=f"%{{y}} · {name}: %{{text}}<extra></extra>")
    top = max((v for _n, vs, _t, _c in series for v in vs if pd.notna(v)), default=1) or 1
    many = len(series) > 1
    fig.update_layout(title=title, height=110 + len(labels) * (54 if many else 42), barmode="group", bargap=0.35,
                      bargroupgap=0.08, showlegend=many,
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", margin=dict(l=10, r=10, t=60, b=10),
                      legend=dict(orientation="h", y=1.02, yanchor="bottom", x=1, xanchor="right",
                                  traceorder="normal"))
    fig.update_xaxes(range=[0, top * 1.18], showticklabels=False, showgrid=False, zeroline=False)
    fig.update_yaxes(autorange="reversed", ticksuffix="  ")
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})


def _gain_card(slot, name: str, title: str, ratio: float | None, unit: str, detail: str, help_: str) -> None:
    """One result as a card: the gain in large type, green when the candidate is better and amber when it is worse."""
    gain = compare_hub.fmt_gain(ratio, unit)
    kind = "even" if gain in ("same", "—") else "better" if ratio > 1 else "worse"
    with slot, box(f"gain_{kind}_{name}"):
        st.metric(title, gain, detail, delta_color="off", delta_arrow="off", help=help_)


def _cmp_cards(source: str, frame: pd.DataFrame, base: str, cand: str, ratios: dict, paired: pd.DataFrame | None,
               band: float | None) -> None:
    fr = frame.set_index("key")
    cols = compare_hub.CARDS[source]
    for c, col in zip(st.columns(len(cols)), cols):
        title, unit = compare_hub.ALL_METRICS[col]
        help_ = gl.tip(compare_hub.TERMS[col])
        p = paired[(paired.key == cand) & (paired.col == col)] if paired is not None else pd.DataFrame()
        if len(p):
            p = p.iloc[0]
            help_ += (f"\n\nMedian of the per-trial ratios over {int(p.trials)} trials; interval {p.lo:.3g} to "
                      f"{p.hi:.3g}.")
            if band and col == "sign_s":
                help_ += f" A difference below ±{band * 100:.1f}% is noise on this run."
        v, b = fr.loc[cand, col], fr.loc[base, col]
        _gain_card(c, col, title, ratios.get(col), unit,
                   f"{compare_hub.fmt_value(v, unit)} vs {compare_hub.fmt_value(b, unit)}", help_)


def _cmp_algorithms(source: str, pick: dict) -> None:
    a, ea, ds = pick["a"], pick["ea"], pick["ds"]
    frame = a["frame"]
    if len(frame) < 2:
        st.info("This run has fewer than two algorithms with data for the chosen zone size.")
        return
    base, cand = pick["base"], pick["cand"]
    paired = compare_hub.offline_paired(a["run"], ds, base) if a["run"] is not None else None
    band = compare_hub.noise_band(a["run"], ds, "signing") if a["run"] is not None else None
    ratios = compare_hub.focus_ratios(frame, base, cand, paired)
    for note in compare.lookup_problems(a["summary"]):
        st.warning(note + ". Do not compare this algorithm until the failures are explained.")
    if sentence := compare_hub.summary_sentence(base, cand, ratios):
        st.markdown(f"#### {sentence}")
    _cmp_cards(source, frame, base, cand, ratios, paired, band)

    cols = [c for c in compare_hub.PICKS[source] if frame[c].notna().any()]
    if not cols:
        st.info("This run has no figures for the chosen zone size.")
        return
    with box("chart"):
        col = _metric_picker(f"cmp_metric_{source}", cols, cols[0])
        title, unit = compare_hub.ALL_METRICS[col]
        d = frame.dropna(subset=[col])
        texts = [compare_hub.fmt_value(v, unit)
                 + (" (extrapolated)" if col == "sign_s" and s == "extrapolated" else "")
                 for v, s in zip(d[col], d["sign_basis"])]
        _bars(f"{title} (lower is better)", list(d["label"]),
              [(title, list(d[col]), texts, [compare_hub.COLORS.get(k, MUTED) if k in (base, cand) else MUTED
                                             for k in d["key"]])])
        st.caption(compare_hub.METRIC_NOTES[source][col])
    table = compare_hub.value_table(frame, source)
    st.dataframe(table, width="stretch", hide_index=True, column_config=gl.column_config(table.columns))
    st.download_button("Download all figures (CSV)", data=frame.to_csv(index=False), key="cmp_alg_dl",
                       file_name=f"algorithms-{ea['id']}-{ds}.csv", mime="text/csv")


def _cmp_runs(source: str, pick: dict) -> None:
    ea, eb, ds, a, b = pick["ea"], pick["eb"], pick["ds"], pick["a"], pick["b"]
    other_net = pick["prof"] != pick["prof_b"]
    if ea["id"] == eb["id"] and not other_net:
        st.info("Run A and Run B are the same run on the same network. Pick another run or another network in the "
                "sidebar.")
        return
    facts_a, facts_b = ea["facts"], eb["facts"]
    if source == "live":
        facts_a = {"Network": pick["prof"] or "—", "EDNS buffer": f"{pick['udp'] or '—'}", **facts_a}
        facts_b = {"Network": pick["prof_b"] or "—", "EDNS buffer": f"{pick['udp_b'] or '—'}", **facts_b}
    name_a, name_b = (f"Run {x}" + (f" · {p}" if p else "") for x, p in (("A", pick["prof"]), ("B", pick["prof_b"])))
    st.markdown(compare_hub.difference_line(facts_a, facts_b))
    for note in compare_hub.comparability_notes(facts_a, facts_b):
        st.warning(note)
    for side, data in (("Run A", a), ("Run B", b)):
        for note in compare.lookup_problems(data["summary"]):
            st.warning(f"{side}: {note}")

    bands = {}
    if source == "offline":
        for c, name in (("sign_s", "signing"), ("verify_s", "verification (warm)")):
            vals = [x for x in (compare_hub.noise_band(r["run"], ds, name) for r in (a, b)) if x is not None]
            if vals:
                bands[c] = max(vals)
    ratios = compare_hub.run_ratios(a["frame"], b["frame"], bands, compare_hub.NETWORK_COLS if other_net else None)
    cols = [c for c in compare_hub.PICKS[source] if c in set(ratios["col"])]
    if not cols:
        st.info("The two runs have no algorithm and metric in common for this zone size.")
        return
    # Remembered separately per situation: signing is the question on one network, latency across two.
    with box("chart"):
        col = _metric_picker(f"cmp_run_metric_{source}" + ("_net" if other_net else ""), cols,
                             "cold_p95_ms" if other_net and "cold_p95_ms" in cols else cols[0])
        r = ratios[ratios["col"] == col]
        title, unit = compare_hub.ALL_METRICS[col]
        val_a, val_b = ([compare_hub.fmt_value(v, unit) for v in r[x]] for x in ("a", "b"))
        _bars(f"{title} (lower is better)", list(r["label"]),
              [(name_a, list(r["a"]), val_a, RUN_COLORS[0]), (name_b, list(r["b"]), val_b, RUN_COLORS[1])])
        st.caption(compare_hub.METRIC_NOTES[source][col] + (
            " Signing and verification do not use the network, so they are not compared here." if other_net else ""))
    st.dataframe(pd.DataFrame({
        "Algorithm": r["label"], name_a: val_a, name_b: val_b,
        "Run B vs Run A": ["within noise" if w else compare_hub.fmt_x(1 / x)
                           for x, w in zip(r["ratio"], r["within_noise"])],
    }), width="stretch", hide_index=True)
    st.download_button("Download all metrics (CSV)", data=ratios.to_csv(index=False), key="cmp_runs_dl",
                       file_name=f"runs-{ea['id']}-vs-{eb['id']}-{ds}.csv", mime="text/csv")


def _cmp_evolution() -> None:
    cat = compare_hub.evolution_catalogue(ROOT / "results")
    if not cat:
        st.info("No offline run includes the zone-updates experiment yet. Every offline run whose config has an "
                "`evolution:` block includes it (the default configs do). Start one from the Offline benchmark.")
        st.button("Go to the Offline benchmark", on_click=_go, args=("offline", "run"), key="cmp_ev_to_bench")
        return
    by = {e["id"]: e for e in cat}
    st.sidebar.markdown("### Zone updates")
    rid = sb(st.sidebar.selectbox, "cmp_ev_run", next(iter(by)), "Run", options=list(by),
             format_func=lambda i: by[i]["title"])
    path = by[rid]["path"]
    run = _cmp_offline_run(str(path), (path / "summary.json").stat().st_mtime)
    mtl, direct = run.frames["evolution"], run.frames["evolution_direct"]
    datasets = [d for d in run.dataset_order if d in set(mtl.dataset)]
    ds = sb(st.sidebar.selectbox, "cmp_ev_ds", datasets[-1], gl.label("zone_size"), options=datasets,
            help=gl.tip("zone_size"))
    ks = sorted(int(k) for k in mtl.k.unique())
    k = sb(st.sidebar.selectbox, "cmp_ev_k", ks[len(ks) // 2], gl.label("records_changed"), options=ks,
           help=gl.tip("records_changed"))
    if st.sidebar.button("Refresh", width="stretch", key="sb_refresh_ev"):
        _cmp_offline_run.clear()
        st.rerun()

    cost = evolution.update_cost(mtl, direct)
    cost = cost[cost["dataset"] == ds].sort_values("k")
    c = cost.set_index("k").loc[k]

    def secs(ns: float) -> str:
        return compare_hub.fmt_value(ns / 1e9, "s")

    if compare_hub.fmt_x(c.ratio) == "same":
        st.markdown(f"#### With {k} record{'s' if k > 1 else ''} changed, MTL takes as long to re-sign as SLH-DSA.")
        st.caption("Both make the same number of signatures. MTL's gain here is the smaller answers.")
    else:
        st.markdown(f"#### When {k} records change, **SLH-DSA + MTL** re-signs the zone "
                    f"{compare_hub.fmt_gain(c.ratio, 's')} than SLH-DSA.")
    m = st.columns(3)
    with m[0], box("gain_even_signatures"):
        st.metric("Signatures to make", f"{int(c.signatures_mtl)} vs {int(c.signatures_direct)}", "MTL vs SLH-DSA",
                  delta_color="off", delta_arrow="off", help=gl.tip("records_changed"))
    _gain_card(m[1], "resign", gl.label("resign_time"), c.ratio, "s",
               f"{secs(c.mtl_round_ns)} vs {secs(c.direct_round_ns)}",
               f"{gl.tip('resign_time')}\n\nMedian of the per-trial ratios over {int(c.trials)} trials; interval "
               f"{c.ratio_lo:.3g} to {c.ratio_hi:.3g}.")
    _gain_card(m[2], "validate", "Resolver validation", c.direct_resolver_ns / c.mtl_resolver_ns, "s",
               f"{secs(c.mtl_resolver_ns)} vs {secs(c.direct_resolver_ns)}",
               "Time the resolver needs to validate the new signatures after the update.")

    colors = compare_hub.COLORS
    left, right = st.columns(2)
    with left, box("chart_resign"):
        _bars("Time to re-sign after one update", [f"{int(v)} changed" for v in cost["k"]],
              [(compare_hub.short(key), list(cost[col] / 1e9), [secs(v) for v in cost[col]], colors[key])
               for key, col in (("slh-dsa", "direct_round_ns"), ("slh-dsa-mtl", "mtl_round_ns"))])
        st.caption("Measured. MTL makes one signature per update; SLH-DSA makes one per changed record.")
    eb = evolution.effective_bytes(mtl)
    eb = eb[(eb["dataset"] == ds) & (eb["k"] == k)].sort_values("age") if len(eb) else eb
    with right, box("chart_bytes"):
        if eb.empty:
            st.info("This run did not record answer sizes after an update.")
        else:
            ages = ["MTL, resolver up to date" if v == 0 else f"MTL, {int(v)} update{'s' if v > 1 else ''} behind"
                    for v in eb["age"]]
            values = [SLH_DSA_SHA2_128S_SIG_BYTES, *eb["effective_bytes"]]
            _bars("Signature bytes per answer", ["SLH-DSA", *ages],
                  [("Signature bytes", values, [f"{v:,.0f} B" for v in values],
                    [colors["slh-dsa"]] + [colors["slh-dsa-mtl"]] * len(ages))])
            st.caption("Derived from measured sizes, as an upper bound: every record the resolver's cached data does not "
                       "cover is counted with a full signature.")
    st.download_button("Download update costs (CSV)", data=cost.to_csv(index=False), key="cmp_ev_dl",
                       file_name=f"zone-updates-{rid}-{ds}.csv", mime="text/csv")


def compare_page(h: driver.LabHandle, stt: dict) -> None:
    _page_header("compare", h, stt)
    top = st.container(horizontal=True, gap="medium")  # both choices on one line, so the result starts higher
    view = sb(top.segmented_control, "cmp_view", "algorithms", "What to compare", options=list(CMP_VIEWS),
              format_func=CMP_VIEWS.get) or "algorithms"
    if view == "evolution":
        st.caption("What a zone change costs, MTL against signing every changed record. Offline data only.")
        _cmp_evolution()
        return
    cats = {s: _cmp_catalogue(s) for s in CMP_SOURCES}
    default_src = "offline" if cats["offline"] or not cats["live"] else "live"
    source = sb(top.segmented_control, "cmp_src", default_src, "Data from", options=list(CMP_SOURCES),
                format_func=lambda s: f"{CMP_SOURCES[s]} ({len(cats[s])})") or default_src
    st.caption(CMP_SOURCE_NOTE[source])
    cat = cats[source]
    if not cat:
        if source == "offline":
            st.info("No offline run yet. Start one in the Offline benchmark.")
            st.button("Go to the Offline benchmark", on_click=_go, args=("offline", "run"), key="cmp_to_bench_off")
        else:
            st.info("No finished DNS testbed benchmark yet. Run one in the DNS testbed.")
            st.button("Go to the DNS testbed benchmark", on_click=_go, args=("simulated", "benchmark"),
                      key="cmp_to_bench")
        return
    if view == "runs" and not any(compare_hub.partners(cat, e) for e in cat):
        st.info("Comparing runs needs two runs from this source with a zone size in common, or one run that recorded "
                "two networks. Repeat the benchmark, or run it on another network, stack profile or machine.")
        return
    pick = _cmp_pickers(view, source, cat)
    if view == "runs":
        _cmp_runs(source, pick)
    else:
        _cmp_algorithms(source, pick)
