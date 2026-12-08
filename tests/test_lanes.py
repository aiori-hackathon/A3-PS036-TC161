"""Multiplayer lanes catalogue and PowerDNS auth role (no Docker)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
sys.path.insert(0, str(ROOT / "ecosystem" / "src"))

from live_lab import images, lanes  # noqa: E402
from ecolab import topology  # noqa: E402


def test_presentation_lanes_shipped():
    ids = {l["id"] for l in lanes.list_lane_defs()}
    assert "presentation-draft06" in ids
    assert "presentation-latest" in ids
    assert "powerdns-slh-mtl" in ids
    assert "experimental-mldsa" in ids
    assert "experimental-mldsa-latest" in ids
    assert "powerdns-mldsa" in ids


def test_mldsa_lanes_use_active_draft_algos():
    ver = next(l for l in lanes.list_lane_defs() if l["id"] == "experimental-mldsa")
    assert ver["stack"] == "draft06"
    assert ver.get("auth_backend") == "nsd"
    assert "ml-dsa-mtl" in ver["algorithms"] and "ml-dsa" in ver["algorithms"]
    assert ver.get("status") == "ready"
    lat = next(l for l in lanes.list_lane_defs() if l["id"] == "experimental-mldsa-latest")
    assert lat["stack"] == "latest"
    assert "ml-dsa-mtl" in lat["algorithms"] and "ml-dsa" in lat["algorithms"]
    assert lat.get("status") == "ready"
    pl = next(l for l in lanes.list_lane_defs() if l["id"] == "presentation-latest")
    assert "ml-dsa-mtl" in pl["algorithms"]
    pdns = next(l for l in lanes.list_lane_defs() if l["id"] == "powerdns-mldsa")
    assert pdns["stack"] == "powerdns-draft06"
    assert pdns.get("auth_backend") == "powerdns"
    assert "ml-dsa-mtl" in pdns["algorithms"]
    assert pdns.get("status") == "ready"


def test_scenario_algs_include_mldsa():
    from live_lab import driver

    assert driver.SCENARIO_ALGS["ml-dsa"]["sld"] == "ML_DSA_44"
    assert driver.SCENARIO_ALGS["ml-dsa-mtl"]["sld"] == "ML-DSA-44-MTL-SHAKE-128"


def test_stack_labels_are_panel_friendly():
    from live_lab import driver

    assert driver.stack_label("draft06") == "Condensed MTL"
    assert driver.stack_label("latest") == "Always-full MTL"
    assert driver.stack_label("powerdns-draft06") == "PowerDNS · Condensed MTL"
    assert driver.DEFAULT_STACK == "draft06"  # backend id unchanged
    assert driver.stack_label("unknown-custom") == "unknown-custom"


def test_draft06_lane_points_at_default_stack():
    lane = next(l for l in lanes.list_lane_defs() if l["id"] == "presentation-draft06")
    assert lane["stack"] == "draft06"
    assert lane.get("presentation") is True
    assert lane.get("auth_backend") == "nsd"


def test_powerdns_stack_selects_pdns_auth_role():
    assert images.auth_role("draft06") == "nsd"
    assert images.auth_role("powerdns-draft06") == "pdns"
    roles = images.roles_for("simulated", "powerdns-draft06")
    assert "pdns" in roles and "nsd" not in roles
    assert "unbound" in roles and "tools" in roles
    assert images.roles_for("simulated", "draft06")[:1] == ("nsd",)


def test_topology_auth_backend_reads_stack_env():
    assert topology.auth_backend("draft06") == "nsd"
    assert topology.auth_backend("powerdns-draft06") == "powerdns"


def test_list_lanes_includes_image_fields():
    rows = lanes.list_lanes()
    assert rows
    assert "images_ok" in rows[0] and "missing" in rows[0]


def test_newest_verisign_stack_tells_servers_which_ladders_it_has(monkeypatch):
    from ecolab import config
    from live_lab import driver, plugins

    lab = config.load("configs/smoke-kskzsk.yaml")
    assert lab.cfg["hierarchy"]["key_scheme"] == "ksk-zsk"
    for stack, on in (("ietf127", True), ("latest", False), ("draft06", False)):
        monkeypatch.setenv("ECO_STACK", stack)
        # the older Unbound versions do not know the setting and would refuse to start
        assert ("enable-edns-sigtag-mtl: yes" in topology.unbound_conf(lab, {"trust_anchor": []}, 1232)) is on
    assert not driver.unvalidated_scenarios("ietf127", ["slh-dsa"]) and "ietf127" in plugins.SHIPPED_STACKS
    assert not next(r for r in lanes.list_lanes() if r["stack"] == "ietf127").get("custom")


def test_signer_uses_the_spelling_the_installed_ldns_knows(monkeypatch):
    from ecolab import sign

    for known in ("SLH_DSA_SHA2_128s", "SLH_DSA_PURE_SHA2_128S"):      # liboqs 0.14 and 0.16, whatever the stack is called
        monkeypatch.setattr(sign, "_ldns_algorithms", lambda known=known: frozenset({"ED25519", known}))
        assert sign.ldns_name("SLH-DSA-SHA2-128s") == known
        assert sign.ldns_name("ED25519") == "ED25519"


def test_listing_ladders_is_not_shown_as_asking_for_a_full_signature():
    import dns.edns
    import dns.flags
    import dns.message

    from live_lab import decode

    def packet(sport: int, wire: bytes) -> bytes:
        udp = sport.to_bytes(2, "big") + b"\x005" + (len(wire) + 8).to_bytes(2, "big") + b"\x00\x00" + wire
        return b"\x45" + bytes(8) + b"\x11" + bytes(10) + udp

    q = dns.message.make_query("a.test.", "A", use_edns=0, options=[dns.edns.GenericOption(decode.MTL_FULL, b"")])
    plain = dns.message.make_response(dns.message.make_query("a.test.", "A", use_edns=0))
    echo = dns.message.make_response(q)
    echo.use_edns(0, options=[dns.edns.GenericOption(decode.MTL_FULL, b"")])
    asked = (0.0, packet(40000, q.to_wire()))
    assert not decode._lists_ladders([asked, (0.1, packet(53, plain.to_wire()))])
    assert decode._lists_ladders([asked, (0.1, packet(53, echo.to_wire()))])
    assert decode._describe(q.to_wire())["mtl_full"] and not decode._describe(q.to_wire(), False)["mtl_full"]
