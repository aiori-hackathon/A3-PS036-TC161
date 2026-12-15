"""Offline benchmark track: the harness run (sidebar, plan, progress, results and downloads)."""

from __future__ import annotations

import time
from pathlib import Path

import pandas as pd
import streamlit as st

from live_lab import compare_hub, driver, image_job, images, live_map, offline_job, minimal
from live_lab import glossary as gl
from live_lab import suite as suite_mod
from live_lab.ui.common import ROOT, _embed_html, _go, _store, activity, box, cfg, load_strip, sb
from live_lab.ui.compare_page import _cmp_offline_run
from live_lab.ui.setup import _image_rows


def offline_image_problem(stt: dict) -> str:
    """Why the harness image cannot be used, or '' when it is on this node and matches the stack profile."""
    return images.explain(_image_rows(stt, offline_job.OFFLINE_STACK, "offline"), "offline")


def _sidebar_bench_offline(h: driver.LabHandle, stt: dict) -> None:
    runs = compare_hub.offline_catalogue(ROOT / "results")
    if offline_job.is_running():
        st.sidebar.markdown("🔵  An offline benchmark is running")
    else:
        st.sidebar.markdown(f"🟢  {len(runs)} saved run(s)" if runs else "⚪  No offline run yet")
    preset = sb(st.sidebar.radio, "offline_preset", "quick", "Run size", options=list(offline_job.PRESETS),
                format_func=lambda k: f"{offline_job.PRESETS[k]['title']} · {offline_job.PRESETS[k]['note']}",
                help="Quick check: small zones and few runs, to see the pipeline work. Full run: the three zone "
                     "sizes with enough runs for tight confidence intervals; it takes much longer. Custom: you "
                     "choose the zone sizes, trials, algorithms and queries.")
    custom, size_error = None, ""
    if preset == "custom":
        custom = _custom_settings()
        try:
            offline_job.custom_config(custom)
        except ValueError as e:
            size_error = str(e)
            st.sidebar.error(size_error)
    problem = offline_image_problem(stt)
    busy = bool(suite_mod.running_suite() or image_job.is_running() or driver.active_prepare_tags())
    if busy:
        st.sidebar.warning("A DNS testbed benchmark, image build or pull, or signing job is running. Wait for it to finish.")
    if st.sidebar.button("Run offline benchmark", key="btn_offline", type="primary", width="stretch",
                         disabled=offline_job.is_running() or busy or bool(problem) or bool(size_error)):
        try:
            offline_job.start(preset, custom=custom)
            activity("step", f"Offline benchmark started · {offline_job.PRESETS[preset]['title']}", phase="run",
                     source="offline", h=h)
        except Exception as e:  # noqa: BLE001
            st.sidebar.error(str(e)[:600])
        st.rerun()
    st.sidebar.markdown("---")
    if st.sidebar.button("Refresh", width="stretch", key="sb_refresh_offline"):
        st.rerun()


