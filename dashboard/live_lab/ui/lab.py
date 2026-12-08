"""Prepare step of the DNS testbed: sign the zones and start or stop the lab, to query it in the next step.

The lab images are the track's prerequisite (shown above the steps). The simulated *benchmark* needs none of
this: it signs, starts and stops its own lab for every dataset size."""

from __future__ import annotations

import time
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st
import yaml

from live_lab import compare, driver, image_job, lab_guide, live_map, prepare_job, prepare_story, topology_view
from live_lab import glossary as gl
from live_lab import suite as suite_mod
from live_lab.ui.common import (
    ECO_DIR, _apply_ui_config, _embed_html, _go, _hint, _log_chunks,
    _shape, _sidebar_brand, _step_label, _warn_unvalidated, activity, box, cfg, lab_state, prepare_metrics_visible,
    readiness, sb,
)

IMAGE_LABELS = {
    "cipherops-eco-nsd": "NSD authoritative servers",
    "cipherops-eco-pdns": "PowerDNS authoritative servers",
    "cipherops-eco-unbound": "Unbound validating resolver",
    "cipherops-eco-tools": "Signing & probe tools",
}


def _finish_prepare_job(h: driver.LabHandle, slot) -> None:
    """Take over a Prepare job that has just ended: update this session and the Activity log, once.

    The worker has already saved the session summary to disk; this adds what only the page can do
    (open the signing replay, log the result). ``handled`` is stored with the job, so a second browser
    tab, or a later session, does not repeat it.
    """
    stt = prepare_job.status(h)
    state = stt.get("state")
    if state not in ("done", "failed", "stopped") or stt.get("handled"):
        return
    prepare_job.mark_handled(h)
    scen_txt = ", ".join(stt.get("scenarios") or [])
    if state != "done":
        msg = str(stt.get("error") or "Signing did not finish.")[-2000:]
        slot.error(msg[:600])
        activity("err", "Signing failed", msg, phase="prepare", source="prepare", h=h)
        return
    secs = float(stt.get("wall_s") or 0)
    summary = stt.get("summary") or driver.prepare_summary(h, wall_s=secs)
    ss = st.session_state
    ss.prepare_wall_s = secs
    ss.show_prepare_metrics = True
    ss.replay_fresh = True  # Setup → Overview opens the signing replay
    ss.prepare_summary = summary
    log = prepare_job.log_text(h)
    ss.last_log = log[-8000:]
    _log_chunks(log, phase="prepare", source="prepare", title="prepare")
    n_scen = len(summary.get("scenarios") or stt.get("scenarios") or [])
    activity("ok", f"Zones signed ({secs:.0f}s)",
             f"Signed zones for {n_scen} algorithm(s): {scen_txt}. Watch the signing replay on this page, "
             "or open Results for sign times.", phase="prepare", source="prepare", h=h)
    activity("info", "Signing paths",
             f"work: `{summary['work_dir']}`\nzones: `{summary['zones_dir']}`\n"
             f"active: `{summary['active_dir']}`\ncompose: `{summary['compose']}`",
             phase="prepare", source="prepare", h=h, tech=True)
    slot.success(f"Done · {secs:.0f}s")


