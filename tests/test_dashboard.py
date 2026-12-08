"""Headless smoke test of the Streamlit lab dashboard: every page and every step of both tracks renders without an
exception, the node prerequisite is shown, and the navigation helpers map old tile names to the right step."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "dashboard" / "live_lab" / "app.py"
sys.path.insert(0, str(ROOT / "dashboard"))


def _run(tile=None, step=None, cfg=None):
    testing = pytest.importorskip("streamlit.testing.v1")
    at = testing.AppTest.from_file(str(APP), default_timeout=180)
    if tile:
        at.query_params["tile"] = tile
    if step:
        at.query_params["step"] = step
    if cfg:
        at.session_state["cfg"] = cfg
    at.run()
    return at


@pytest.mark.parametrize("tile", [None, "offline", "simulated", "compare", "learn", "adopt", "setup", "reset"])
def test_page_renders_without_exceptions(tile):
    at = _run(tile)
    assert not at.exception, [e.message for e in at.exception]


def test_maintenance_blocks_controls_until_activation_finishes(tmp_path, monkeypatch):
    marker = tmp_path / "maintenance"
    marker.write_text("Activating a release")
    monkeypatch.setenv("CIPHEROPS_MAINTENANCE_FILE", str(marker))
    at = _run("offline", "run")
    assert not at.exception
    assert any("maintenance" in warning.value for warning in at.warning)
    assert not at.button


@pytest.mark.parametrize("tile,step", [
    ("offline", "run"), ("offline", "results"),
    ("simulated", "live"), ("simulated", "benchmark"),
])
def test_every_step_of_a_track_renders_without_exceptions(tile, step):
    at = _run(tile, step)
    assert not at.exception, [e.message for e in at.exception]
    assert at.session_state[f"step_{tile}"] == step


def test_topology_uses_actual_containers_addresses_and_images(tmp_path):
    import json
    from types import SimpleNamespace
    from live_lab import lab_guide, topology_view

    compose = tmp_path / "compose.yml"
    compose.write_text(
        "services:\n"
        "  tld-test:\n"
        "    image: 'custom-nsd:tag</script>'\n"
        "    networks:\n"
        "      dnsnet: {ipv4_address: 10.53.0.11}\n"
        "  tld-lab:\n"
        "    networks:\n"
        "      dnsnet: {ipv4_address: 10.53.0.12}\n",
        encoding="utf-8",
    )
    state = lab_guide.State(containers=(
        lab_guide.Container("tld-test", "eco-tld-test", "TLD", True),
        lab_guide.Container("tld-lab", "eco-tld-lab", "TLD", False),
    ))
    html = topology_view.render(SimpleNamespace(compose=compose), state)
    raw = html.split('<script id="lab-state" type="application/json">', 1)[1].split("</script>", 1)[0]
    payload = json.loads(raw)
    assert [(c["role"], c["name"], c["ip"], c["status"]) for c in payload["containers"]] == [
        ("tld", "eco-tld-test", "10.53.0.11", "Running"),
        ("tld", "eco-tld-lab", "10.53.0.12", "Not running"),
    ]
    assert payload["containers"][0]["image"] == "custom-nsd:tag</script>"
    assert "</script>" not in raw


@pytest.mark.parametrize("docker,outdated,error,expected", [
    (True, False, "", "Running"),
    (False, False, "", "Unknown"),
    (True, False, "Docker status failed", "Unknown"),
    (True, True, "", "Restart required"),
])
def test_topology_distinguishes_unavailable_and_outdated_status(tmp_path, docker, outdated, error, expected):
    import json
    from types import SimpleNamespace
    from live_lab import lab_guide, topology_view

    state = lab_guide.State(
        docker=docker, outdated=outdated,
        containers=(lab_guide.Container("root", "eco-root", "root", True),),
    )
    html = topology_view.render(SimpleNamespace(compose=tmp_path / "not-signed.yml"), state, error=error)
    raw = html.split('<script id="lab-state" type="application/json">', 1)[1].split("</script>", 1)[0]
    container = json.loads(raw)["containers"][0]
    assert container["status"] == expected
    assert container["ip"] == ""  # no invented address before Compose is generated


def test_topology_overview_keeps_visual_and_container_details_collapsed(monkeypatch):
    from live_lab import lab_guide
    from live_lab.ui import lab
    from streamlit.testing.v1 import AppTest

    state = lab_guide.State(containers=(lab_guide.Container("root", "eco-root", "root"),))
    monkeypatch.setattr(lab, "lab_state", lambda h, stt: state)
    monkeypatch.setattr(lab, "planned_lab", lambda h: None)

    def page():
        from live_lab import driver
        from live_lab.ui.lab import setup_overview
        setup_overview(driver.LabHandle(), {"images": {}})

    at = AppTest.from_function(page).run()
    assert not at.exception, [e.message for e in at.exception]
    expanders = {e.label: e for e in at.expander}
    for label in ("How this lab maps to real-world DNS", "Container details"):
        assert label in expanders
        assert not expanders[label].proto.expanded
    assert any("eco-root" in m.value for m in at.markdown)
    order = [element.type for element in at.main]
    assert order.index("expander") < order.index("metric")


@pytest.mark.parametrize("running", [False, True])
def test_offline_operations_depiction_is_collapsed_before_and_open_during_a_run(monkeypatch, running):
    import streamlit as st
    from live_lab.ui import benchmark_offline as offline
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(offline, "_finish_offline_job", lambda: None)
    monkeypatch.setattr(offline.offline_job, "is_running", lambda: running)
    monkeypatch.setattr(offline.offline_job, "status", lambda: {})
    monkeypatch.setattr(offline, "_offline_plan", lambda preset: st.markdown("Planned run"))
    monkeypatch.setattr(offline, "_offline_running", lambda status: st.markdown("Running benchmark"))

    def page():
        from live_lab.ui.benchmark_offline import benchmark_offline_run
        benchmark_offline_run()

    at = AppTest.from_function(page).run()
    assert not at.exception, [e.message for e in at.exception]
    expander = next(e for e in at.expander if e.label == "How offline code maps to DNS operations")
    assert expander.proto.expanded == running  # open while a run lights up its steps
    assert any(("Running benchmark" if running else "Planned run") in m.value for m in at.markdown)
    order = [element.type for element in at.main]
    assert order.index("expander") < order.index("markdown")


@pytest.mark.parametrize("old,expected", [("lab", "live"), ("live", "live"), ("benchmark", "benchmark")])
def test_old_tile_names_open_the_matching_step(old, expected):
    at = _run(old)
    assert not at.exception, [e.message for e in at.exception]
    assert at.session_state["nav"] == "simulated" and at.session_state["step_simulated"] == expected


@pytest.mark.parametrize("tile,cfg", [
    ("compare", {"cmp_view": "evolution"}),
    ("compare", {"cmp_view": "runs"}),
    ("compare", {"cmp_src": "live"}),
    ("compare", {"cmp_view": "runs", "cmp_src": "live"}),
    ("compare", {"cmp_src": "lab"}),  # a source that no longer exists, kept in an older session
])
def test_compare_views_render_without_exceptions(tile, cfg):
    at = _run(tile, cfg=cfg)
    assert not at.exception, [e.message for e in at.exception]


def test_home_is_ordered_for_a_newcomer_and_keeps_reset_off_the_cards():
    at = _run(None)
    keys = [b.key for b in at.main.button if (b.key or "").startswith("open_")]
    assert keys == ["open_learn", "open_simulated", "open_offline", "open_compare", "open_adopt"]  # Adoption is the circle in the middle
    assert "open_reset" in [b.key for b in at.sidebar.button]


def test_the_lab_gate_opens_the_prepare_panel():
    """Regression: from the Query panel the button led to the page already shown."""
    from live_lab.ui import common
    from streamlit.testing.v1 import AppTest

    def page():
        import streamlit as st
        from live_lab.ui import common
        st.session_state.setdefault("live_lab_focus", "query")
        st.button("go", on_click=common._go_prepare, key="go")

    at = AppTest.from_function(page).run()
    at.button(key="go").click().run()
    assert at.session_state["live_lab_focus"] == "prepare" and at.session_state[common.step_key("simulated")] == "live"


def test_the_browser_back_button_returns_to_the_page_before():
    """Regression: the address was read only on the first visit, so Back changed it and the page stayed."""
    from streamlit.testing.v1 import AppTest

    def page():
        import streamlit as st
        from live_lab.ui import common
        common._init_nav()
        st.button("lab", on_click=common._go, args=("simulated", "live"), key="lab")
        if st.session_state.nav == "simulated":
            common.step_bar("simulated", {})
            st.radio("panel", ["prepare", "query"], key="live_lab_focus")

    def place():
        return at.session_state["nav"], {k: v[0] if isinstance(v, list) else v for k, v in at.query_params.items()}

    at = AppTest.from_function(page).run()
    assert place() == ("home", {})
    at.button(key="lab").click().run()
    assert place() == ("simulated", {"tile": "simulated", "step": "live"})
    at.radio(key="live_lab_focus").set_value("query").run()
    assert place() == ("simulated", {"tile": "simulated", "step": "live", "panel": "query"}), "a panel has its own address"
    del at.query_params["panel"]  # what the browser sends after Back
    at.run()
    assert at.session_state["live_lab_focus"] == "prepare" and place() == ("simulated", {"tile": "simulated", "step": "live"})
    at.query_params.clear()
    at.run()
    assert not at.exception and place() == ("home", {})


def test_image_readiness_is_a_prerequisite_not_a_step():
    from live_lab.ui import common
    assert [k for k, _ in common.TRACKS["offline"]["steps"]] == ["run", "results"]
    assert [k for k, _ in common.TRACKS["simulated"]["steps"]] == ["live", "benchmark"]
    for track in ("offline", "simulated"):
        at = _run(track)
        labels = at.radio(key=f"step_{track}").options
        assert not any("mage" in label for label in labels)
        text = " ".join(m.value for m in at.markdown)
        assert "Node ready" in text or "Needed on this node" in text  # the prerequisite panel is on the page
    assert at.radio(key="step_simulated").options[0].startswith("Live lab")
    assert "①" not in " ".join(at.radio(key="step_simulated").options)


def test_help_text_is_on_by_default_and_toggles():
    at = _run("simulated")
    assert at.session_state["show_help"]
    shown = len(at.sidebar.caption)
    at.sidebar.toggle(key="show_help").set_value(False).run()
    assert not at.exception
    assert len(at.sidebar.caption) < shown


def test_resolve_tile_maps_old_names_and_ignores_unknown_steps():
    from live_lab.ui import common
    assert common.resolve_tile("lab") == ("simulated", "live")
    assert common.resolve_tile("live") == ("simulated", "live")
    assert common.resolve_tile("benchmark") == ("simulated", "benchmark")
    assert common.resolve_tile("offline") == ("offline", "run")
    assert common.resolve_tile("offline", "results") == ("offline", "results")
    assert common.resolve_tile("offline", "image") == ("offline", "run")      # the old image step is gone
    assert common.resolve_tile("simulated", "images") == ("simulated", "live")
    assert common.resolve_tile("simulated", "prepare") == ("simulated", "live")
    assert common.resolve_tile("simulated", "query") == ("simulated", "live")
    assert common.resolve_tile("setup") == ("setup", None)
    assert common.resolve_tile("does-not-exist") == ("home", None)


def _lab_state(up=False, prepared=True, **kw):
    from live_lab import lab_guide
    names = (("client", "eco-client"), ("unbound", "eco-unbound"), ("root", "eco-root"),
             ("tld-test", "eco-tld-test"), ("sld1", "eco-sld1"))
    return lab_guide.State(images=True, prepared=prepared, signed=("mtl",) if prepared else (),
                           containers=tuple(lab_guide.Container(s, n, s, up) for s, n in names), **kw)


def test_lab_map_blinks_the_tier_being_signed():
    from live_lab import live_map
    signing = {"current": "mtl", "pending": ["ecdsa"], "scenarios": [{
        "scenario": "mtl", "done": 4, "total": 6,
        "tiers": {"sld": {"total": 4, "done": 4, "signing": 0}, "tld": {"total": 1, "done": 0, "signing": 1},
                  "root": {"total": 1, "done": 0, "signing": 0}}}]}
    live = live_map.lab(_lab_state(prepared=False), signing=signing)
    assert live["phase"] == "signing"
    assert {r: n["s"] for r, n in live["nodes"].items()} == {
        "client": "todo", "resolver": "todo", "root": "todo", "tld": "working", "leaf": "signed"}
    steps = {s["k"]: s for s in live["steps"]}
    assert steps["sign"]["s"] == "working" and "4 of 6" in steps["sign"]["d"] and "ecdsa" in steps["sign"]["d"]
    assert steps["start"]["s"] == "todo" and steps["query"]["s"] == "todo"


def test_lab_map_start_running_and_restart():
    from live_lab import live_map
    starting = live_map.lab(_lab_state(), phase="starting")
    assert {n["s"] for n in starting["nodes"].values()} == {"working"}
    assert next(s for s in starting["steps"] if s["k"] == "start")["s"] == "working"
    running = live_map.lab(_lab_state(up=True, active="mtl"))
    assert running["phase"] == "running" and {n["s"] for n in running["nodes"].values()} == {"done"}
    assert next(s for s in running["steps"] if s["k"] == "query") == {
        "k": "query", "t": "Query", "s": "ready", "d": "answers with mtl"}
    outdated = live_map.lab(_lab_state(up=True, outdated=True))
    assert outdated["nodes"]["root"]["s"] == "warn" and outdated["nodes"]["client"]["s"] == "done"
    signed = live_map.lab(_lab_state())
    assert signed["nodes"]["leaf"]["s"] == "signed" and signed["nodes"]["resolver"]["s"] == "todo"
    unknown = live_map.lab(_lab_state(docker=False))
    assert {n["s"] for n in unknown["nodes"].values()} == {"unknown"}


@pytest.mark.parametrize("state,running,snap,steps,boxes", [
    ({}, False, None, ["todo"] * 7, {"mtl": "todo", "env": "todo"}),
    ({"state": "running"}, True, {"step": 4, "total": 7, "title": "Sign"},
     ["done"] * 3 + ["working"] + ["todo"] * 3, {"env": "done", "mtl": "working", "analysis": "todo"}),
    ({"state": "running"}, True, {"step": 6, "total": 7, "title": "Statistics"},
     ["done"] * 5 + ["working", "todo"], {"mtl": "done", "artifacts": "done", "analysis": "working"}),
    ({"state": "done"}, False, {"step": 7, "total": 7, "title": "Report"}, ["done"] * 7, {"openssl": "done"}),
    ({"state": "cancelled"}, False, {"step": 4, "total": 7, "title": "Sign"},
     ["done"] * 3 + ["warn"] + ["todo"] * 3, {"liboqs": "warn", "env": "done"}),
    ({"state": "failed"}, False, {"step": 2, "total": 7, "title": "Gate"},
     ["done", "error"] + ["todo"] * 5, {"mtl": "error", "workload": "todo"}),
])
def test_offline_picture_lights_the_runner_steps(state, running, snap, steps, boxes):
    from live_lab import live_map
    live = live_map.offline(state, snap, running=running)
    assert [s["s"] for s in live["steps"]] == steps
    for box, expected in boxes.items():
        assert live["boxes"][box] == expected, box


def test_beacon_is_hidden_and_escaped():
    from streamlit.testing.v1 import AppTest

    def page():
        from live_lab import live_map
        live_map.beacon("topology", {"note": "a \"quoted\" <b>note</b>"})

    at = AppTest.from_function(page).run()
    assert not at.exception
    html = at.markdown[0].value
    assert 'id="co-live-topology"' in html and "hidden" in html
    assert "<b>" not in html and "&quot;" in html
