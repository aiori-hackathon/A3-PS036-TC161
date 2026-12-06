"""State and page helpers shared by several tiles. Tile modules import this; it never imports a tile."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import streamlit as st

from live_lab import driver, images, lab_guide, minimal
from live_lab import glossary as gl

ROOT = Path(__file__).resolve().parents[3]
ECO_DIR = ROOT / "ecosystem"
SUITES_DIR = ECO_DIR / "results" / "suites"

LEVEL_ICON = {"info": "ℹ️", "ok": "✅", "warn": "⚠️", "err": "❌", "step": "▶️"}
ACTIVITY_CAP = 500

NAV_MODES = ("home", "offline", "simulated", "compare", "learn", "adopt", "setup", "reset")

# What a person wants to do comes first: the two ways of benchmarking are tracks, each a short numbered path.
# The node's images are a prerequisite shown on top of each track, not a step; "setup" is the Node images page for both.
TRACKS = {
    "offline": {
        "steps": (("run", "Run"), ("results", "Results")),
        "default": "run",
    },
    "simulated": {
        # Live lab = Prepare + Query as one hands-on path; Benchmark runs independently.
        "steps": (("live", "Live lab"), ("benchmark", "Benchmark")),
        "default": "live",
    },
}
# Old tile names (bookmarks, links) land on the matching step of a track.
LEGACY_TILES = {"lab": ("simulated", "live"), "live": ("simulated", "live"),
                "benchmark": ("simulated", "benchmark")}
# Old Simulated step names (Prepare / Query) → Live lab.
_SIMULATED_STEP_ALIASES = {"prepare": "live", "query": "live", "images": "live"}

TILES = {
    "offline": {
        "icon": "⏱️",
        "title": "Offline benchmark",
        "pitch": "Time signing and verification for every algorithm on one dedicated CPU core, with no network.",
        "cta": "Open",
    },
    "simulated": {
        "icon": "🧪",
        "title": "Simulated lab",
        "pitch": "Run real DNS servers from root to leaf and watch signed answers travel.",
        "cta": "Open",
    },
    "compare": {
        "icon": "⚖️",
        "title": "Compare",
        "pitch": "See what MTL saves, algorithm by algorithm and run by run.",
        "cta": "Open",
    },
    "learn": {
        "icon": "📖",
        "title": "Learn",
        "pitch": "Why quantum-safe signatures strain DNS and how MTL helps, in short animations.",
        "cta": "Open",
    },
    "adopt": {
        "icon": "🔌",
        "title": "Adoption",
        "pitch": "Pick a ready-made MTL setup, on Verisign's DNS servers or PowerDNS, and run it yourself.",
        "cta": "Open",
    },
    "setup": {
        "icon": "📦",
        "title": "Node images",
        "pitch": "The pinned images this node runs: build or pull, then verify.",
        "cta": "Manage",
    },
    "reset": {
        "icon": "🧹",
        "title": "Reset",
        "pitch": "Clear saved runs, zones and captures.",
        "cta": "Open",
    },
}


@st.cache_resource(show_spinner=False)
def _brand():
    """(symbol, full logo) from the team logo, with its black backdrop made transparent.

    Returns (None, None) if the logo file is missing so the app still runs without it.
    """
    try:
        import numpy as np
        from PIL import Image

        src = ROOT / "docs" / "media" / "cipherops-logo-dark.png"
        rgb = np.asarray(Image.open(src).convert("RGB")).astype(float)
        alpha = np.clip((rgb.max(axis=2) - 12) * (255 / 70), 0, 255)
        full = Image.fromarray(np.dstack([rgb, alpha]).astype("uint8"), "RGBA")

        def _crop(img, rows=None, pad=6):
            a = np.asarray(img)[..., 3]
            if rows is not None:
                a = a[:rows]
            ys, xs = np.where(a > 60)
            return img.crop((max(xs.min() - pad, 0), max(ys.min() - pad, 0),
                             xs.max() + pad, ys.max() + pad))

        return _crop(full, rows=605), _crop(full)
    except Exception:  # noqa: BLE001
        return None, None


def _chip(text: str, kind: str = "idle") -> str:
    return f'<span class="co-chip co-{kind}">{text}</span>'


def box(name: str):
    """A bordered card in the same style as Home's; ``name`` must be unique on the page."""
    return st.container(border=True, key=f"co_box_{name}")


