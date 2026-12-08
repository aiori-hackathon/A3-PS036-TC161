"""Chitti the doctor: the right problem for real messages and lab states, guesses marked as guesses, and an honest 'I don't know'."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))

doctor = pytest.importorskip("live_lab.doctor")
guide = pytest.importorskip("live_lab.lab_guide")
bot = pytest.importorskip("live_lab.bot")


def _lab(down=(), **changes):
    services = ("root", "tld-test", "sld1", "unbound", "client")
    state = {"images": True, "prepared": True, "signed": ("slh-dsa", "mtl"), "active": "slh-dsa",
             "containers": tuple(guide.Container(s, f"eco-{s}", guide.role(s), s not in down) for s in services)}
    return guide.State(**{**state, **changes})


ALL = ("root", "tld-test", "sld1", "unbound", "client")
DOWN = _lab(down=ALL)


@pytest.mark.parametrize("message,key", [
    ("error during connect: Get \"http://%2F%2F.%2Fpipe%2FdockerDesktopLinuxEngine/v1.47/containers/json\": open "
     "//./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.", "docker_off"),
    ("Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?", "docker_off"),
    ("permission denied while trying to connect to the Docker daemon socket at unix:///var/run/docker.sock", "docker_rights"),
    ("write /var/lib/docker/tmp/x: no space left on device", "disk_full"),
    ("failed to create network cipherops-eco-latest_dnsnet: Error response from daemon: invalid pool request: Pool overlaps with "
     "other one on this address space", "network_conflict"),
    ("Conflict. The container name \"/eco-root\" is already in use by container \"3fa2\"", "name_conflict"),
    ("Bind for 0.0.0.0:53 failed: port is already allocated", "port_in_use"),
    ("Requested CPUs are not available - requested 4-5, available: 0-3", "cores"),
    ("dig is not installed in the client image. Rebuild the tools image", "dig_missing"),
    ("Error response from daemon: pull access denied for cipherops-eco-nsd, repository does not exist", "images"),
    ("net/http: TLS handshake timeout", "no_internet"),
    ("Signing is still running for lab x. Wait for it to finish or cancel it first.", "busy"),
    ("QTYPE must be a record type such as A, AAAA, DNSKEY or TYPE65.", "typed"),
    ("exit 1\n\nservice \"client\" is not running", "containers_down"),
    ("missing C:\\x\\compose.yml; run Prepare first", "not_signed"),
    ("unknown scenario 'ecdsa'; choose from ['mtl']", "algorithm"),
    ("RuntimeError: root.zone changed since signing (SHA-256 mismatch)", "zones_changed"),
    ("RuntimeError: unbound did not come up:", "resolver"),
    ("RuntimeError: no DNS answer from 10.53.0.2 within 30.0 s: timed out", "server_silent"),
    ("Command '['docker', 'compose', 'up']' timed out after 180 seconds", "slow"),
])
def test_known_messages(message, key):
    d = doctor.diagnose(doctor.Evidence(error=message, lab=DOWN))
    assert d.key == key and d.sure and d.why and d.do and d.seen
    assert doctor.diagnose(doctor.Evidence(asked=message, lab=DOWN)).key == key, "the same when it is pasted"


def _lookup(rcode, algorithm="slh-dsa", **more):
    return {"qname": "host000000.zone00.test.", "qtype": "A", "server": "10.53.0.53", "rcode": rcode, "algorithm": algorithm, **more}


@pytest.mark.parametrize("evidence,key", [
    ({"docker": False}, "docker_off"),
    ({"lab": _lab(down=("sld1",)), "lookup": _lookup("TIMEOUT")}, "containers_down"),
    ({"lab": _lab(outdated=True), "lookup": _lookup("SERVFAIL")}, "old_zones"),
    ({"lookup": _lookup("SERVFAIL"), "stack": "draft06",
      "log": "eco-unbound | [17] unbound[60:0] info: failed to prime trust anchor -- DNSKEY rrset is not secure . DNSKEY IN"}, "old_zones"),
    ({"lookup": _lookup("SERVFAIL"), "stack": "latest",
      "log": "eco-unbound | [17] unbound[60:0] info: failed to prime trust anchor -- DNSKEY rrset is not secure . DNSKEY IN"}, "slh_latest"),
    ({"lookup": _lookup("SERVFAIL", "mtl"), "stack": "draft06", "split_keys": True}, "mtl_split"),
    ({"lookup": _lookup("SERVFAIL", "mtl"), "stack": "draft06"}, "servfail"),
    ({"lookup": _lookup("TIMEOUT")}, "no_reply"),
    ({"lookup": _lookup("REFUSED", direct=True)}, "refused"),
    ({"lookup": _lookup("NXDOMAIN", ad=True)}, "nxdomain"),
    ({"lookup": _lookup("NOERROR", direct=True), "asked": "why is there no AD"}, "no_ad"),
])
def test_problems_that_only_the_lab_shows(evidence, key):
    d = doctor.diagnose(doctor.Evidence(**{"lab": _lab(), **evidence}))
    assert d.key == key and d.seen


def test_the_ladder_message_in_a_healthy_lab_is_not_a_problem():
    log = "eco-unbound | [17] unbound[7:0] info: failed to prime trust anchor -- DNSKEY requires updated MTL ladder to complete validation"
    e = doctor.Evidence(lab=_lab(active="mtl"), lookup=_lookup("NOERROR", "mtl", ad=True), log=log, stack="draft06")
    assert doctor.diagnose(e) is None and doctor.nothing_known(e).key == "healthy"
    assert doctor.diagnose(doctor.Evidence(asked="There is no valid ladder to use for validating this signature", lab=_lab())).key == "ladder"


def test_it_says_when_it_does_not_know_and_when_nothing_is_wrong():
    d = doctor.nothing_known(doctor.Evidence(error="KeyError: 'zones'", failed="Start failed", lab=_lab()))
    assert d.key == "unknown" and "I don't know" in d.title and d.raw == "KeyError: 'zones'"
    d = doctor.nothing_known(doctor.Evidence(lab=_lab(), lookup=_lookup("NOERROR", ad=True)))
    assert d.key == "healthy" and "5 of 5 containers are up" in d.seen and "NOERROR with AD" in d.seen
    d = doctor.nothing_known(doctor.Evidence(lab=DOWN))
    assert d.key == "not_ready" and "Press Start" in d.why and "Nothing is broken" in d.why


def test_the_model_only_picks_from_the_list_and_is_marked_as_a_guess():
    e = doctor.Evidence(error="Bind failed: socket is taken by process 4412", lab=_lab())
    assert doctor.diagnose(e) is None
    i = doctor.GUESSES.index("port_in_use")
    d = doctor.guess(e, [(i, 0.95)])
    assert d.key == "port_in_use" and not d.sure and d.raw == e.error
    assert doctor.guess(e, [(i, 0.5)]) is None and doctor.guess(e, [(len(doctor.GUESSES), 0.99)]) is None and doctor.guess(e, []) is None


def test_visitors_are_not_told_to_do_what_they_cannot_do():
    for key, p in doctor.PROBLEMS.items():
        assert not any(w in p.visitor for w in ("Press Start", "Sign zones", "Manage images", "Reset", "Flush")), key
    d = doctor.diagnose(doctor.Evidence(docker=False, lab=_lab(visitor=True)))
    assert "tell them" in d.do and not d.page


def test_which_failure_still_counts():
    def entry(level, title, phase, **more):
        return {"t": "10:00:00", "level": level, "title": title, "phase": phase, "source": phase, **more}

    failed = entry("err", "Start failed", "compose", detail="boom")
    assert doctor.last_failure([failed]) is failed
    assert doctor.last_failure([entry("ok", "Lab is running", "compose"), failed]) == {}, "it worked afterwards"
    signing = entry("err", "Signing failed", "prepare", detail="boom")
    assert doctor.last_failure([entry("ok", "NOERROR", "probe"), signing]) is signing
    answered = entry("ok", "SERVFAIL", "probe")
    assert doctor.newest_lookup([answered]) is answered
    assert doctor.newest_lookup([entry("ok", "mtl live", "activate"), answered]) == {}, "another algorithm answers now"
    dig = {**entry("err", "dig @10.53.0.9 x A", "probe", detail=";; connection timed out; no servers could be reached"), "source": "dig"}
    assert doctor.last_failure([dig]) == {} and doctor.newest_lookup([dig]) is dig


def test_reading_dig_output():
    out = (";; ->>HEADER<<- opcode: QUERY, status: NXDOMAIN, id: 1\n;; flags: qr rd ra ad; QUERY: 1, ANSWER: 0\n\n"
           ";; QUESTION SECTION:\n;google.com.\t\tIN\tA\n")
    q = doctor.lookup_of(None, {"output": out, "server": "10.53.0.53"}, "mtl", "10.53.0.53")
    assert (q["qname"], q["qtype"], q["rcode"], q["ad"], q["direct"]) == ("google.com.", "A", "NXDOMAIN", True, False)


def test_what_chitti_offers_to_look_at():
    assert doctor.worth_a_look({"title": "Activate failed", "detail": "x"}, {}) == "Switching the algorithm failed"
    assert doctor.worth_a_look({"title": "Query failed", "detail": "QNAME must be a DNS name"}, {}) == "", "the message says it all"
    assert "SERVFAIL" in doctor.worth_a_look({}, _lookup("SERVFAIL"))
    assert doctor.worth_a_look({}, _lookup("NXDOMAIN")) == "", "often asked for on purpose"


# ─────────────────────────── on the screen ───────────────────────────

def test_it_offers_to_look_and_explains(monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:1")
    monkeypatch.delenv("CIPHEROPS_BOT", raising=False)
    monkeypatch.setattr(bot, "busy", lambda: "")

    def script(root):
        import sys
        sys.path.insert(0, root + "/dashboard")
        import streamlit as st
        from live_lab import doctor
        from live_lab.ui import robot
        st.session_state.setdefault("nav", "home")
        st.session_state.setdefault("activity", [{"t": "10:00:00", "level": "err", "title": "Start failed", "phase": "compose",
                                                  "source": "compose", "detail": "Pool overlaps with other one on this address space"}])
        robot._evidence = lambda asked: doctor.Evidence(error=robot._last_events()[0].get("detail", ""), failed="Start failed", asked=asked)
        robot.render(st.session_state.nav)

    at = testing.AppTest.from_function(script, args=(str(ROOT),), default_timeout=60).run()
    assert not at.exception and "co_bot_look" in [b.key for b in at.button]
    at.button(key="co_bot_look").click().run()
    said = " ".join(m.value for m in at.markdown)
    assert not at.exception and "Another Docker network uses the lab" in said and "What to do" in said
    at.button(key="co_bot_close").click().run()
    assert "co_bot_look" not in [b.key for b in at.button], "it does not offer the same thing twice"
