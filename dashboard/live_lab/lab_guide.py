"""What the Live lab is doing right now, in plain words.

The Overview and Rungo both read it from here, so they always say the same. It is plain code over the lab's own files and
container list, never the AI model: which algorithms are really signed, which containers Start launches, which of them are up,
and which single algorithm answers. It only reads. No Streamlit imports.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from live_lab import compare, driver, prepare_job


@dataclass(frozen=True)
class Container:
    service: str
    name: str
    role: str
    up: bool = False


@dataclass(frozen=True)
class State:
    images: bool = False
    signing: tuple[str, ...] = ()     # being signed at this moment
    signed: tuple[str, ...] = ()      # can be queried: signed, and still ticked in the sidebar
    unsigned: tuple[str, ...] = ()    # ticked, but not signed yet
    containers: tuple[Container, ...] = ()
    active: str = ""                  # the one algorithm the servers answer with
    prepared: bool = False
    outdated: bool = False            # signed again while running: the servers still hold the old zones
    other: tuple[str, ...] = ()       # a lab of another zone size that is up instead
    docker: bool = True               # False: Docker itself does not answer, so nothing else here can be trusted
    visitor: bool = False             # minimal mode: look and query, but no signing, starting or stopping

    @property
    def up(self) -> tuple[Container, ...]:
        return tuple(c for c in self.containers if c.up)

    @property
    def down(self) -> tuple[Container, ...]:
        return tuple(c for c in self.containers if not c.up)


@dataclass(frozen=True)
class Note:
    kind: str
    title: str
    before: str = ""                        # shown above the list of containers
    containers: tuple[Container, ...] = ()
    after: str = ""                         # shown below it
    key: str = ""                           # changes when there is something new to say

    @property
    def text(self) -> str:
        """The whole note as plain sentences."""
        listed = names([f"{n} ({role})" for n, role in grouped(self.containers)])
        if listed:
            listed = listed + "." if self.before.endswith(":") else f"They are {listed}."
        return " ".join(x for x in (f"{self.title}.", self.before, listed, self.after) if x)


# ─────────────────────────── reading the state ───────────────────────────

def role(service: str) -> str:
    if service == "root":
        return "root server, the top of DNS"
    if service.startswith("tld-"):
        return f"server for .{service[4:]}"
    if service.startswith("sld"):
        return "leaf server, holds the example names"
    return {"unbound": "resolver, looks names up and checks the signatures",
            "client": "sends your lookups"}.get(service, "lab service")


@lru_cache(maxsize=8)
def _services(path: str, stamp: float) -> tuple[tuple[str, str], ...]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return tuple((s, (v or {}).get("container_name") or f"eco-{s}") for s, v in (data.get("services") or {}).items())


def services(h: driver.LabHandle, shape: dict | None = None) -> list[tuple[str, str]]:
    """(service, container name) of everything Start launches: from the compose file that signing wrote, or before that
    from the zone size chosen in the sidebar."""
    try:
        return list(_services(str(h.compose), h.compose.stat().st_mtime))
    except (OSError, yaml.YAMLError, AttributeError):
        pass
    if not shape:
        return []
    names_ = ["root", *(f"tld-{t}" for t in shape["tlds"]), *(f"sld{i + 1}" for i in range(int(shape["sld_servers"]))),
              "unbound", "client"]
    return [(s, f"eco-{s}") for s in names_]


def signed_algorithms(h: driver.LabHandle) -> list[str]:
    """Algorithms with signed zones on disk for this lab."""
    if not h.prepared():
        return []
    return compare.order_scenarios([p.parent.name for p in (h.work / "zones").glob("*/manifest.json")])


def can_query(h: driver.LabHandle) -> list[str]:
    """Algorithms the running lab can switch to: signed, and in the lab's configuration (ticked in the sidebar)."""
    signed = set(signed_algorithms(h))
    return [s for s in h.scenarios() if s in signed]