def sidebar_lab(h: driver.LabHandle, stt: dict) -> None:
    _sidebar_brand("lab")
    st.sidebar.markdown("### Lab")
    bench_busy = suite_mod.running_suite()
    if bench_busy:
        st.sidebar.warning(f"Benchmark {bench_busy['id']} is using the lab. Sign zones, Start and Stop are "
                           "paused until it finishes or is cancelled.")

    r = readiness(stt)
    prepared_session = r["prepared"] and prepare_metrics_visible(h)
    _hint("Green means ready. Yellow means found on disk from an earlier session.")

    stack = h.stack
    building = image_job.is_running()
    _hint(f"Lab version **{driver.stack_label(stack)}**: change it above the steps.")

    # —— Step 1: prepare (zone design, then sign) ——
    prep_state = "done" if prepared_session else ("partial" if r["prepared"] else "none")
    st.sidebar.markdown(_step_label(1, gl.label("sign_zones"), prep_state))
    _hint("Design the zones, sign them, then open the Zones tab to inspect unsigned and signed files.")
    size_keys = list(driver.ZONE_SIZE_PRESETS.keys())
    size = sb(
        st.sidebar.selectbox, "zone_size", "small", "Zone size", options=size_keys,
        format_func=lambda k: driver.ZONE_SIZE_PRESETS[k]["label"],
        help="Controls how many zones and names are generated. Use Small for a first visit, "
             "or Custom to set the numbers yourself.",
    )
    if size == driver.CUSTOM_SIZE:
        st.sidebar.markdown("**Custom zones**")
        sb(st.sidebar.text_input, "custom_tlds", "test", "TLDs",
           help="Comma-separated, e.g. test, lab. One server per TLD (up to 9).")
        sb(st.sidebar.number_input, "custom_sld_count", 4, "Leaf zones", min_value=1, max_value=200, step=1,
           help="Second-level zones, spread round-robin over the TLDs.")
        sb(st.sidebar.text_input, "custom_sizes", "25, 50", "Names per leaf zone",
           help="Comma-separated; the list repeats across the leaf zones, e.g. 25, 100, 250.")
        sb(st.sidebar.number_input, "custom_servers", 1, "Leaf servers", min_value=1, max_value=9, step=1,
           help="Servers that host the leaf zones (up to 9, and no more than leaf zones).")
        sb(st.sidebar.number_input, "custom_seed", driver.DEFAULT_SEED, "Seed", min_value=0,
           max_value=2**31 - 1, step=1, help="Same numbers and seed give the same zones every time.")
    shape, shape_errors, shape_warnings = _shape()
    if shape_errors:
        for msg in shape_errors:
            st.sidebar.error(msg)
    else:
        _hint(f"{shape['sld_count']} leaf zones · TLDs: {', '.join(shape['tlds'])}")
        for msg in shape_warnings:
            st.sidebar.warning(msg)

    all_sc = list(driver.SCENARIO_ALGS.keys())
    default_sc = [s for s in ("ecdsa", "slh-dsa", "mtl") if s in all_sc]
    sc = sb(
        st.sidebar.multiselect, "scenarios", default_sc, "Algorithms", options=all_sc,
        help=gl.tip("algorithm") + " Change this, then sign the zones again.",
    )
    sb(
        st.sidebar.selectbox, "key_scheme", "csk", gl.label("key_scheme"),
        options=list(driver.KEY_SCHEMES),
        format_func=lambda k: {"csk": "CSK (one key)", "ksk-zsk": "KSK + ZSK"}.get(k, k),
        help=gl.tip("key_scheme"),
    )
    if cfg("key_scheme", "csk") == "ksk-zsk" and stack == "draft06" and any(
            s in (sc or []) for s in ("mtl", "ml-dsa-mtl", "mixed-mtl")):
        st.sidebar.warning(
            f"With separate KSK and ZSK keys, MTL lookups usually fail on **{driver.stack_label('draft06')}** "
            f"(a known bug in that Verisign version). Choose **CSK (one key)**, or change the lab version to "
            f"**{driver.stack_label('ietf127')}**, where this works.")
    sb(st.sidebar.number_input, "jobs", 2, "Sign jobs", min_value=1, max_value=8,
       help=gl.tip("parallel_jobs"))
    if not sc:
        st.sidebar.warning("Select at least one algorithm")
    _warn_unvalidated(stack, sc)

    _finish_prepare_job(h, st.sidebar.empty())  # a fixed place: the message goes away on the next run, the buttons below stay
    signing = prepare_job.is_running(h)
    no_images = not r["images"]
    if no_images:
        _hint("Needs the lab images (panel above).")
    if signing:
        _hint("Signing is running. Watch it live on this page.")
    if st.sidebar.button(gl.label("sign_zones"), key="btn_prep", help=gl.tip("sign_zones"), width="stretch",
                         disabled=not sc or bool(shape_errors) or signing or bool(bench_busy) or building or no_images):
        _apply_ui_config(h)
        jobs = int(cfg("jobs", 2))
        scen_txt = ", ".join(sc)
        scheme = cfg("key_scheme", "csk")
        activity("step", "Signing zones",
                 f"Size {size} · {scen_txt} · keys {scheme}", phase="prepare", source="prepare", h=h)
        try:
            prepare_job.start(h, jobs=jobs, scenarios=list(sc))  # returns at once; Lab shows it live
            st.session_state.pop("replay_fresh", None)
        except Exception as e:  # noqa: BLE001
            st.sidebar.error(str(e)[:600])
            activity("err", "Signing failed to start", str(e)[:2000], phase="prepare", source="prepare", h=h)
        st.rerun()

    # —— Step 2: start / stop ——
    st.sidebar.markdown(_step_label(2, "Start", "done" if r["running"] else "none"))
    _hint("Start root, TLD, leaf, and resolver containers. Only one lab runs at a time, "
          "so starting stops any other one.")
    can_start = bool(r["prepared"])
    others = stt.get("other_running") or []
    if others and not r["running"]:
        _hint(f"Containers are still up for {', '.join(others)}. That is another zone size or lab version. "
              "Sign the zones here, then Start replaces those containers. Stop stops them now.")
    elif not can_start:
        _hint("Start stays off until the zones of this size are signed (compose + manifests on disk).")
    b3a, b3b = st.sidebar.columns(2)
    start = b3a.button("Start", key="btn_up", width="stretch",
                       disabled=not can_start or bool(bench_busy or signing or building or no_images))
    stop = b3b.button("Stop", key="btn_down", width="stretch", disabled=bool(bench_busy))
    working = st.sidebar.empty()
    signal = st.sidebar.empty()  # tells the lab map that Start or Stop is under way
    st.sidebar.markdown("---")
    if st.sidebar.button("Refresh", width="stretch", key="sb_refresh_setup"):
        st.rerun()

    # The work comes after everything is drawn: until it is done, the browser would show the old buttons below the new ones.
    if start:
        if not h.prepared():
            working.error("Sign the zones first. There is nothing signed to start for this lab.")
            activity("err", "Start blocked", "Lab is not prepared", phase="compose", source="compose", h=h)
        else:
            activity("step", "Starting the lab", f"Image set {driver.stack_label(h.stack)}",
                     phase="compose", source="compose", h=h)
            live_map.beacon(live_map.TOPOLOGY, live_map.lab(lab_state(h, stt), phase="starting"), where=signal)
            with working, st.spinner("Starting the lab…"):
                try:
                    log = driver.up(h)
                    st.session_state.last_log = log[-4000:]
                    st.session_state.pop("last_start_error", None)
                    _log_chunks(log, phase="compose", source="compose", title="up")
                    activity("ok", "Lab is running", "DNS servers and resolver are up.",
                             phase="compose", source="compose", h=h)
                except Exception as e:  # noqa: BLE001
                    msg = str(e)
                    st.session_state.last_start_error = msg[-4000:]
                    activity("err", "Start failed", msg[-3000:], phase="compose", source="compose", h=h)
            st.rerun()
    if stop:
        live_map.beacon(live_map.TOPOLOGY, live_map.lab(lab_state(h, stt), phase="stopping"), where=signal)
        with working, st.spinner("Stopping the lab…"):
            try:
                driver.down(h)
                st.session_state.pop("last_start_error", None)
                activity("ok", "Lab stopped", "", phase="compose", source="compose", h=h)
            except Exception as e:  # noqa: BLE001
                activity("err", "Stop failed", str(e)[:2000], phase="compose", source="compose", h=h)
                st.toast(f"Stop failed: {str(e)[:300]}", icon="⚠️")
        st.rerun()