def _hint(text: str) -> None:
    """Sidebar explanation. Shown while Help text is on, which is the default."""
    if st.session_state.get("show_help"):
        st.sidebar.caption(text)


_PCAP_KEYS = ("last_pcap", "last_dropped", "last_story", "last_wire", "last_seq_steps",
              "last_seq_pcap")


# ─────────────────────────── settings that survive tile switches ───────────────────────────
# Streamlit drops a widget's state as soon as the widget stops being drawn. Each tile draws a
# different sidebar, so values live in st.session_state["cfg"] and widgets are re-seeded from it.

def _store() -> dict:
    return st.session_state.setdefault("cfg", {})


def _bootstrap_cfg_from_disk() -> None:
    """Browser refresh wipes session_state; restore stack/zone from disk so pcaps do not 'vanish'."""
    if st.session_state.get("_cfg_bootstrapped"):
        return
    st.session_state._cfg_bootstrapped = True
    inferred = driver.infer_ui_from_disk()
    if not inferred:
        return
    for key in ("stack", "zone_size", "scenarios", "key_scheme"):
        if key in inferred and key not in _store():
            set_cfg(key, inferred[key])


def cfg(name: str, default=None):
    return _store().get(name, default)


def set_cfg(name: str, value) -> None:
    """Change a setting from code. Its widget is forgotten, not set: sb() then seeds it in the run that draws it, which is
    the only way the browser takes the new value. Set earlier, the browser keeps its old choice and sends that back."""
    _store()[name] = value
    st.session_state.pop(f"w_{name}", None)


def sb(fn, name: str, default, *args, options=None, **kw):
    """Draw a sidebar widget whose value persists in cfg[name] across tiles."""
    ss = st.session_state
    wk = f"w_{name}"
    if wk not in ss:
        ss[wk] = cfg(name, default)
    if options is not None:
        opts = list(options)
        if isinstance(ss[wk], list):
            ss[wk] = [v for v in ss[wk] if v in opts]
        elif ss[wk] not in opts:
            ss[wk] = default if default in opts else (opts[0] if opts else None)
        val = fn(*args, opts, key=wk, **kw) if args else fn(opts, key=wk, **kw)
    else:
        val = fn(*args, key=wk, **kw)
    _store()[name] = val
    return val


# ─────────────────────────── shared state helpers ───────────────────────────

def _handle() -> driver.LabHandle:
    if "lab_handle" not in st.session_state:
        st.session_state.lab_handle = driver.LabHandle()
    return st.session_state.lab_handle


def activity(
    level: str, title: str, detail: str = "", *,
    phase: str = "ui", source: str = "ui", h: driver.LabHandle | None = None,
    tech: bool = False,
) -> None:
    entry = {
        "t": datetime.now().strftime("%H:%M:%S"),
        "level": level, "title": title, "detail": (detail or "").strip(),
        "phase": phase, "source": source, "tech": bool(tech),
    }
    log = st.session_state.setdefault("activity", [])
    log.insert(0, entry)
    st.session_state.activity = log[:ACTIVITY_CAP]
    handle = h or st.session_state.get("lab_handle")
    if handle is not None:
        try:
            line = f"{entry['t']} [{source}/{phase}] {level.upper()} {title}"
            if entry["detail"]:
                line += f" | {entry['detail'][:2000]}"
            driver.append_activity_file(handle, line)
        except Exception:  # noqa: BLE001
            pass


def _log_chunks(text: str, *, phase: str, source: str, title: str) -> None:
    """Keep raw Docker/tool output for debugging; hidden from the simple Activity view."""
    chunks = driver.chunk_log(text)
    for i, ch in enumerate(chunks, 1):
        suffix = f" ({i}/{len(chunks)})" if len(chunks) > 1 else ""
        activity("info", f"{title}{suffix}", f"```\n{ch}\n```", phase=phase, source=source, tech=True)


def prepare_metrics_visible(h: driver.LabHandle) -> bool:
    if "show_prepare_metrics" in st.session_state:
        return bool(st.session_state.show_prepare_metrics)
    return bool(driver.load_session(h).get("show_prepare_metrics", False))


