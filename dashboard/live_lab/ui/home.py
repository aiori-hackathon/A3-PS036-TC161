"""Home: what the lab is for, then the pages in the order a newcomer needs them."""

from __future__ import annotations

from html import escape

import streamlit as st

from live_lab import compare_hub, driver, images, minimal, offline_job
from live_lab import suite as suite_mod
from live_lab.ui import dock, hero
from live_lab.ui.common import (
    ROOT, TILES, TRACKS, _brand, _chip, _go, _sidebar_brand, readiness, track_steps,
)

APP_NAME = "CipherOps · MTL DNSSEC Lab"
APP_TAGLINE = ("Quantum-safe signatures make DNS answers too big for one packet. MTL shrinks them, and this lab "
               "measures by how much.")

# The order a newcomer needs them: why, see it work, measure it, the result.
FLOW = ("learn", "simulated", "offline", "compare")

HERO_ANIMATION = True  # dots that form the lab's ideas beside the title; False shows the plain logo and title
CARD_DOCK = True  # tracks and pages as glass cards that react to the pointer; False shows the plain cards

TRACK_TEXT_HEIGHT = 170  # px; title, status chip, purpose and the steps line
TILE_TEXT_HEIGHT = 120


def sidebar_home(h: driver.LabHandle, stt: dict) -> None:
    """Testbed status lives only here on Home; the main page is hero + cards."""
    _sidebar_brand("home")
    r = readiness(stt)
    ok = r["offline_images"] and r["images"]
    rows = (
        (r["offline_images"], "Offline image", images.ref("bench", images.OFFLINE_STACK)),
        (r["images"], "Lab images", driver.stack_label(h.stack)),
        (r["prepared"], "Zones signed", None),
        (r["running"], "Lab running", None),
    )
    body = [
        f'<div class="co-sb-row"><span class="co-sb-dot{" on" if lit else ""}"></span>'
        f'<span class="co-sb-label">{escape(label)}</span>'
        + (f'<span class="co-sb-val">{escape(detail)}</span>' if detail else "")
        + "</div>"
        for lit, label, detail in rows
    ]
    st.sidebar.markdown(
        f'<div class="co-sb-panel"><div class="co-sb-head"><span class="co-sb-h">This node</span>'
        f'{_chip("ready" if ok else "needs images", "ok" if ok else "warn")}</div>'
        f'{"".join(body)}</div>',
        unsafe_allow_html=True,
    )
    if not minimal.enabled():
        st.sidebar.button("Manage images", on_click=_go, args=("setup",), key="sb_home_images",
                          width="stretch")
    if st.sidebar.button("Refresh", width="stretch", key="sb_refresh_home"):
        st.rerun()
    if minimal.mode_allowed("reset"):
        st.sidebar.button("Reset", on_click=_go, args=("reset",), key="open_reset", width="stretch",
                          help=TILES["reset"]["pitch"])


def _tile_chip(mode: str, stt: dict) -> tuple[str, str] | None:
    """(text, kind) for a card's status, or None when the card has no status."""
    if mode == "learn":
        return "Start here", "info"
    r = readiness(stt)
    if mode == "offline":
        if offline_job.is_running():
            return "Running", "info"
        if not r["offline_images"]:
            return "Needs image", "warn"
        n = len(compare_hub.offline_catalogue(ROOT / "results"))
        return (f"{n} run(s)", "info") if n else ("Ready", "ok")
    if mode == "simulated":
        if suite_mod.running_suite():
            return "Running", "info"
        if not r["images"]:
            return "Needs images", "warn"
        return ("Lab up", "ok") if r["running"] else ("Ready", "ok")
    if mode == "compare":
        has = bool(compare_hub.offline_catalogue(ROOT / "results")) or any(s["complete"] for s in suite_mod.list_suites())
        return ("Has data", "info") if has else ("No data", "idle")
    return None


def _chip_html(mode: str, stt: dict) -> str:
    chip = _tile_chip(mode, stt)
    return _chip(*chip) if chip else ""


def _steps_line(track: str) -> str:
    """Numbered path as small badges, so the step order matches the buttons instead of circled digits."""
    bits = []
    for i, (_key, label) in enumerate(track_steps(track), 1):
        bits.append(f'<span class="co-step"><span class="co-n">{i}</span>{label}</span>')
    joined = '<span class="co-arr">→</span>'.join(bits)
    return f'<div class="co-steps">{joined}</div>'


def _step_names(mode: str) -> list[str]:
    return [label for _key, label in track_steps(mode)] if mode in TRACKS else []


def _track_card(mode: str, stt: dict) -> None:
    tile = TILES[mode]
    with st.container(border=True):
        with st.container(height=TRACK_TEXT_HEIGHT, border=False):
            st.markdown(f"### {tile['icon']} {tile['title']}  {_chip_html(mode, stt)}", unsafe_allow_html=True)
            st.caption(tile["pitch"])
            if mode in TRACKS:
                st.markdown(_steps_line(mode), unsafe_allow_html=True)
        st.button(f"{tile['cta']} →", key=f"open_{mode}", on_click=_go, args=(mode,), type="primary",
                  width="stretch")


def _tile_card(mode: str, stt: dict) -> None:
    tile = TILES[mode]
    with st.container(border=True):
        with st.container(height=TILE_TEXT_HEIGHT, border=False):
            st.markdown(f"#### {tile['icon']} {tile['title']}  {_chip_html(mode, stt)}", unsafe_allow_html=True)
            st.caption(tile["pitch"])
        st.button(f"{tile['cta']} →", key=f"open_{mode}", on_click=_go, args=(mode,), type="primary",
                  width="stretch")


def _header() -> None:
    title = (f'<div class="co-hero"><h1 style="text-wrap:balance">{APP_NAME}</h1>'
             f'<p class="co-sub">{APP_TAGLINE}</p></div>')
    if HERO_ANIMATION and hero.available():
        title_col, art_col = st.columns([1.7, 1], vertical_alignment="center")
        title_col.markdown(title, unsafe_allow_html=True)
        with art_col:
            hero.render()
        return
    _symbol, full = _brand()
    if full is not None:
        logo_col, title_col = st.columns([1, 4], vertical_alignment="center")
        logo_col.image(full, width=160)
    else:
        title_col = st.container()
    title_col.markdown(title, unsafe_allow_html=True)


def _dock(stt: dict, flow: list[str], adopt: bool) -> None:
    help_on = bool(st.session_state.get("show_help", True))
    dock.styles()
    with st.container(key="co_ring"):
        for i in range(0, len(flow), 2):
            for col, mode in zip(st.columns(2), flow[i:i + 2]):
                tile = TILES[mode]
                with col:
                    dock.feature(mode, tile["title"], _tile_chip(mode, stt),
                                 tile["pitch"] if help_on else None, _step_names(mode), _go, (mode,))
        if adopt:  # the styles place it over the point where the four cards meet
            dock.circle("adopt", TILES["adopt"]["title"], _go, ("adopt",))


def home_page(h: driver.LabHandle, stt: dict) -> None:
    _header()
    if stt.get("error"):
        st.error(f"Could not read lab status: {stt['error']}")

    flow = [m for m in FLOW if minimal.mode_allowed(m)]
    adopt = minimal.mode_allowed("adopt")
    if CARD_DOCK:
        _dock(stt, flow, adopt)
        return
    for i in range(0, len(flow), 2):
        for col, mode in zip(st.columns(2), flow[i:i + 2]):
            with col:
                _track_card(mode, stt)
    if adopt:
        _tile_card("adopt", stt)