# ─────────────────────────── SETUP ───────────────────────────

def _render_prepare_summary(h: driver.LabHandle) -> None:
    summary = st.session_state.get("prepare_summary")
    if not summary or summary.get("tag") != h.tag:      # nothing yet, or of the version or size shown before
        sess = driver.load_session(h)
        summary = sess.get("prepare_summary")
        if summary:
            st.session_state.prepare_summary = summary
    if not summary and h.prepared():
        wall = driver.load_session(h).get("prepare_wall_s")
        summary = driver.prepare_summary(h, wall_s=wall)
        st.session_state.prepare_summary = summary
    if not summary:
        return
    with st.expander("What signing created", expanded=True):
        wall = summary.get("wall_s")
        wall_txt = f"{wall:.1f}" if isinstance(wall, (int, float)) else (wall or "—")
        st.markdown(
            f"Signed **{summary.get('lab')}** in **{wall_txt}** s — "
            f"leaf zones first, then TLD, then root. "
            f"Files below are what the running lab serves."
        )
        st.code(
            "\n".join([
                f"work     {summary.get('work_dir')}",
                f"zones    {summary.get('zones_dir')}",
                f"active   {summary.get('active_dir')}",
                f"compose  {summary.get('compose')}",
            ]),
            language="text",
        )
        rows = summary.get("scenarios") or []
        if rows:
            st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)