def _status(h: driver.LabHandle) -> dict:
    try:
        return driver.status(h)
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:300], "docker_problem": driver.docker_problem(), "images": {}, "containers": {}, "prepared": False, "active": None}


def images_ready(stt: dict, mode: str) -> bool:
    """True when every image ``mode`` needs is on this node and matches the stack profile (read by lab.status)."""
    rows = [row for row in stt.get("image_rows") or [] if row["role"] in images.MODES[mode]]
    return bool(rows) and all(row["state"] == "ok" for row in rows)


def readiness(stt: dict) -> dict:
    containers = stt.get("containers") or {}
    r = {
        "images": images_ready(stt, "simulated"),
        "offline_images": images_ready(stt, "offline"),
        "prepared": bool(stt.get("prepared")),
        "running": any(containers.values()),
        "other_running": list(stt.get("other_running") or []),
        "active": stt.get("active"),
    }
    r["ready"] = r["images"] and r["prepared"] and r["running"]
    r["count"] = sum(1 for k in ("images", "prepared", "running") if r[k])
    return r


def _scenario_list(h: driver.LabHandle) -> list[str]:
    """Scenarios chosen in the Prepare step (and present on disk after signing), not only the active one."""
    chosen = [str(s) for s in (cfg("scenarios") or [])]
    on_disk: list[str] = []
    zones = h.work / "zones"
    if zones.is_dir():
        on_disk = sorted(
            p.name for p in zones.iterdir()
            if p.is_dir() and (p / "manifest.json").is_file()
        )
    if on_disk:
        ordered = [s for s in chosen if s in on_disk]
        return ordered + [s for s in on_disk if s not in ordered]
    return chosen


def lab_state(h: driver.LabHandle, stt: dict) -> lab_guide.State:
    """What the Live lab is doing now, as the Overview and Chitti tell it."""
    return lab_guide.read(h, stt, images=images_ready(stt, "simulated"), ticked=[str(s) for s in (cfg("scenarios") or [])],
                          shape=_shape()[0], visitor=minimal.enabled())


def track_steps(track: str) -> tuple:
    """The (key, label) steps of a track that may be shown (fewer in minimal mode)."""
    return minimal.steps(track, TRACKS[track]["steps"])


def track_default(track: str) -> str:
    keys = [key for key, _label in track_steps(track)]
    default = TRACKS[track]["default"]
    return default if default in keys else keys[0]


def resolve_tile(tile: str, step: str | None = None) -> tuple[str, str | None]:
    """Map a tile name (possibly an old one such as ``live``) and an optional step to ``(mode, step)``.

    In minimal mode a page or step a visitor may not open resolves to Home or to the track's first allowed step,
    whether it comes from a link, a bookmark or a button."""
    if tile in LEGACY_TILES:
        track, legacy_step = LEGACY_TILES[tile]
        tile, step = track, step if _is_step(track, step) else legacy_step
    if tile == "simulated" and step in _SIMULATED_STEP_ALIASES:
        step = _SIMULATED_STEP_ALIASES[step]
    if tile not in NAV_MODES or not minimal.mode_allowed(tile):
        return "home", None
    if tile in TRACKS:
        return tile, step if _is_step(tile, step) else track_default(tile)
    return tile, None


def _is_step(track: str, step: str | None) -> bool:
    return any(step == key for key, _label in track_steps(track))


def step_key(track: str) -> str:
    return f"step_{track}"


def current_step(track: str) -> str:
    """The step of ``track`` being shown. Sidebars read it before the page draws the step bar."""
    value = st.session_state.get(step_key(track))
    if not _is_step(track, value):
        value = track_default(track)
        st.session_state[step_key(track)] = value
    return value


def step_bar(track: str, done: dict[str, bool]) -> str:
    """Draw the numbered steps of a track (a tick marks a finished step) and return the chosen one."""
    labels = {key: (f"{label} ✓" if done.get(key) else label) for key, label in track_steps(track)}
    current_step(track)  # make sure the stored value is valid before the widget uses it
    return st.radio("Step", list(labels), key=step_key(track), horizontal=True, format_func=labels.get,
                    label_visibility="collapsed")


_PANEL_KEY = "live_lab_focus"           # Live lab's open panel: prepare or query
_URL_NAMES = ("tile", "step", "panel")


def _default_panel() -> str:
    return "query" if minimal.enabled() else "prepare"


