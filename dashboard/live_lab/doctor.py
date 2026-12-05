"""Chitti the doctor: what went wrong in the lab, why, and what to do about it.

``diagnose`` is plain code. It compares the evidence (the error message, which containers are up, the last lookup, the
resolver's log, the lab version) with the problems in ``PROBLEMS``, which are written by hand. The local model is asked only when
the code recognises nothing, and then it can only point at one of the same problems (``guess``); that answer is marked as a guess.
When nobody knows, Chitti says so and shows the message.

It only reads. Nothing here can start, stop or delete anything. No Streamlit imports.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from live_lab import lab_guide

PREPARE, QUERY = ("simulated", "live", {"panel": "prepare"}), ("simulated", "live", {"panel": "query"})
SETUP, RESET = ("setup", None, {}), ("reset", None, {})


@dataclass(frozen=True)
class Evidence:
    """What Chitti looked at. Everything is optional: a missing piece only means that fewer problems can be recognised."""
    error: str = ""                    # the message of the action that failed last, word for word
    failed: str = ""                   # that action, such as "Start failed"
    asked: str = ""                    # what the visitor typed, which may be a pasted error
    lookup: dict = field(default_factory=dict)   # the last lookup: rcode, ad, qname, qtype, server, algorithm, direct
    lab: lab_guide.State | None = None
    log: str = ""                      # the end of the resolver's log
    stack: str = ""
    split_keys: bool = False           # separate KSK and ZSK
    docker: bool = True

    @property
    def text(self) -> str:
        return f"{self.error}\n{self.asked}"

    @property
    def rcode(self) -> str:
        return str(self.lookup.get("rcode") or "").upper()

    @property
    def algorithm(self) -> str:
        return str(self.lookup.get("algorithm") or (self.lab.active if self.lab else ""))


@dataclass(frozen=True)
class Diagnosis:
    key: str
    title: str
    why: str
    do: str
    seen: str = ""          # the line of evidence that shows it
    page: tuple = ()
    raw: str = ""           # the whole message, for the problems nobody knows
    sure: bool = True       # False: the model picked it

    @property
    def text(self) -> str:
        return " ".join(x for x in (f"{self.title}.", self.why, self.do) if x)


@dataclass(frozen=True)
class Problem:
    title: str
    why: str
    do: str
    page: tuple = PREPARE
    says: str = ""                                          # words in the error message or in what the visitor pasted
    shows: Callable[[Evidence], str] | None = None          # the evidence, or '' when this is not the problem
    visitor: str = "Only the team can fix this one. Please tell them."
    words: str = ""                                         # for the model, when the title alone says too little

    def seen(self, e: Evidence) -> str:
        if self.says and (m := re.search(self.says, e.text, re.I)):
            return _line(e.text, m.start())
        return self.shows(e) if self.shows else ""


def _line(text: str, at: int) -> str:
    """The line around a position, short enough to show."""
    a = text.rfind("\n", 0, at) + 1
    b = text.find("\n", at)
    line = " ".join(text[a:b if b >= 0 else len(text)].split())
    if len(line) > 220:
        start = max(0, at - a - 90)
        line = ("…" if start else "") + line[start:start + 210].strip() + "…"
    return line


def _log_line(e: Evidence, pattern: str) -> str:
    """The newest line of the resolver's log that matches, without its prefix and colours."""
    for line in reversed(e.log.splitlines()):
        if re.search(pattern, line, re.I):
            line = re.sub(r"\x1b\[[0-9;]*m", "", line)
            return "Resolver log: " + re.sub(r"^\S+\s*\|\s*|\[\d+\]\s*unbound\[[\d:]+\]\s*", "", line).strip()[:230]
    return ""


def _asked(e: Evidence) -> str:
    q = e.lookup
    return f"{q.get('qname', '')} {q.get('qtype', '')}".strip() or "the last lookup"


# ─────────────────────────── evidence that is not in a message ───────────────────────────

def _docker_off(e: Evidence) -> str:
    return "" if e.docker else "Docker did not answer when I asked for its version."


def _containers_down(e: Evidence) -> str:
    s = e.lab
    if s is None or not s.down or s.signing or not (s.up or re.search(r"is not running|no such container", e.text, re.I)):
        return ""
    if not s.up:
        return "None of the lab's containers is running."
    return f"Running: {lab_guide.names([c.name for c in s.up])}. Not running: {lab_guide.names([c.name for c in s.down])}."