def planned_lab(h: driver.LabHandle) -> None:
    """The numbers behind the current Setup choice, and the exact config the lab will use."""
    shape, errors, warnings = _shape()
    with box("lab_plan"):
        st.markdown("**Planned lab**")
        if errors or shape is None:
            for e in errors:
                st.error(e)
            return
        scenarios = list(cfg("scenarios") or [])
        stats = driver.shape_stats(shape, scenarios, int(cfg("jobs", 2)))
        m = st.columns(5)
        m[0].metric("Zones", stats["zones"], help="Root + TLDs + leaf zones")
        m[1].metric("Leaf names", f"{stats['names']:,}")
        m[2].metric("Containers", stats["containers"], help="Root, TLD and leaf servers, resolver and client")
        m[3].metric("Signatures", f"~{stats['est_rrsigs']:,}", help="Signatures (RRSIG records) per algorithm, estimated")
        m[4].metric("Signing time", driver.format_duration(stats["est_prepare_s"]),
                    help="Rough estimate from the Medium lab; SLH-DSA dominates.")
        sizes = ", ".join(str(s) for s in shape["sld_sizes"])
        st.caption(
            f"TLDs **{', '.join(shape['tlds'])}** · {shape['sld_count']} leaf zones on "
            f"{shape['sld_servers']} server(s) · names per zone cycle **{sizes}** · "
            f"lab folder **{h.tag}**"
        )
        for w in warnings:
            st.warning(w)
        cfg_path = ECO_DIR / h.config
        if cfg_path.is_file():
            with st.expander("Effective configuration (read-only)"):
                text = cfg_path.read_text(encoding="utf-8")
                st.code(text, language="yaml")
                st.download_button("Download YAML", data=text, file_name=f"{h.lab}.yaml",
                                   mime="text/yaml", key="cfg_dl")


def _clock(seconds: float) -> str:
    m, s = divmod(int(max(0, seconds)), 60)
    return f"{m}:{s:02d}"


_STATE_TEXT = {"waiting": "waiting", "signing": "signing…", "done": "signed"}


@st.fragment(run_every=1.0)
def _prepare_live_body(h: driver.LabHandle, s: lab_guide.State | None = None, error: str = "") -> None:
    """Polls the Prepare job once a second and redraws the monitor. Hands over when the job ends."""
    job = prepare_job.status(h)
    if job.get("state") not in prepare_job.ACTIVE_STATES:
        st.rerun()  # whole page: the sidebar takes over the result and the replay opens
        return
    started = float(job.get("started") or time.time())
    live = prepare_job.live_state(prepare_job.events(h), expected=job.get("scenarios"))
    elapsed = time.time() - started
    if s is not None:  # the lab map above blinks the tier being signed
        live_map.beacon(live_map.TOPOLOGY, live_map.lab(s, signing=live, error=error))

    if not live["scenarios"]:
        st.progress(0.0, text=f"Starting the signing container… {_clock(elapsed)}")
    else:
        done, total = live["zones_done"], live["zones_total"]
        st.progress(min(1.0, live["fraction"]), text=f"{done} of {total} zones signed · {_clock(elapsed)} elapsed")

        pills = []
        for x in live["scenarios"]:
            pills.append(f"**{x['scenario']}** {_STATE_TEXT[x['state']]} ({x['done']}/{x['total']})")
        pills += [f"**{s}** waiting" for s in live["pending"]]
        st.markdown("  ·  ".join(pills))

        cur = next(x for x in live["scenarios"] if x["scenario"] == live["current"])
        algs = cur["algorithms"]
        if algs:
            st.caption("Signing **{}** with: ".format(cur["scenario"]) + " · ".join(
                f"{prepare_job.TIER_LABEL[t].lower()} {algs[t]}" for t in prepare_job.TIER_ORDER if t in algs))

        cols = st.columns(len(prepare_job.TIER_ORDER))
        for col, tier in zip(cols, prepare_job.TIER_ORDER):
            t = cur["tiers"].get(tier) or {"total": 0, "done": 0, "signing": 0}
            col.metric(prepare_job.TIER_LABEL[tier], f"{t['done']} / {t['total']}",
                       f"{t['signing']} signing now" if t["signing"] else None, delta_color="off")

        left, right = st.columns([3, 2])
        with left:
            # natural size: stretching a small graph to the column makes the boxes huge and the text tiny
            st.graphviz_chart(prepare_job.live_dot(cur))
        with right:
            tier_rank = {t: i for i, t in enumerate(prepare_job.TIER_ORDER)}
            rows = []
            for z in sorted(cur["zones"], key=lambda z: (tier_rank.get(z["tier"], 9), z["origin"])):
                if z["state"] == "done":
                    took = f"{float(z.get('sign_s') or 0):.1f} s"
                elif z["state"] == "signing" and z.get("elapsed") is not None:
                    took = f"{z['elapsed']:.0f} s…"
                else:
                    took = ""
                rows.append({"Zone": z["origin"], "Tier": prepare_job.TIER_LABEL.get(z["tier"], z["tier"]),
                             "State": _STATE_TEXT[z["state"]],
                             "RRSIGs": int(z["rrsigs"]) if z.get("rrsigs") is not None else None,
                             "Sign time": took})
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=min(420, 38 + 35 * len(rows)))

    st.caption("Zones sign in parallel (Sign jobs), tier by tier: leaf zones first, then each TLD with its "
               "children's DS records, then the root. RRSIG counts and times are measured as each zone finishes.")
    with st.expander("Signer output"):
        st.code(prepare_job.log_text(h, 4000) or "(nothing printed yet)", language="text")
    if st.button("Cancel signing", key="btn_prep_cancel"):
        prepare_job.cancel(h)
        activity("info", "Signing cancelled", "", phase="prepare", source="prepare", h=h)
        st.rerun()