def _place() -> tuple:
    """(mode, step, panel) of what is open now. Each place has its own address, so the browser's Back button works."""
    mode = st.session_state.nav
    step = current_step(mode) if mode in TRACKS else None
    panel = st.session_state.get(_PANEL_KEY, _default_panel()) if (mode, step) == ("simulated", "live") else None
    return mode, step, panel


def _url() -> dict[str, str]:
    return {name: st.query_params[name] for name in _URL_NAMES if name in st.query_params}


def _place_of(url: dict[str, str]) -> tuple:
    mode, step = resolve_tile(url.get("tile", "home"), url.get("step"))
    panel = None
    if (mode, step) == ("simulated", "live"):
        panel = url.get("panel") if url.get("panel") in ("prepare", "query") else _default_panel()
    return mode, step, panel


def _write_url() -> None:
    """Put the open place in the address bar, in one go: every separate change would be a stop for the Back button."""
    mode, step, panel = _place()
    url = {} if mode == "home" else {"tile": mode}
    if step:
        url["step"] = step
    if panel and panel != _default_panel():
        url["panel"] = panel
    if url != _url():
        others = {k: st.query_params.get_all(k) for k in st.query_params if k not in _URL_NAMES}
        st.query_params.from_dict({**others, **url})
    st.session_state.nav_url = url


def _open(place: tuple) -> None:
    mode, step, panel = place
    st.session_state.nav = mode
    if step:
        st.session_state[step_key(mode)] = step
    if panel:
        st.session_state[_PANEL_KEY] = panel


def _go(mode: str, step: str | None = None) -> None:
    _open((*resolve_tile(mode, step), None))
    _write_url()


def _init_nav() -> None:
    """Open what the address says on the first visit and after the browser's Back or Forward; otherwise keep the address in
    step with what was clicked on the page."""
    url = _url()
    if "nav" not in st.session_state:
        _open(_place_of(url))
        st.session_state.nav_url = url
        if minimal.enabled() and (url.get("tile", "home"), url.get("step")) != _place()[:2]:
            _write_url()  # the address bar shows the page actually opened, not a refused one
    elif url != st.session_state.get("nav_url", url):
        _open(_place_of(url))
        st.session_state.nav_url = url
    elif _place() != _place_of(url):
        _write_url()


PROFILE_FIELDS = (
    ("client_ms", "Client link (ms)"), ("root_ms", "To root (ms)"), ("tld_ms", "To TLD (ms)"),
    ("sld_ms", "To leaf (ms)"), ("loss_pct", "Loss (%)"),
)
EDITABLE_PROFILES = ("wan", "lossy")  # lan stays the zero-delay baseline


def _custom_inputs() -> dict:
    return {
        "tlds": cfg("custom_tlds", "test"),
        "sld_count": int(cfg("custom_sld_count", 4)),
        "sizes": cfg("custom_sizes", "25, 50"),
        "servers": int(cfg("custom_servers", 1)),
        "seed": int(cfg("custom_seed", driver.DEFAULT_SEED)),
    }


def _shape() -> tuple[dict | None, list[str], list[str]]:
    """Zone shape for the current Setup choice, plus validation errors and warnings."""
    return driver.shape_for(cfg("zone_size", "small"), _custom_inputs())


def _workload() -> dict:
    d = driver.WORKLOAD_DEFAULTS
    return {
        "nx_fraction": int(cfg("nx_pct", round(d["nx_fraction"] * 100))) / 100,
        "zone_zipf_s": float(cfg("zone_zipf", d["zone_zipf_s"])),
        "name_zipf_s": float(cfg("name_zipf", d["name_zipf_s"])),
        "timeout_s": float(cfg("timeout_s", d["timeout_s"])),
    }


def _profiles() -> dict:
    out = {}
    for p in EDITABLE_PROFILES:
        base = driver.PROFILE_DEFAULTS[p]
        out[p] = {f: cfg(f"{p}_{f}", base[f]) for f, _ in PROFILE_FIELDS}
    return out


def _workload_is_default() -> bool:
    d = driver.WORKLOAD_DEFAULTS
    w = _workload()
    if (w["nx_fraction"], w["zone_zipf_s"], w["name_zipf_s"], w["timeout_s"]) != (
            d["nx_fraction"], d["zone_zipf_s"], d["name_zipf_s"], d["timeout_s"]):
        return False
    return all(float(v) == float(driver.PROFILE_DEFAULTS[p][f])
               for p, vals in _profiles().items() for f, v in vals.items())