def _custom_settings() -> dict:
    """The Custom run's settings, as boxes in the sidebar. Each value is kept across pages like the other choices."""
    d = offline_job.CUSTOM_DEFAULTS
    st.sidebar.markdown("**Zone sizes** (number of names)")
    cols = st.sidebar.columns(offline_job.MAX_SIZES)
    sizes = [sb(c.number_input, f"offline_size_{i + 1}", d["sizes"][i], f"Zone {i + 1}", min_value=0,
                max_value=offline_job.MAX_NAMES, step=10,
                help=f"{offline_job.MIN_NAMES} to {offline_job.MAX_NAMES:,} names, or 0 to leave this zone out. "
                     "A zone of n names has 2n + 5 record sets.")
             for i, c in enumerate(cols)]
    trials = sb(st.sidebar.number_input, "offline_trials", d["trials"], "Trials", min_value=1,
                max_value=offline_job.MAX_TRIALS, step=1,
                help="How often every measurement is repeated. More trials give tighter confidence intervals and "
                     "take longer. One extra warm-up trial runs first and is not counted.")
    modes = sb(st.sidebar.multiselect, "offline_modes", d["modes"], "Algorithms", options=list(offline_job.MODES),
               format_func=compare_hub.short,
               help="Direct SLH-DSA is by far the slowest. The noise check needs Ed25519, and the changing-zone "
                    "test needs both SLH-DSA and SLH-DSA in MTL mode.")
    queries = sb(st.sidebar.number_input, "offline_queries", d["queries"], "Queries per run",
                 min_value=offline_job.MIN_QUERIES, max_value=offline_job.MAX_QUERIES, step=100,
                 help="Lookups in the model of a resolver that turns the signatures into traffic and cache sizes.")
    update = sb(st.sidebar.toggle, "offline_update_test", d["update_test"], "Changing-zone test",
                help="Also measure a zone that changes: 1 and 10 record sets per round, 4 rounds each.")
    return {"sizes": sizes, "trials": trials, "modes": modes, "queries": queries, "update_test": update}


def _offline_plan(preset: str) -> None:
    path = ROOT / offline_job.PRESETS[preset]["config"]
    try:
        conf = offline_job.preset_config(preset)
    except (OSError, ValueError):
        st.warning(f"Cannot read {path.name}.")
        return
    if preset == "custom":
        d = offline_job.CUSTOM_DEFAULTS
        try:
            conf = offline_job.custom_config({
                "sizes": [cfg(f"offline_size_{i + 1}", d["sizes"][i]) for i in range(offline_job.MAX_SIZES)],
                "trials": cfg("offline_trials", d["trials"]), "modes": cfg("offline_modes", d["modes"]),
                "queries": cfg("offline_queries", d["queries"]), "update_test": cfg("offline_update_test", d["update_test"])})
        except ValueError as e:
            st.warning(f"The Custom settings in the sidebar are not complete: {e}")
            return
    with box("offline_plan"):
        st.markdown(f"**Planned run · {offline_job.PRESETS[preset]['title']}**")
        a = st.columns(4)
        a[0].metric(gl.label("zone_size") + "s", len(conf.get("datasets", [])), help=gl.tip("zone_size"))
        a[1].metric(gl.label("algorithm") + "s", len(conf.get("modes", [])), help=gl.tip("algorithm"))
        a[2].metric(gl.label("runs"), conf.get("trials", "—"), help=gl.tip("runs"))
        a[3].metric(gl.label("queries_per_run"), (conf.get("wire", {}).get("workload", {}) or {}).get("n_queries", "—"),
                    help=gl.tip("queries_per_run"))
        st.caption("Zone sizes (names): " + ", ".join(f"{d['n_names']:,}" for d in conf.get("datasets", [])) +
                   " · Algorithms: " + ", ".join(compare_hub.short(m) for m in conf.get("modes", [])) +
                   f" · Noise-check control: {compare_hub.short(conf.get('control') or '—')} · "
                   + ("Your settings, the rest as in the Full run" if preset == "custom" else f"Config `{path.name}`"))
        if preset == "custom" and (minutes := offline_job.direct_minutes(conf)) >= 1:
            st.caption(f"Direct SLH-DSA alone takes about {minutes:.0f} minutes (about 0.6 seconds per signature, the rest of the run is much faster).")


@st.fragment(run_every=3)
def _offline_progress() -> None:
    """Bar, clock, and the log. The log body is built only while it is open, so a closed log is not redrawn."""
    s = offline_job.status()
    if s.get("state") not in offline_job.ACTIVE_STATES:
        st.rerun()  # whole page: the sidebar and Results pick up the finished run
        return
    elapsed = time.time() - float(s.get("started") or time.time())
    fraction, text = offline_job.display_progress(s)
    st.progress(fraction, text=text)
    live_map.beacon(live_map.OFFLINE, _operations_state(True))  # the code path above lights up the current step
    st.caption(f"Elapsed {driver.format_duration(elapsed).lstrip('~')}. You can leave this page; the benchmark "
               "keeps running and Results fills in when it finishes.")
    log = st.expander("Progress log", expanded=False, key="offline_progress_log", on_change="rerun")
    if log.open:
        log.code(offline_job.log_text(4000) or "(starting…)", language="text")