def prepare_live_panel(h: driver.LabHandle, stt: dict) -> None:
    st.markdown("### Signing live")
    s = lab_state(h, stt)
    with st.expander("How this lab maps to real-world DNS", expanded=True):
        lab_map(h, s, stt, signing=prepare_job.live_state(prepare_job.events(h), expected=prepare_job.status(h).get("scenarios")))
    _prepare_live_body(h, s, _map_error(stt))


def setup_replay(h: driver.LabHandle, *, key: str) -> None:
    """Animated replay of how the hierarchy was signed (built from the signing manifests on disk)."""
    manifests = driver.list_manifests(h) if (prepare_metrics_visible(h) and h.prepared()) else {}
    if not manifests:
        st.info("The signing replay appears here after you sign the zones (Step 1 in the sidebar).")
        return
    names = compare.order_scenarios(manifests)
    pick = names[0]
    if len(names) > 1:
        pick = st.radio(
            "Algorithm", names, horizontal=True, key=f"replay_pick_{key}",
            index=names.index("mtl") if "mtl" in names else 0,
            help="Each algorithm signs the same zones. Compare how many signatures each one needs.",
        )
    size_key = cfg("zone_size", "small")
    size_label = driver.ZONE_SIZE_PRESETS.get(size_key, {}).get("label", str(size_key))
    scene = prepare_story.build_scene(
        manifests[pick], lab=h.lab, scenario=pick,
        zones_dir=h.work / "zones" / pick, size_label=size_label,
    )
    _embed_html(prepare_story.render_html(scene), height="content")
    st.caption(
        "**Want more records?** Change **Zone size** in the sidebar (Small, Medium, Large, or **Custom…** for "
        "TLDs, leaf zones and names per leaf zone), then press **Sign zones**. The replay always shows the last signing run."
    )
    st.caption(
        "Time is compressed so every tier takes the same few seconds; the real signing times are on the labels. "
        "Record counts are the RRSIGs found in the signed zone files; the tree is drawn from that count "
        "(one leaf per signed RRset, one perfect tree per 1-bit of the count)."
    )