_OLD_ANCHOR = r"DNSKEY rrset is not secure|no keys have a DS|trust anchor.*(not match|mismatch)"


def _old_zones(e: Evidence) -> str:
    if e.lab and e.lab.outdated:
        return "The zones were signed again while the servers were running."
    # On the latest stack plain SLH-DSA writes a similar line, for another reason.
    return _log_line(e, _OLD_ANCHOR) if e.rcode == "SERVFAIL" and not _slh_on_latest(e) else ""


def _slh_on_latest(e: Evidence) -> str:
    if e.rcode == "SERVFAIL" and e.stack == "latest" and e.algorithm == "slh-dsa" and not e.lookup.get("direct"):
        return f"{_asked(e)} answered SERVFAIL, the active algorithm is slh-dsa, and the lab version is latest."
    return ""


def _mtl_split_keys(e: Evidence) -> str:
    if e.rcode == "SERVFAIL" and e.split_keys and "mtl" in e.algorithm and e.stack not in ("latest", "ietf127") and not e.lookup.get("direct"):
        return f"{_asked(e)} answered SERVFAIL, the active algorithm is {e.algorithm}, and the zones have separate KSK and ZSK keys."
    return ""


def _servfail(e: Evidence) -> str:
    if e.rcode != "SERVFAIL":
        return ""
    return _log_line(e, r"validation failure|SERVFAIL|error:") or f"{_asked(e)} answered SERVFAIL."


def _no_reply(e: Evidence) -> str:
    return f"{_asked(e)} got no reply from {e.lookup.get('server') or 'the server'}." if e.rcode == "TIMEOUT" else ""


def _refused(e: Evidence) -> str:
    return f"{e.lookup.get('server') or 'The server'} answered REFUSED for {_asked(e)}." if e.rcode == "REFUSED" else ""


def _no_such_name(e: Evidence) -> str:
    return f"{_asked(e)} answered NXDOMAIN." if e.rcode == "NXDOMAIN" else ""


def _direct_no_ad(e: Evidence) -> str:
    wants = re.search(r"\bad\b|authentic|validat|not secure", e.asked, re.I)
    if wants and e.rcode == "NOERROR" and e.lookup.get("direct") and not e.lookup.get("ad"):
        return f"The lookup went straight to {e.lookup.get('server') or 'one server'}, not through the resolver."
    return ""


# ─────────────────────────── the problems ───────────────────────────

