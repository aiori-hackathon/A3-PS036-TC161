"""Read-only topology depiction, using the Overview's existing status snapshot."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from live_lab import driver, lab_guide


def render(h: driver.LabHandle, state: lab_guide.State, *, error: str = "", live: dict | None = None,
           beacon: str = "") -> str:
    """The page, with the container snapshot and, for the live picture, its state and the beacon id to follow."""
    services = {}
    if h.compose.is_file():
        services = yaml.safe_load(h.compose.read_text(encoding="utf-8"))["services"]
    containers = []
    for container in state.containers:
        service = services.get(container.service, {})
        networks = service.get("networks", {})
        ip = next((network["ipv4_address"] for network in networks.values()
                   if isinstance(network, dict) and network.get("ipv4_address")), "")
        role = ("tld" if container.service.startswith("tld-") else
                "leaf" if container.service.startswith("sld") else
                "resolver" if container.service == "unbound" else container.service)
        status = ("Unknown" if error or not state.docker else
                  "Restart required" if container.up and state.outdated else
                  "Running" if container.up else "Not running")
        containers.append({
            "role": role, "name": container.name, "ip": ip,
            "image": service.get("image", ""), "status": status,
        })
    payload = {
        "embedded": True, "containers": containers, "active": state.active,
        "other": list(state.other), "error": error,
        "live": live, "beacon": beacon,
    }
    # The JSON sits inside a script element; configuration must not be able to close it.
    data = json.dumps(payload).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    template = Path(__file__).with_name("assets") / "topology_preview.html"
    return template.read_text(encoding="utf-8").replace(
        '<script id="lab-state" type="application/json">{}</script>',
        f'<script id="lab-state" type="application/json">{data}</script>',
    )