def _restore_workload() -> None:
    keys = ["nx_pct", "zone_zipf", "name_zipf", "timeout_s"] + [
        f"{p}_{f}" for p in EDITABLE_PROFILES for f, _ in PROFILE_FIELDS]
    for k in keys:
        _store().pop(k, None)
        st.session_state.pop(f"w_{k}", None)


def _apply_ui_config(h: driver.LabHandle) -> str | None:
    """Write configs/_dashboard.yaml from the stored settings and point the handle at it.

    In minimal mode nothing is written: the handle follows the lab the team last set up on this node."""
    if minimal.enabled():
        if not (driver.ECO / driver.DASHBOARD_CONFIG).is_file():
            return "No lab has been set up on this node yet."
        h.config = driver.DASHBOARD_CONFIG
        h.stack = driver.load_ui_prefs().get("stack") or cfg("stack", driver.DEFAULT_STACK)
        st.session_state.lab_handle = h
        return None
    sc = list(cfg("scenarios") or ["ecdsa", "slh-dsa", "mtl"])
    if not sc:
        return "Select at least one algorithm in the Prepare step."
    zone = cfg("zone_size", "small")
    shape, errors, _warnings = _shape()
    st.session_state.shape_errors = errors
    if errors or shape is None:
        return "Fix the custom zone numbers in the Prepare step: " + " ".join(errors)
    if cfg("_zone_prev") != zone:
        # New zone size → queries-per-trial follows that size's default until the user edits it.
        _store()["n_queries"] = int(shape["n_queries_default"])
        _store()["_zone_prev"] = zone
        st.session_state.pop("w_n_queries", None)
    nq = int(cfg("n_queries", shape["n_queries_default"]))
    try:
        path = driver.write_ui_config(
            zone_size=zone,
            scenarios=sc,
            n_queries=nq,
            trials=int(cfg("trials", 1)),
            network_run=list(cfg("networks") or ["lan"]),
            udp_limits=[int(cfg("udp", 1232))],
            custom=_custom_inputs(),
            workload=_workload(),
            profiles=_profiles(),
            key_scheme=str(cfg("key_scheme", "csk")),
        )
    except Exception as e:  # noqa: BLE001
        return str(e)[:400]
    h.config = path
    h.stack = cfg("stack", "draft06")
    st.session_state.lab_handle = h
    # Survive browser refresh: session_state alone is not enough for stack/zone.
    driver.save_ui_prefs({
        "stack": h.stack,
        "zone_size": zone,
        "scenarios": sc,
        "key_scheme": str(cfg("key_scheme", "csk")),
        "lab": h.lab,
        "tag": h.tag,
        "saved_at": datetime.now().isoformat(timespec="seconds"),
    })
    return None


