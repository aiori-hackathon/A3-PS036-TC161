"""Live state for the two operation pictures: the simulated lab map and the offline code path.

Each picture is an HTML page in an iframe that is drawn once. Redrawing it every second would reload it, so the
pictures follow the work through a hidden *beacon* instead: a small element in the page that the polling code
rewrites (inside an ``st.fragment``), and that the picture reads twice a second. Both the beacon and the first
drawing carry the same state dictionary, built here.

States of a box or step: ``todo`` (not reached), ``working`` (blinks), ``done`` (green), ``signed`` (zones ready,
servers not started), ``warn`` (amber), ``error`` (red), ``unknown`` (no Docker answer).
"""

from __future__ import annotations

import html
import json

import streamlit as st

from live_lab import lab_guide

TOPOLOGY = "topology"
OFFLINE = "offline"

_TIER_ROLE = {"sld": "leaf", "tld": "tld", "root": "root"}
_ROLES = ("client", "resolver", "root", "tld", "leaf")


def beacon(name: str, data: dict, where=None) -> None:
    """Write the live state where the picture ``name`` reads it. ``where`` is a container or placeholder."""
    text = html.escape(json.dumps(data, separators=(",", ":")), quote=True)
    (where or st).markdown(
        f'<span class="co-beacon" id="co-live-{name}" data-s="{text}" hidden></span>'
        '<style>[data-testid="stElementContainer"]:has(.co-beacon){display:none}</style>',
        unsafe_allow_html=True)