def setup_overview(h: driver.LabHandle, stt: dict) -> None:
    imgs = stt.get("images") or {}

    err = st.session_state.get("last_start_error")
    if err:
        with box("lab_start_error"):
            st.error("**Start failed.** This is the full message from Docker.")
            st.code(err[-2500:], language="text")
            if st.button("Dismiss start error", key="dismiss_start_err"):
                st.session_state.pop("last_start_error", None)
                st.rerun()

    s = lab_state(h, stt)
    # Open once there is something to watch: signed zones or running servers.
    with st.expander("How this lab maps to real-world DNS", expanded=bool(s.prepared or s.up)):
        lab_map(h, s, stt)

    c = st.columns(4)
    c[0].metric("Images ready", f"{sum(imgs.values())} of {len(imgs) or 3}")
    c[1].metric("Algorithms signed", len(s.signed), help="Signed for this zone size, among the ones ticked on the left.")
    c[2].metric("Containers ready", f"{len(s.up)} of {len(s.containers)}")
    c[3].metric("Answering now", s.active if s.up and s.active else "nothing yet",
                help="The one algorithm the servers answer with at this moment.")

    note = lab_guide.note(s)
    with box("lab_now"):
        say = st.warning if note.kind in ("outdated", "partly", "docker_off") else st.markdown
        say(f"**{note.title}.** {note.before}".strip())
        if s.containers:
            with st.expander("Container details"):
                _container_table(s)
        if note.after:
            st.markdown(note.after)
        if note.kind == "running":
            def _to_query() -> None:
                from live_lab.ui.track_simulated import set_live_lab_focus
                set_live_lab_focus("query")
                _go("simulated", "live")

            left, right, _ = st.columns([4, 5, 3])
            left.button("Continue: query the lab →", on_click=_to_query, key="lab_to_live", type="primary", width="stretch")
            right.button("Or run the suite benchmark →", on_click=_go, args=("simulated", "benchmark"),
                         key="lab_to_bench", width="stretch")

    if st.session_state.get("replay_fresh") and h.prepared():
        with box("lab_replay"):
            top, hide = st.columns([6, 1])
            top.markdown("**Signing replay** · how the hierarchy was just signed")
            hide.button("Hide", key="hide_replay", on_click=lambda: st.session_state.pop("replay_fresh", None))
            setup_replay(h, key="fresh")

    planned_lab(h)

    st.markdown("**Images**")
    for name, ok in imgs.items():
        repo, _, tag = name.partition(":")
        st.write(("🟢" if ok else "🔴"), IMAGE_LABELS.get(repo, repo) + (f" · {tag}" if tag else ""))


def _map_error(stt: dict) -> str:
    return str(stt.get("error") or stt.get("docker_problem") or "")


def lab_map(h: driver.LabHandle, s: lab_guide.State, stt: dict, *, signing: dict | None = None) -> None:
    """The live lab map. It is drawn once; signing, Start and Stop update it through its beacon."""
    error = _map_error(stt)
    try:
        html = topology_view.render(h, s, error=error, live=live_map.lab(s, signing=signing, error=error),
                                    beacon=f"co-live-{live_map.TOPOLOGY}")
    except (OSError, yaml.YAMLError, KeyError, TypeError) as e:
        st.warning(f"Cannot read the lab topology: {e}")
    else:
        _embed_html(html, height="content")


def _container_table(s: lab_guide.State) -> None:
    """Every container by name, with what it does and whether it is ready, also before Start has created them."""
    waiting = "not running" if s.up else ("starts when you press Start" if s.prepared else "sign first, then Start")
    st.markdown("\n".join(["| Container | What it does | State |", "|---|---|---|", *(
        f"| **{c.name}** | {c.role[0].upper()}{c.role[1:]} | {'🟢 ready' if c.up else ('🔴 ' if s.up else '⚪ ') + waiting} |"
        for c in s.containers)]))


def setup_results(h: driver.LabHandle) -> None:
    if not (prepare_metrics_visible(h) and h.prepared()):
        st.info("Signing results appear here after you sign the zones.")
        return
    _render_prepare_summary(h)
    rows = driver.manifest_rows(h)
    if not rows:
        return
    df = pd.DataFrame(rows)
    scenarios = sorted(df["scenario"].unique())
    pick = st.multiselect("Algorithms", scenarios, default=scenarios, key="setup_res_pick")
    view = df[df["scenario"].isin(pick)] if pick else df
    wall = st.session_state.get("prepare_wall_s") or driver.load_session(h).get("prepare_wall_s")
    if wall:
        st.metric("Signing wall time", f"{wall:.1f}s")
    st.dataframe(
        view[["scenario", "tier", "origin", "sign_seconds", "verify_seconds", "signed_bytes", "rrsig_count"]],
        width="stretch", hide_index=True,
    )
    agg = view.groupby("scenario", as_index=False).agg(
        sign_seconds=("sign_seconds", "sum"), verify_seconds=("verify_seconds", "sum"),
    )
    c1, c2 = st.columns(2)
    c1.plotly_chart(px.bar(agg, x="scenario", y="sign_seconds", title="Sign (s)"), width="stretch")
    c2.plotly_chart(px.bar(agg, x="scenario", y="verify_seconds", title="Zone verify (s)"),
                    width="stretch")