# The dashboard is laid out for a 1536 x 864 window (a laptop at 125% scaling). A larger window shows the same layout
# enlarged as one picture: sidebar, text, cards and the gaps between them grow together, limited by the height so nothing
# has to scroll. Smaller windows keep the normal responsive layout.
# The zoom is put on the app (#root), never on the whole page: dropdown menus, popovers and tooltips live outside the app
# and are placed in screen pixels, so under a page-wide zoom they opened in the wrong place or off the screen, and the
# dropdowns looked dead. Only their contents are enlarged, which keeps them where they are placed. The scrolling area is
# sized in screen heights, which the zoom would enlarge too: it is divided back, or its lower part would be out of reach.
_FIT_SCRIPT = """<script>
(function () {
  const doc = window.parent.document;
  const frame = window.frameElement, slot = frame && frame.closest("[data-testid='stElementContainer']");
  if (slot) Object.assign(slot.style, { position: "absolute", height: "0", overflow: "hidden" });
  if (doc.getElementById("co-fit3")) return;
  // Installed into the page itself: this frame is replaced when Streamlit redraws, the page is not.
  const s = doc.createElement("script");
  s.id = "co-fit3";
  // It also looks every second, because a window moved to another screen does not always report a resize.
  // A tab still running an earlier version is overridden: its zoom is cancelled and its rules emptied.
  // The help mark of a checkbox or switch sits inside its label, and the switch flips on a press anywhere in the label:
  // presses and clicks on the help mark are kept from it, and the help still opens on hover.
  s.textContent = "(function(){var W=1536,H=864,o=document.getElementById('co-fit-css'),o2=document.getElementById('co-fit2-css'),"
    + "c=document.createElement('style');c.id='co-fit3-css';if(o)o.textContent='';if(o2){o2.id='';o2.textContent='';}"
    + "['pointerdown','pointerup','mousedown','mouseup','touchstart','touchend','click'].forEach(function(n){"
    + "document.addEventListener(n,function(e){var t=e.target;if(t&&t.closest&&t.closest('label [data-testid=stTooltipIcon]')){"
    + "e.stopPropagation();if(n==='click')e.preventDefault();}},true);});"
    + "document.head.appendChild(c);"
    + "var F='body>:not(#root):not(#co-robot-root) [style*=fixed][style*=translate]>*';"
    + "function fit(){var z=Math.min(innerWidth/W,innerHeight/H),v=z>1.01?String(Math.round(z*1000)/1000):'';"
    + "if(c.dataset.z===v)return;c.dataset.z=v;c.textContent='html{zoom:normal !important}'+(v?'#root,#co-robot-root,'+F"
    + "+'{zoom:'+v+'}[data-testid=stSelectboxVirtualDropdown]>*{width:calc(var(--trigger-width) / '+v+') !important}'"
    + "+'[data-testid=stMain]{height:calc(100dvh / '+v+') !important;max-height:calc(100dvh / '+v+') !important}':'');}"
    + "addEventListener('resize',fit);setInterval(fit,1000);fit();})();";
  doc.head.appendChild(s);
})();
</script>"""


def fit_to_screen() -> None:
    """Enlarge the whole page on large screens so it looks like the reference window (see ``_FIT_SCRIPT``)."""
    _embed_html(_FIT_SCRIPT, height=1)


def _embed_html(html: str, height: int | str = "content") -> None:
    """Show a self-contained HTML page in an iframe (``st.iframe`` on current Streamlit)."""
    if hasattr(st, "iframe"):
        st.iframe(html, height=height)
    else:  # older Streamlit: needs a fixed height
        import streamlit.components.v1 as components
        components.html(html, height=int(height) if isinstance(height, int) else 780)


# ─────────────────────────── page chrome ───────────────────────────

def _lab_strip(h: driver.LabHandle, stt: dict, *, mode: str = "setup") -> None:
    r = readiness(stt)
    sc = _scenario_list(h)
    if mode == "simulated" and current_step("simulated") == "live" and r["active"]:
        scen_chip = _chip(f"Active · {r['active']}", "info")
    elif sc:
        label = "Algorithm" if len(sc) == 1 else "Algorithms"
        scen_chip = _chip(f"{label} · {', '.join(sc)}", "info")
    elif r["active"]:
        scen_chip = _chip(f"Algorithm · {r['active']}", "info")
    else:
        scen_chip = ""
    if r["running"]:
        run_chip = _chip("Lab running", "ok")
    elif r.get("other_running"):
        run_chip = _chip("Another lab is running", "warn")
    else:
        run_chip = _chip("Lab stopped", "idle")
    chips = [
        run_chip,
        _chip("Zones signed", "ok") if r["prepared"] else _chip("Zones not signed", "warn"),
        scen_chip,
        _chip(f"Zone · {cfg('zone_size', 'small')}", "idle"),
    ]
    st.markdown(f'<div class="co-strip">{" ".join(c for c in chips if c)}</div>', unsafe_allow_html=True)


def _page_header(mode: str, h: driver.LabHandle, stt: dict) -> None:
    tile = TILES[mode]
    st.markdown(f"## {tile['icon']} {tile['title']}")
    if mode not in TRACKS:  # a track's card on Home already says what it is
        st.caption(tile["pitch"])
    if mode in ("simulated", "reset"):
        _lab_strip(h, stt, mode=mode)


def _go_prepare() -> None:
    """Open Live lab on its Prepare panel; the panel is remembered, so going to the step alone can leave Query open."""
    st.session_state["live_lab_focus"] = "prepare"
    _go("simulated", "live")