def to_json(data: dict) -> str:
    """The state as JSON that is safe inside a script element."""
    return json.dumps(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


# ─────────────────────────── simulated lab ───────────────────────────

def lab(s: lab_guide.State, *, signing: dict | None = None, phase: str = "", error: str = "") -> dict:
    """The simulated lab map's state.

    ``signing`` is ``prepare_job.live_state()`` while zones are being signed. ``phase`` is ``starting`` or
    ``stopping`` while the sidebar waits for Docker.
    """
    by_role: dict[str, list] = {r: [] for r in _ROLES}
    for c in s.containers:
        r = ("tld" if c.service.startswith("tld-") else "leaf" if c.service.startswith("sld") else
             "resolver" if c.service == "unbound" else c.service)
        by_role.setdefault(r, []).append(c)
    all_up = bool(s.containers) and all(c.up for c in s.containers)
    some_up = any(c.up for c in s.containers)
    nodes: dict[str, dict] = {}
    current = None
    if signing:
        current = next((x for x in signing.get("scenarios", []) if x["scenario"] == signing.get("current")), None)

    for r in _ROLES:
        cs = by_role.get(r, [])
        up = sum(1 for c in cs if c.up)
        if error or not s.docker:
            nodes[r] = {"s": "unknown", "d": "Status unknown"}
        elif phase == "starting":
            nodes[r] = {"s": "done" if cs and up == len(cs) else "working", "d": "Starting…"}
        elif phase == "stopping":
            nodes[r] = {"s": "working" if up else "todo", "d": "Stopping…" if up else "Stopped"}
        elif current and r in ("root", "tld", "leaf"):
            tier = next(t for t, role in _TIER_ROLE.items() if role == r)
            t = current["tiers"].get(tier) or {"total": 0, "done": 0, "signing": 0}
            if t["total"] and t["done"] == t["total"]:
                nodes[r] = {"s": "signed", "d": f"Signed {t['done']} / {t['total']}"}
            elif t["signing"]:
                nodes[r] = {"s": "working", "d": f"Signing {t['done']} / {t['total']}"}
            else:
                nodes[r] = {"s": "todo", "d": f"Waiting · 0 / {t['total']}" if t["total"] else "Waiting"}
        elif cs and up == len(cs):
            nodes[r] = ({"s": "warn", "d": "Running · restart to load new zones"} if s.outdated and r != "client"
                        else {"s": "done", "d": "Running" if len(cs) == 1 else f"{up} / {len(cs)} running"})
        elif up:
            nodes[r] = {"s": "warn", "d": f"{up} / {len(cs)} running"}
        elif s.prepared and r in ("root", "tld", "leaf"):
            nodes[r] = {"s": "signed", "d": "Zones signed · not started"}
        else:
            nodes[r] = {"s": "todo", "d": "Not running"}

    sign_detail = ""
    if current:
        sign_detail = f"{current['scenario']} · {current['done']} of {current['total']} zones"
        if signing.get("pending"):
            sign_detail += f" · then {', '.join(signing['pending'])}"
    elif s.signed:
        sign_detail = ", ".join(s.signed)
    steps = [
        {"k": "images", "t": "Images", "s": "done" if s.images else "error",
         "d": "ready" if s.images else "build or pull them"},
        {"k": "sign", "t": "Sign zones",
         "s": "working" if (current or s.signing) else "done" if s.prepared else "todo",
         "d": sign_detail or "not signed yet"},
        {"k": "start", "t": "Start servers",
         "s": ("working" if phase in ("starting", "stopping") else "warn" if (s.outdated and all_up) or
               (some_up and not all_up) else "done" if all_up else "todo"),
         "d": ("starting…" if phase == "starting" else "stopping…" if phase == "stopping" else
               "restart to load the new zones" if s.outdated and all_up else
               f"{sum(1 for c in s.containers if c.up)} of {len(s.containers)} up" if s.containers else "nothing to start")},
        {"k": "query", "t": "Query", "s": "ready" if all_up and not phase and not current else "todo",
         "d": f"answers with {s.active}" if all_up and s.active else "after Start"},
    ]
    if error or not s.docker:
        note = f"Status unavailable: {error}" if error else "Docker does not answer, so the state is unknown."
    elif current:
        note = f"Signing {current['scenario']}: leaf zones first, then each TLD with its children's DS records, then the root."
    elif phase == "starting":
        note = "Starting the root, TLD and leaf servers, the resolver and the client…"
    elif phase == "stopping":
        note = "Stopping the lab…"
    elif all_up:
        note = (f"Running. The servers answer with {s.active}." if s.active else "Running.") + (
            " Signed again since Start: restart to load the new zones." if s.outdated else "")
    elif s.prepared:
        note = "Zones are signed. Press Start in the sidebar to launch the servers."
    else:
        note = "Sign the zones (Step 1 in the sidebar), then Start."
    return {"phase": phase or ("signing" if current else "running" if all_up else "idle"),
            "steps": steps, "nodes": nodes, "note": note}


# ─────────────────────────── offline benchmark ───────────────────────────

# Which boxes of the offline picture each of the runner's seven steps uses.
OFFLINE_STEPS = (
    ("env", "Pinned environment", ("env",)),
    ("gate", "Go/no-go gate", ("harness", "mtl")),
    ("zones", "Build zones", ("workload",)),
    ("sign", "Sign + verify", ("workload", "harness", "mtl", "liboqs", "openssl", "artifacts")),
    ("answers", "DNS answers + cache", ("artifacts", "analysis")),
    ("stats", "Statistics", ("analysis",)),
    ("report", "Report", ("artifacts", "analysis")),
)
OFFLINE_BOXES = ("env", "workload", "harness", "mtl", "liboqs", "openssl", "artifacts", "analysis")


def offline(status: dict, snap: dict | None, *, running: bool) -> dict:
    """The offline picture's state from the job status and the runner's step file."""
    state = status.get("state") or ""
    total = len(OFFLINE_STEPS)
    step = int(snap["step"]) if snap else 0
    if running:
        phase = "running"
        step = max(step, 1)
    elif state == "done":
        phase, step = "done", total + 1
    elif state in ("failed", "stopped", "cancelled"):
        phase = "failed" if state == "failed" else "stopped"  # stopped on purpose is not shown as an error
        step = max(step, 1)
    else:
        phase, step = "idle", 0

    def at(i: int) -> str:  # i counts from 1
        if phase == "idle":
            return "todo"
        if i < step:
            return "done"
        if i == step:
            return {"failed": "error", "stopped": "warn"}.get(phase, "working")
        return "todo"

    steps = [{"k": k, "t": t, "s": at(i)} for i, (k, t, _boxes) in enumerate(OFFLINE_STEPS, 1)]
    boxes = {}
    for b in OFFLINE_BOXES:
        uses = [i for i, (_k, _t, bx) in enumerate(OFFLINE_STEPS, 1) if b in bx]
        states = [at(i) for i in uses]
        # green once a step that uses it has finished, blinking again whenever a later step uses it
        boxes[b] = ("error" if "error" in states else "warn" if "warn" in states else
                    "working" if "working" in states else "done" if "done" in states else "todo")
    if phase == "running":
        title = (snap or {}).get("title") or status.get("step") or "starting"
        note = f"Step {step} of {total} · {title}"
    elif phase == "done":
        note = f"Last run finished{(' · ' + status['run_id']) if status.get('run_id') else ''}. Every step completed."
    elif phase in ("failed", "stopped"):
        note = f"The last run {state} at step {step} of {total}."
    else:
        note = "Press Run offline benchmark: each step lights up as the code reaches it."
    return {"phase": phase, "steps": steps, "boxes": boxes, "note": note}