def split_keys(h: driver.LabHandle, scenario: str) -> bool:
    """The signed zones of this algorithm have separate KSK and ZSK keys."""
    try:
        data = json.loads((h.work / "zones" / scenario / "manifest.json").read_text(encoding="utf-8"))
        return any(len(z.get("keys") or ()) > 1 for z in data["zones"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def read(h: driver.LabHandle, stt: dict, *, images: bool, ticked: list[str], shape: dict | None = None,
         visitor: bool = False) -> State:
    on_disk = signed_algorithms(h)
    job = prepare_job.status(h)
    signing = job.get("state") in prepare_job.ACTIVE_STATES
    up = stt.get("containers") or {}
    containers = tuple(Container(s, n, role(s), bool(up.get(s))) for s, n in services(h, shape))
    return State(
        images=images, signing=tuple(job.get("scenarios") or ("the zones",)) if signing else (),
        signed=tuple(s for s in ticked if s in on_disk), unsigned=tuple(s for s in ticked if s not in on_disk),
        containers=containers, active=str(stt.get("active") or "") if on_disk else "", prepared=bool(on_disk),
        outdated=any(c.up for c in containers) and prepare_job.needs_reload(h),
        other=tuple(stt.get("other_running") or ()), visitor=visitor,
        docker=not stt.get("docker_problem"))


# ─────────────────────────── saying it ───────────────────────────

def names(items) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}" if items else ""


def grouped(containers: tuple[Container, ...]) -> list[tuple[str, str]]:
    """(names, role) with many TLD or leaf servers on one line each, so a large lab still fits."""
    out: list[tuple[str, str]] = []
    for prefix, many in (("tld-", "servers for the top-level domains"), ("sld", "leaf servers, hold the example names")):
        same = [c for c in containers if c.service.startswith(prefix)]
        if len(same) > 2:
            out.append((f"{same[0].name} … {same[-1].name} ({len(same)})", many))
        else:
            out += [(c.name, c.role) for c in same]
    root = [(c.name, c.role) for c in containers if c.service == "root"]
    rest = [(c.name, c.role) for c in containers if c.service != "root" and not c.service.startswith(("tld-", "sld"))]
    return root + out + rest


def _count(n: int) -> str:
    return f"{n} container{'' if n == 1 else 's'}"


def one_at_a_time(s: State, *, in_query: bool = False) -> str:
    """Which algorithm answers, and how to query another one."""
    others = [x for x in s.signed if x != s.active]
    if not others:
        return f"Every lookup is answered with {s.active}." if s.active else ""
    where = "Switch to" if s.visitor else "Active algorithm"
    now = "" if in_query else f", and right now it is {s.active}"
    return (f"Only one algorithm answers at a time{now}. To query {names(others)}, {'' if in_query else 'open Query and '}"
            f"choose {'it' if len(others) == 1 else 'one of them'} under {where} on the left. The servers then restart with "
            "that algorithm and an empty cache, which takes a few seconds.")


def _not_signed(s: State) -> str:
    if not s.unsigned or not s.signed:
        return ""
    return (f"{names(s.unsigned)} {'is' if len(s.unsigned) == 1 else 'are'} ticked but not signed yet, so you can't query "
            f"{'it' if len(s.unsigned) == 1 else 'them'} until you press Sign zones again.")


def _join(*parts: str) -> str:
    return " ".join(p for p in parts if p)


def note(s: State, focus: str = "prepare") -> Note:
    """What a newcomer needs to know at this moment. ``focus`` is the open panel: prepare or query."""
    n = len(s.containers)
    key = "|".join([focus, "v" if s.visitor else "", ",".join(s.signed), ",".join(s.unsigned), s.active,
                    ",".join(c.service for c in s.up), ",".join(s.other), str(s.outdated), str(s.images), str(s.docker)])

    def made(kind: str, title: str, before: str = "", containers: tuple = (), after: str = "") -> Note:
        return Note(kind, title, before, containers, after, f"{kind}|{key}")

    if not s.docker and not s.visitor:
        return made("docker_off", "Docker is not running",
                    "Every server of the lab is a Docker container. Open Docker Desktop (on Linux, start the Docker service), "
                    "wait until it says it is running, and press Refresh. Until then the images look missing, but they are "
                    "still there.")
    if s.visitor and not s.up:
        return made("visitor_off", "The team's lab is not running",
                    "You can't send lookups right now. The saved results still work: open Benchmark above, or Compare.")
    if s.signing:
        return made("signing", f"Signing {names(s.signing)} now",
                    "Wait until it finishes. I'll tell you which algorithms are ready and what Start does.")
    if not s.images and not s.up:
        return made("no_images", "Start here: get the lab images",
                    "They are the programs the lab runs. Use the panel at the top of this page. After that you sign the zones, "
                    "and then you start the containers.")
    if not s.prepared:
        other = (f"The containers of another zone size ({names(s.other)}) are still up. They don't belong to this one, and "
                 "Start will replace them." if s.other else "")
        return made("unsigned", "Step 1: sign the zones",
                    _join("The images are ready, but nothing is signed for this zone size, so Start is still off. On the left, "
                          "tick the algorithms you want to compare and press Sign zones. Each one gets its own signed copy of "
                          "the same zones.", other))
    if not s.up:
        done = ("" if s.signed else "The algorithms ticked on the left are not among the signed ones. Press Sign zones again before you start.")
        other = (f"It first stops the lab of the other zone size that is still up ({names(s.other)})." if s.other else "")
        first = (f"Then you can query one algorithm at a time. {s.active} answers first, and in Query you can switch to "
                 f"{names([x for x in s.signed if x != s.active])}." if len(s.signed) > 1 and s.active else
                 f"Every lookup is then answered with {s.active}." if s.active else "")
        title = f"Signing is done for {names(s.signed)}" if s.signed else "Not signed for the ticked algorithms"
        return made("signed", title,
                    _join(done, _not_signed(s), f"The lab is not running yet. Press Start on the left to launch {_count(n)}:" if s.signed else ""),
                    s.containers if s.signed else (), _join(other, first) if s.signed else "")
    if s.outdated:
        return made("outdated", "Press Start again before you query",
                    f"You signed again while the lab was running ({names(s.signed)}). The containers are up, but they still "
                    "answer with the old zones. Start loads the new ones.")
    if s.down:
        advice = "Ask the team to check the lab." if s.visitor else "Press Start again, or Refresh if you have just started it."
        return made("partly", f"Only {len(s.up)} of {_count(n)} are up",
                    f"Not running: {names([c.name for c in s.down])}. Don't query yet, because the answers could fail or be "
                    f"wrong. {advice}")
    if focus == "query":
        return made("query", f"Now answering with {s.active}" if s.active else "The lab is running",
                    _join(one_at_a_time(s, in_query=True), _not_signed(s), "Lookups you sent before a switch belong to the algorithm that was "
                          "active then." if len(s.signed) > 1 else ""))
    return made("running", f"All {_count(n)} are ready", "", s.containers,
                _join(one_at_a_time(s), _not_signed(s)))


# ─────────────────────────── answering questions about it ───────────────────────────

_START = re.compile(r"\bwhat\b.*\b(happens?|will happen|does|do)\b.*\bstart(ed|ing)?\b|\bwhat\b.*\bstart (do|does|launch)")
_CONTAINERS = re.compile(r"\b(containers?|services)\b.*\b(running|ready|up|there|names?|started|do i have|are they)\b|"
                         r"\b(which|what|list|show|how many)\b.*\b(containers?|services)\b|"
                         r"\b(is|are)\b.*\b(lab|servers?|everything)\b.*\b(running|ready|up|started|on)\b|"
                         r"\bwhat( is| s)? (running|up)\b")
_ALGOS = re.compile(r"\b(which|what|how many)\b.*\b(algorithms?|algos?|schemes?)\b.*\b(signed|ready|active|running|now|query|"
                    r"answering|use|choose|pick)\b|\b(which|what) (algorithms?|algos?|can i query|is (active|signed|answering))\b|"
                    r"\b(is|did) (the )?(signing|zones?)\b.*\b(done|finished|complete|signed)\b|\bwhat (is|has been) signed\b|"
                    r"\b(switch|change|choose|pick)\b.*\b(algorithms?|algos?)\b")
_NEXT = re.compile(r"\bwhat (do i do|should i do|to do|do i click|should i click|do i press|is|s) ?(now|next|first|the next step)\b|"
                   r"\b(what now|what next|next step|whats next)\b")
_ABOUT_ALGOS = re.compile(r"\b(different|supported|support|compared?|measured|better|best|faster|exist)\b")


def answer(q: str, s: State) -> str:
    """The answer to a question about the lab's present state, or ''. ``q`` is lower case without punctuation."""
    if _NEXT.search(q) or _START.search(q):
        if s.up and not s.outdated and not s.down and _START.search(q):
            return (f"Start launches {_count(len(s.containers))}, and all of them are already running. Pressing it again stops "
                    "and starts them afresh with an empty cache.")
        return note(s).text
    if _CONTAINERS.search(q):
        if not s.up and s.prepared and s.containers:
            return "Nothing is running yet. " + note(s).text
        return note(s).text
    if _ALGOS.search(q) and not _ABOUT_ALGOS.search(q):
        if s.signing or not s.signed:
            return note(s).text
        now = one_at_a_time(s) if s.up else f"The lab is not started yet. Press Start, and {s.active} answers first."
        return _join(f"Signed and ready to query: {names(s.signed)}.", _not_signed(s), now)
    return ""