def _offline_running(s: dict) -> None:
    with box("offline_running"):
        st.markdown(f"**Offline benchmark running** · {offline_job.PRESETS[s.get('preset', 'quick')]['title']}")
        _offline_progress()
        if st.button("Cancel benchmark", key="btn_cancel_offline"):
            offline_job.cancel()
            activity("warn", "Offline benchmark cancelled", phase="run", source="offline")
            st.rerun()


def _finish_offline_job() -> None:
    s = offline_job.status()
    if s.get("state") in offline_job.ACTIVE_STATES or s.get("handled"):
        return
    if s.get("state") == "done":
        activity("ok", "Offline benchmark finished", s.get("run_id") or "", phase="run", source="offline")
    elif s.get("state") in ("failed", "stopped"):
        activity("err", "Offline benchmark failed", (s.get("error") or "")[-2000:], phase="run", source="offline")
    if s:
        offline_job.mark_handled()


def _operations_state(running: bool) -> dict:
    s = offline_job.status()
    snap = offline_job.read_harness_progress(float(s.get("started") or 0)) if s else None
    return live_map.offline(s, snap, running=running)


def _operations_html(running: bool) -> str:
    """The offline code path, drawn once with the run's state; a running job updates it through its beacon."""
    page = (ROOT / "dashboard" / "live_lab" / "assets" / "offline_operations.html").read_text(encoding="utf-8")
    data = {**_operations_state(running), "beacon": f"co-live-{live_map.OFFLINE}"}
    return page.replace('<script id="op-state" type="application/json">{}</script>',
                        f'<script id="op-state" type="application/json">{live_map.to_json(data)}</script>')


def benchmark_offline_run() -> None:
    _finish_offline_job()
    running = offline_job.is_running()
    # Open while a run is under way, so its steps can be watched lighting up.
    with st.expander("How offline code maps to DNS operations", expanded=running):
        _embed_html(_operations_html(running), height="content")
    if running:
        _offline_running(offline_job.status())
        return
    s = offline_job.status()
    if s.get("state") in ("failed", "stopped", "cancelled"):
        st.warning(f"The last offline benchmark {s['state']}: {s.get('error') or s.get('step', '')}")
        if offline_job.log_text():
            with st.expander("Progress log"):
                st.code(offline_job.log_text(4000), language="text")
    st.caption("Pick a run size in the sidebar, then **Run offline benchmark**.")
    _offline_plan(cfg("offline_preset", "quick"))


def _open_offline_in_compare(run_id: str) -> None:
    _store().update(cmp_src="offline", cmp_view="algorithms", cmp_a_offline=run_id)
    for k in ("w_cmp_src", "w_cmp_view", "w_cmp_a_offline"):
        st.session_state.pop(k, None)
    _go("compare")


@st.cache_data(show_spinner=False)
def _offline_file_bytes(path: str, mtime: float) -> bytes:
    return Path(path).read_bytes()


@st.cache_data(show_spinner=False)
def _offline_bundle_bytes(path: str, mtime: float) -> bytes:
    return compare_hub.offline_bundle(Path(path))