# The first one that fits wins, so the cause comes before what follows from it.
PROBLEMS: dict[str, Problem] = {
    "docker_off": Problem(
        "Docker is not running",
        "Every server of the lab is a Docker container, so nothing can start or answer without Docker. The images may look "
        "missing too, although they are still there.",
        "Open Docker Desktop (on Linux, start the Docker service) and wait until it says it is running. Then press Refresh on "
        "the left. You don't need to build or sign anything again.", PREPARE,
        r"error during connect|dockerDesktopLinuxEngine|cannot connect to the docker daemon|is the docker daemon running|"
        r"docker desktop is (unable|not running)|start docker desktop", _docker_off),
    "docker_rights": Problem(
        "This user may not use Docker",
        "Docker is there, but it refuses commands from the account that runs the dashboard.",
        "On Linux, add that account to the docker group (sudo usermod -aG docker followed by its name), sign out and in again, "
        "and restart the dashboard.", (), r"permission denied.{0,60}docker.{0,10}(daemon|\.sock)"),
    "docker_missing": Problem(
        "The docker command was not found",
        "The dashboard starts everything with the docker command, and this computer does not have it, or cannot find it.",
        "Install Docker with Compose version 2, then restart the dashboard.", (),
        r"docker: (command )?not found|'docker' is not recognized|'compose' is not a docker command|No such file or directory: 'docker'"),
    "disk_full": Problem(
        "The disk is full",
        "Docker or the lab could not write a file. Images, signed zones and packet captures take the most space.",
        "Free some space. Reset can delete old captures, signed zones and runs; it deletes only what you tick. Unused Docker "
        "images of other projects can go too. Then try again.", RESET, r"no space left on device|disk quota exceeded|not enough space on the disk"),
    "memory": Problem(
        "The computer ran out of memory",
        "A container was stopped because there was no memory left for it.",
        "Close other large programs, or choose the Small zone size, then try again. In Docker Desktop you can also allow more "
        "memory under Settings, Resources.", PREPARE, r"out of memory|OOM ?killed|cannot allocate memory|exit(ed)?( with)?( code)? \(?137"),
    "network_conflict": Problem(
        "Another Docker network uses the lab's addresses",
        "The lab needs the private network 10.53.0.0/24. A network with the same addresses is still there, usually from a "
        "lab that was not stopped completely.",
        "Press Start once more: it first removes networks that an older lab left behind. If the message comes back, another "
        "project uses these addresses. Stop that project, then press Start.", PREPARE,
        r"pool overlaps|address pool|overlaps with (other|another)|conflicts with network", words="an old Docker network uses the same addresses"),
    "name_conflict": Problem(
        "Old containers with the same names are still there",
        "Docker allows each container name only once, and one from an earlier lab still exists.",
        "Press Start once more: it first removes old lab containers. If it comes back, close other dashboards of this project "
        "on this computer.", PREPARE, r"container name .{0,60}(already )?in use"),
    "port_in_use": Problem(
        "Another program already uses that network port",
        "Two programs cannot listen on the same port. Often it is a second copy of the same lab or server.",
        "Stop the other program, then try again. The message usually names the port.", (),
        r"port is already allocated|address already in use|ports are not available|only one usage of each socket address"),
    "cores": Problem(
        "The computer has too few processor cores for this setting",
        "The lab and the benchmark pin their containers to fixed cores, and one of those cores does not exist here.",
        "The offline benchmark needs at least 3 cores. In Docker Desktop, allow more CPUs under Settings, Resources.", (),
        r"cpuset|requested cpus are not available"),
    "gate": Problem(
        "The go/no-go check stopped the benchmark",
        "Before any timing, the benchmark checks that every algorithm signs and verifies correctly. One check failed, so there "
        "are no numbers. That is on purpose.",
        "Open the offline benchmark and read which check failed. Usually the image was built from other versions than this "
        "project pins, and Manage images can build it again.", ("offline", "run", {}), r"\bNO-GO\b"),
    "dig_missing": Problem(
        "The dig tool is not in the lab's client image",
        "The image for the client container was built before dig was added to it.",
        "Open Manage images and build the lab images again. Then press Start in Prepare, so that the new client is used.", SETUP,
        r"dig is not installed"),
    "images": Problem(
        "The lab images are missing or do not match",
        "The programs the lab runs are Docker images. One is not on this computer, or was made from other versions than this "
        "project uses.",
        "Open Manage images and build or pull them. Sign zones and Start work again when they are green.", SETUP,
        r"no such image|unable to find image|image \S+ (was )?not found|pull access denied|manifest (for .{0,80})?(unknown|not found)|images? .{0,40}(missing|does not match|do not match)",
        lambda e: "Not every lab image is here, so Sign zones and Start stay off."
        if e.lab and e.docker and not e.lab.images and not e.lab.up and not e.error else ""),
    "no_internet": Problem(
        "The download from the Internet failed",
        "Building or pulling images needs the Internet. The lab itself does not.",
        "Check the connection, VPN or proxy, then build or pull the images again. Finished parts are kept.", SETUP,
        r"TLS handshake timeout|no such host|could not resolve (host|proxy)|temporary failure in name resolution|connection reset by peer|"
        r"failed to (fetch|download)|proxyconnect"),
    "busy": Problem(
        "The lab is busy with something else",
        "A benchmark, an image build or a signing job is using the lab or the processor. Other actions wait, so that they "
        "cannot spoil its results.",
        "Wait until it finishes, or cancel it on its own page. Then try again.", (),
        r"wait for (it|that) to finish|is already (running|being)|are already being|being started\. try again", visitor="Wait a moment, then try again."),
    "visitor": Problem(
        "That is turned off for visitors",
        "This dashboard runs in visitor mode, so that everyone finds the lab in the same state.",
        "You can send lookups, switch between signed algorithms and look at all results.", QUERY,
        r"minimal mode|busy with other visitors|another visitor is switching|switched moments ago|lookups are still running",
        visitor="You can send lookups, switch between signed algorithms and look at all results. If it said to try again, wait "
                "a few seconds first."),
    "typed": Problem(
        "The lookup was not sent, because of how it was typed",
        "The dashboard checks a lookup before it sends it, and something in it is not allowed or incomplete.",
        "Change what the message says, or choose a ready-made one from the Preset list.", QUERY,
        r"QNAME must|QTYPE must|Server must be|enter a dig command|too many dig arguments|is not allowed here|dig \S+ needs a value",
        visitor="Change what the message says, or choose a ready-made one from the Preset list."),
    "old_zones": Problem(
        "The running servers still have the old zones",
        "Signing again makes new keys and new signatures. The servers and the resolver still use the old ones, and old and new "
        "do not fit together.",
        "Press Start in Prepare. It restarts the servers with the new zones.", PREPARE, r"", _old_zones),
    "containers_down": Problem(
        "Part of the lab is not running",
        "A lookup goes from the client to the resolver and then to the root, the TLD and the leaf server. If one of these "
        "containers is missing, lookups fail or never come back.",
        "Press Start in Prepare. It starts all of them again.", PREPARE, r"service \"?[\w-]+\"? is not running|no such container|container \w+ is not running",
        _containers_down, words="one of the containers is not running, stopped or died"),
    "not_signed": Problem(
        "This zone size is not signed yet",
        "Start and Stop work on the signed zones of the size chosen on the left, and there are none.",
        "In Prepare, check the zone size, tick the algorithms and press Sign zones. Start works after that.", PREPARE,
        r"run prepare first|lab is not prepared|sign the zones first"),
    "algorithm": Problem(
        "That algorithm is not part of this lab",
        "The lab can only switch to an algorithm that was ticked and signed for this zone size.",
        "In Prepare, tick it on the left and press Sign zones. Then choose it in Query.", PREPARE,
        r"unknown scenario|is not one of the algorithms", visitor="Choose one of the algorithms in the list."),
    "zones_changed": Problem(
        "The signed zone files were changed",
        "The lab remembers a fingerprint of every zone file it signed. One file no longer matches, so it is not used.",
        "Press Sign zones in Prepare to make them again, then Start.", PREPARE, r"changed since signing|SHA-256 mismatch"),
    "resolver": Problem(
        "The resolver did not start",
        "Unbound, the program that looks names up and checks the signatures, did not come up in time.",
        "Press Start in Prepare. If it happens again, press Sign zones first, because its settings and its trust anchor are "
        "written there.", PREPARE, r"unbound did not (come up|restart)"),
    "server_silent": Problem(
        "A DNS server of the lab did not answer in time",
        "After a switch or a start, the lab waits until every server answers, and one did not. On a busy computer it may just "
        "be slow.",
        "Wait a few seconds and press Refresh. If it still fails, press Start in Prepare.", PREPARE, r"no DNS answer from"),
    "slow": Problem(
        "The command took too long",
        "The lab did not finish it within the time allowed, usually because the computer is busy.",
        "Close other heavy programs, press Refresh and try again. If it stays like this, press Start in Prepare.", PREPARE,
        r"timed out after [\d.]+ seconds", visitor="Wait a few seconds, then try again."),
    "slh_latest": Problem(
        "This resolver cannot check plain SLH-DSA",
        "That is a known limitation of the lab version Always-full MTL (latest), not your mistake: its resolver answers SERVFAIL for every "
        "name signed with plain SLH-DSA. MTL and ECDSA work there.",
        "Choose the lab version Condensed MTL (draft06), where all three can be checked, or query another algorithm.", QUERY, r"",
        _slh_on_latest, visitor="Switch to mtl or ecdsa, which work on this lab version."),
    "mtl_split": Problem(
        "MTL with separate KSK and ZSK keys fails on this lab version",
        "That is a known fault of the resolver in Condensed MTL (draft06), and one of our findings: it does not fetch the ladder it needs for the "
        "parent zone, so it answers SERVFAIL.",
        "In Prepare, set Key scheme to CSK (one key), or change the lab version to Newest Verisign (Nov 2026). Then press "
        "Sign zones and Start.", PREPARE, r"", _mtl_split_keys),
    "no_reply": Problem(
        "Nobody answered the lookup",
        "The question was sent, but no reply came back in time.",
        "Try it once more, because the first lookup after a start or a flush is slow. If it stays silent, press Start in Prepare.",
        QUERY, r"", _no_reply, visitor="Try it once more. If it stays silent, please tell the team."),
    "refused": Problem(
        "That server does not hold this name",
        "A root, TLD or leaf server answers only for its own zones and refuses the rest.",
        "Choose Through Unbound as the path: the resolver finds the right server by itself.", QUERY, r"", _refused,
        visitor="Choose Through Unbound as the path: the resolver finds the right server by itself."),
    "nxdomain": Problem(
        "That name does not exist in the lab",
        "NXDOMAIN is a normal DNS answer, and it is signed as well. The lab knows only its own example names, not real ones such "
        "as google.com.",
        "Choose a name from the Preset list. The preset named NXDOMAIN proof asks for a missing name on purpose.", QUERY, r"",
        _no_such_name, visitor="Choose a name from the Preset list."),
    "no_ad": Problem(
        "Nothing is wrong: only the resolver sets the AD flag",
        "AD means that a resolver has checked the signatures. A root, TLD or leaf server only hands them out, so its answers never "
        "have the flag.",
        "Choose Through Unbound as the path to see AD.", QUERY, r"", _direct_no_ad,
        visitor="Choose Through Unbound as the path to see AD."),
    "ladder": Problem(
        "That message is normal",
        "The resolver got a short MTL signature and did not have the ladder for it yet. It writes this line, fetches the ladder "
        "and checks the answer again.",
        "You don't need to do anything if the lookup says NOERROR and AD is YES.", QUERY,
        r"no valid ladder|insufficient information|requires updated MTL ladder",
        visitor="You don't need to do anything if the lookup says NOERROR and AD is YES."),
    "servfail": Problem(
        "The resolver could not give a checked answer",
        "SERVFAIL means it could not reach a server, or a signature did not fit.",
        "Press Flush cache and send the lookup again. If it still fails, press Start in Prepare. If you signed again since the "
        "last start, that is the likely reason.", QUERY, r"", _servfail, visitor="Try again. If it stays like this, please tell the team."),
}