def _gate(stt: dict, what: str) -> bool:
    """True when the lab is ready; otherwise explain what is missing and offer a way to fix it."""
    r = readiness(stt)
    if r["ready"]:
        return True
    missing = [name for name, ok in (("images", r["images"]), ("signed zones", r["prepared"]),
                                     ("running containers", r["running"])) if not ok]
    st.warning(f"{what} needs a ready lab. Missing: {', '.join(missing)}.")
    if minimal.enabled():
        st.caption("The team's lab is not running on this node right now. The saved results under Results, the "
                   "Benchmark step and Compare are still available.")
        return False
    if not r["images"]:
        st.caption("Get the lab images in the panel at the top of the page.")
    else:
        st.button("Go to Prepare and start the lab", on_click=_go_prepare, key=f"gate_{what}", type="primary")
    return False


# ─────────────────────────── sidebars ───────────────────────────

# Set by app.main to the About + fullscreen iframe; kept here so every page's brand can show it
# without importing the Streamlit entry module (which is often ``__main__``).
chrome_bar = None


def _sidebar_brand(mode: str) -> None:
    st.sidebar.markdown(
        '<div class="co-sb-brand"><div class="co-sb-name">CipherOps</div>'
        '<div class="co-sb-tag">MTL DNSSEC Lab</div></div>',
        unsafe_allow_html=True,
    )
    if mode != "home":
        st.sidebar.button("← Home", on_click=_go, args=("home",), key="sb_home", width="stretch")
    st.sidebar.toggle("Help text", value=True, key="show_help",
                      help="Show the explanations next to each control.")
    from live_lab import bot  # noqa: PLC0415  (only for the switch below)
    if bot.enabled():
        st.sidebar.toggle("Chitti speaks up", value=True, key="co_bot_speaks",
                          help="When off, Chitti stays quiet until you click it. It still answers your questions.")
    if chrome_bar is not None:
        chrome_bar()  # optional; About + maximize normally live in the header band
    st.sidebar.markdown("---")


def _step_label(n: int, title: str, state: str) -> str:
    mark = {"done": "🟢", "partial": "🟡"}.get(state, "⚪")
    return f"{mark}  **Step {n}** · {title}"


def _warn_unvalidated(stack: str, scenarios) -> None:
    bad = driver.unvalidated_scenarios(stack, scenarios)
    if bad:
        st.sidebar.warning(
            f"On **{driver.stack_label(stack)}**, {', '.join(bad)} is not validated by the resolver "
            f"(SERVFAIL), so it cannot be compared with MTL here. "
            f"Use **{driver.stack_label('draft06')}** for the MTL vs non-MTL comparison, or untick it.")


def load_strip(load: dict | None, work: str, cpu_model: str = "") -> None:
    """One row: host CPU and memory, then the CPU and memory of the part being measured (``bench`` or ``resolver``).

    Draws nothing for a run that did not record them."""
    if not load:
        return
    cores = f"{load['host_cpus']} cores" if load.get("host_cpus") else ""
    where = " · ".join(x for x in (cpu_model if cpu_model not in ("—", "unavailable") else "", cores) if x)
    st.markdown("**Host load during the measurement**" + (f" · {where}" if where else ""))
    gib = 1024 ** 3
    mem = load.get("work_mem_peak")
    quiet = {"delta_color": "off", "delta_arrow": "off"}
    m = st.columns(4)
    m[0].metric(gl.label("host_cpu"), f"{load['host_cpu_mean']:.0f}%", f"peak {load['host_cpu_peak']:.0f}%",
                help=gl.tip("host_cpu"), **quiet)
    m[1].metric(gl.label("host_memory"), f"{load['host_mem_peak'] / gib:.1f} GiB",
                f"of {load['host_mem_total'] / gib:.1f} GiB", help=gl.tip("host_memory"), **quiet)
    m[2].metric(gl.label(f"{work}_cpu"), f"{load['work_cpu_mean']:.0f}%", f"peak {load['work_cpu_peak']:.0f}%",
                help=gl.tip(f"{work}_cpu"), **quiet)
    m[3].metric(gl.label(f"{work}_memory"), "—" if mem is None else f"{mem / 1024 ** 2:.0f} MiB", "peak",
                help=gl.tip(f"{work}_memory"), **quiet)