def zones_browser(h: driver.LabHandle) -> None:
    """Browse unsigned / signed zone files and the Prepare manifest after signing."""
    st.markdown("### Zone files")
    st.caption(
        "After **Sign zones**, open what CipherOps wrote under the lab work folder: "
        "unsigned zones, signed zones the servers serve, and the scenario manifest. "
        "Private DNS keys are never shown."
    )
    manifests = driver.list_manifests(h) if h.prepared() else {}
    if not manifests:
        st.info("Sign zones in the sidebar (Step 1). The unsigned and signed zone files will appear here.")
        return

    names = compare.order_scenarios(manifests)
    active = h.active_scenario()
    default_i = names.index(active) if active in names else (names.index("mtl") if "mtl" in names else 0)
    scenario = st.radio(
        "Algorithm", names, horizontal=True, key="zones_browser_scenario", index=default_i,
        help="Each algorithm has its own folder under work/zones/.",
    )
    rows = driver.list_zone_artifacts(h, scenario)
    if not rows:
        st.warning(f"No zone entries in the manifest for `{scenario}`.")
        return

    table = [{
        "Origin": r["origin"],
        "Tier": r["tier"],
        "Signed bytes": r["signed_bytes"],
        "RRSIGs": r["rrsig_count"],
        "Signed on disk": "yes" if r["signed_exists"] else "missing",
        "Unsigned on disk": "yes" if r["unsigned_exists"] else "missing",
        "Keys dir": "present" if r["keys_present"] else "—",
    } for r in rows]
    st.dataframe(table, width="stretch", hide_index=True)

    origins = [r["origin"] for r in rows]
    pick_origin = st.selectbox("Zone", origins, key="zones_browser_origin")
    row = next(r for r in rows if r["origin"] == pick_origin)

    kind = st.radio(
        "File",
        ("Signed zone", "Unsigned zone", "Manifest"),
        horizontal=True,
        key="zones_browser_kind",
        help="Signed = what NSD serves. Unsigned = before ldns-signzone. Manifest = JSON inventory.",
    )
    if kind == "Manifest":
        path = h.work / "zones" / scenario / "manifest.json"
        download_name = f"{scenario}-manifest.json"
        lang = "json"
    elif kind == "Unsigned zone":
        path = Path(row["unsigned_path"])
        download_name = path.name
        lang = "text"
    else:
        path = Path(row["signed_path"])
        download_name = path.name
        lang = "text"

    st.caption(f"`{path}`")
    preview = driver.read_zone_preview(path)
    if preview.get("error"):
        st.warning(preview["error"])
        return
    if preview.get("truncated"):
        st.caption(
            f"Preview truncated (showing start of file · {preview.get('size', 0):,} bytes on disk). "
            "Download for the full file."
        )
    st.code(preview.get("text") or "(empty)", language=lang)
    try:
        data = path.read_bytes()
    except OSError as e:
        st.error(str(e)[:300])
        return
    st.download_button(
        "Download full file",
        data=data,
        file_name=download_name,
        mime="application/json" if kind == "Manifest" else "text/plain",
        key=f"zones_dl_{scenario}_{row['stem']}_{kind}",
    )


def lab_body(h: driver.LabHandle, stt: dict) -> None:
    """Prepare step: sign zones, inspect zone files, then start the lab (controls in the sidebar)."""
    if image_job.is_running():
        st.info("Images are being built or pulled. The lab buttons stay off until they are ready.")
    if prepare_job.is_running(h):
        # Signing is in progress: show it live. The other tabs describe the previous Prepare, so they
        # wait until it ends (the page reruns by itself and opens the replay).
        prepare_live_panel(h, stt)
        return
    # Overview stays first: it says what is signed, what Start launches and what to do next.
    overview, zones, replay, results = st.tabs(["Overview", "Zones", "Signing replay", "Results"])
    with zones:
        zones_browser(h)
    with overview:
        setup_overview(h, stt)
    with replay:
        setup_replay(h, key="tab")
    with results:
        setup_results(h)