def _offline_downloads(path: Path, rid: str, ds: str, table: pd.DataFrame | None) -> None:
    """The same kind of downloads as a DNS testbed run: the report, the table on screen, and the trial file."""
    report_html = path / "report.html"
    report_md = path / "report.md"
    trials = path / "trials.csv"
    stamp = (path / "summary.json").stat().st_mtime if (path / "summary.json").is_file() else 0
    d0, d1, d2, d3 = st.columns(4)
    if report_html.is_file():
        d0.download_button("Download report (HTML)", data=_offline_file_bytes(str(report_html), report_html.stat().st_mtime),
                           file_name=f"{rid}-report.html", mime="text/html", key=f"bench_off_html_{rid}")
    elif report_md.is_file():
        d0.download_button("Download report (Markdown)", data=_offline_file_bytes(str(report_md), report_md.stat().st_mtime),
                           file_name=f"{rid}-report.md", mime="text/markdown", key=f"bench_off_md_{rid}")
    if table is not None and not table.empty:
        d1.download_button("Download this comparison (CSV)", data=table.to_csv(index=False),
                           file_name=f"{rid}-{ds}-comparison.csv", mime="text/csv", key=f"bench_off_cmp_{rid}_{ds}")
    if trials.is_file():
        d2.download_button("Download signing trials (CSV)", data=_offline_file_bytes(str(trials), trials.stat().st_mtime),
                           file_name=f"{rid}-trials.csv", mime="text/csv", key=f"bench_off_trials_{rid}")
    bundle = _offline_bundle_bytes(str(path), stamp)
    if bundle:
        d3.download_button("Download all results (ZIP)", data=bundle, file_name=f"{rid}-results.zip",
                           mime="application/zip", key=f"bench_off_zip_{rid}")
    if report_html.is_file():
        st.caption(f"Reproducible report on disk: `{report_html}` (also `report.md`, `figures/`, and the CSV tables). "
                   "The zip is that report plus the result tables. The per-operation log stays in the run folder.")


def benchmark_offline_results() -> None:
    cat = compare_hub.offline_catalogue(ROOT / "results")
    if not cat:
        st.info("No offline run on this node yet." if minimal.enabled() else
                "No offline run yet. Press **Run offline benchmark** in the sidebar.")
        return
    by = {e["id"]: e for e in cat}
    rid = st.selectbox("Run", list(by), key="bench_offline_pick", format_func=lambda i: by[i]["title"])
    entry = by[rid]
    path = entry["path"]
    run = _cmp_offline_run(str(path), (path / "summary.json").stat().st_mtime)
    facts = entry["facts"]
    m = st.columns(4)
    m[0].metric(gl.label("runs"), facts["Runs"], help=gl.tip("runs"))
    m[1].metric("Stack", facts["Stack profile"], help="The pinned software versions (OpenSSL, liboqs, MTL) the run used.")
    m[2].metric("CPU core(s) used", facts["Cores used"].strip("[]"),
                help="Every timing ran on this dedicated core, so results are repeatable.")
    m[3].metric(gl.label("zone_size") + "s", len(entry["datasets"]), help=gl.tip("zone_size"))
    datasets = [d for d in run.dataset_order if d in set(entry["datasets"])] or entry["datasets"]
    ds = st.segmented_control(gl.label("zone_size"), datasets, default=datasets[-1], key="bench_offline_ds",
                              help=gl.tip("zone_size")) or datasets[-1]
    frame = compare_hub.offline_frame(run, ds)
    table = None
    if frame.empty:
        st.info("This run has no data for that zone size.")
    else:
        keys = list(frame.key)
        base = "slh-dsa" if "slh-dsa" in keys else keys[0]
        paired = compare_hub.offline_paired(run, ds, base) if len(keys) > 1 else None
        table = compare_hub.algorithm_table(frame, base, paired)
        st.dataframe(table, width="stretch", hide_index=True, column_config=gl.column_config(table.columns))
        st.caption(f"Each ratio is against {compare_hub.short(base)}; lower is better. "
                   f"{compare_hub.stats_label(run)} Details: {facts['Zone sizes']}.")
        st.button("Open in Compare →", on_click=_open_offline_in_compare, args=(rid,), key="bench_offline_to_cmp")
    load_strip(compare_hub.offline_load(path), "bench", facts["CPU"])
    _offline_downloads(path, rid, ds, table)