# ─────────────────────────── diagnosing ───────────────────────────

def _made(key: str, e: Evidence, seen: str, sure: bool = True) -> Diagnosis:
    p = PROBLEMS[key]
    visitor = bool(e.lab and e.lab.visitor)
    page = () if visitor and p.page in (PREPARE, SETUP, RESET) else p.page
    return Diagnosis(key, p.title, p.why, p.visitor if visitor else p.do, seen, page, "" if sure else e.error, sure)


def recognise(text: str) -> str:
    """The problem that a message names, or ''."""
    return next((k for k, p in PROBLEMS.items() if p.says and re.search(p.says, text, re.I)), "")


def diagnose(e: Evidence) -> Diagnosis | None:
    """The problem that the evidence shows, or None. What the visitor pasted comes before what the lab looks like."""
    if key := recognise(e.asked):
        return _made(key, e, _line(e.asked, 0))
    for key, p in PROBLEMS.items():
        if seen := p.seen(e):
            return _made(key, e, seen)
    return None


def needs_a_guess(e: Evidence) -> str:
    """The message that the code did not recognise and the model may look at, or ''."""
    return e.error or (e.asked if re.search(r"[:/\"_\[]|exit \d|\w+Error\b", e.asked) else "")


# For the model: what each problem looks like. Those that only the lab's state can show are left out.
GUESSES = tuple(k for k, p in PROBLEMS.items() if p.says and k not in ("visitor", "typed", "ladder"))
GUESS_TASK = "You read an error message of a DNS test lab that runs in Docker. Pick the cause from the list."
GUESS_OPTIONS = [PROBLEMS[k].words or PROBLEMS[k].title for k in GUESSES] + ["Something else, or not an error of this lab"]
GUESS_SHOTS = tuple((text, n) for text, n in (
    ("write /data/x: ENOSPC", 1 + GUESSES.index("disk_full")), ("segmentation fault in worker 3", len(GUESS_OPTIONS)),
    ("listen udp 0.0.0.0:53: bind: permission problem, socket taken", 1 + GUESSES.index("port_in_use")),
    ("KeyError: 'zones'", len(GUESS_OPTIONS)), ("Docker engine stopped", 1 + GUESSES.index("docker_off"))))
GUESS_SURE = 0.8


def guess(e: Evidence, picked: list[tuple[int, float]]) -> Diagnosis | None:
    """The problem the model picked from ``GUESS_OPTIONS``, marked as a guess, or None when it was not sure."""
    if not picked or picked[0][1] < GUESS_SURE or picked[0][0] >= len(GUESSES):
        return None
    return _made(GUESSES[picked[0][0]], e, "", sure=False)


def nothing_known(e: Evidence) -> Diagnosis:
    """Neither the code nor the model recognises it."""
    visitor = bool(e.lab and e.lab.visitor)
    raw = needs_a_guess(e)
    if raw:
        return Diagnosis("unknown", "I don't know this one", "I have not seen this message before, so I won't guess what it means.",
                         "Please show it to the team." if visitor else
                         "Press Refresh and try once more. If it comes back, show the message to the team.",
                         e.failed, () if visitor else PREPARE, e.error)
    s = e.lab
    if s and not (s.up and s.prepared):
        note = lab_guide.note(s)
        return Diagnosis("not_ready", note.title, "Nothing is broken, the lab is just not running yet. " + note.text[len(note.title) + 2:],
                         "", checked(e), () if s.visitor else PREPARE)
    return Diagnosis("healthy", "I looked, and nothing seems broken", "Maybe it fixed itself, or it happened somewhere I can't see.",
                     "Try it again. If a message appears, ask me again or paste the message here.", checked(e))


def checked(e: Evidence) -> str:
    """What was looked at and was fine."""
    parts = ["Docker answers"] if e.docker else []
    if e.lab and e.lab.containers:
        parts.append(f"{len(e.lab.up)} of {len(e.lab.containers)} containers are up")
    if not e.error:
        parts.append("no action has failed since you opened the dashboard")
    if e.rcode:
        parts.append(f"the last lookup said {e.rcode}" + (" with AD" if e.lookup.get("ad") else ""))
    return "Checked: " + ", ".join(parts) + "." if parts else ""


# ─────────────────────────── collecting it from what the page remembers ───────────────────────────

_HEADER = re.compile(r"status: ([A-Z]+)")
_SILENT = re.compile(r"timed out|no servers could be reached")
# After one of these has worked, a failure of that kind is over.
_WORKED = {"compose": ("compose", "probe"), "activate": ("compose", "activate", "probe"), "cache": ("cache", "compose"),
           "probe": ("probe", "compose", "activate")}


def _is_reply(a: dict) -> bool:
    """A dig that ran and got a bad answer or none. That is a lookup, not an action that failed."""
    return a.get("source") == "dig" and bool(_HEADER.search(str(a.get("detail"))) or _SILENT.search(str(a.get("detail"))))


def newest_lookup(activity: list[dict]) -> dict:
    """The entry of the last lookup, or {} when something failed, or the lab was restarted or switched, since."""
    for a in activity:
        if a.get("phase") == "probe" and (a.get("level") == "ok" or _is_reply(a)):
            return a
        if a.get("level") == "err" or (a.get("level") == "ok" and a.get("phase") in ("compose", "activate", "prepare")):
            return {}
    return {}


def last_failure(activity: list[dict]) -> dict:
    """The newest failed action that has not worked since, from the activity list (newest first)."""
    worked: set[str] = set()
    for a in activity:
        phase = str(a.get("phase") or "")
        if a.get("level") == "err" and not _is_reply(a):
            return {} if worked & set(_WORKED.get(phase, (phase,))) else a
        if a.get("level") == "ok":
            worked.add(phase)
    return {}


def lookup_of(query: dict | None, dig: dict | None, active: str, resolver: str) -> dict:
    """The last lookup in one form, whether it came from the Query form or from the dig terminal."""
    if dig:
        out = str(dig.get("output") or "")
        rcode = m.group(1) if (m := _HEADER.search(out)) else "TIMEOUT" if _SILENT.search(out) else ""
        m = re.search(r";; QUESTION SECTION:\n;(\S+)\s+\S+\s+(\S+)", out)
        flags = re.search(r"flags: ([a-z ]+);", out)
        return {"qname": m.group(1) if m else "", "qtype": m.group(2) if m else "", "rcode": rcode, "server": dig.get("server", ""),
                "ad": bool(flags and "ad" in flags.group(1).split()), "algorithm": active, "direct": dig.get("server") != resolver}
    if not query:
        return {}
    server = str(query.get("server") or "")
    return {"qname": query.get("qname", ""), "qtype": query.get("qtype", ""), "server": server, "ad": bool(query.get("ad")),
            "rcode": "TIMEOUT" if query.get("timeout") else query.get("rcode", ""), "algorithm": query.get("scenario") or active,
            "direct": bool(server) and server != resolver}


def worth_a_look(failure: dict, lookup: dict) -> str:
    """What Chitti offers to look at without being asked, or ''. Messages that already say what to do are left alone."""
    if failure and recognise(str(failure.get("detail") or "")) not in ("busy", "typed", "visitor"):
        title = str(failure.get("title") or "Something failed")
        return {"Activate failed": "Switching the algorithm failed", "Flush failed": "Emptying the cache failed"}.get(
            title, "The dig lookup failed" if title.startswith("dig ") else title)
    rcode = str(lookup.get("rcode") or "").upper()
    return {"SERVFAIL": "The lookup answered SERVFAIL", "TIMEOUT": "The lookup got no reply"}.get(rcode, "")
