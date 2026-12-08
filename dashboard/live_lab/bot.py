"""Chitti, the helper robot: finds facts in this project and lets a local Ollama model put them into words.

The model is small and runs on this computer, so it is never trusted with facts or numbers:

- ``answer_for`` finds the facts with plain code: saved results (through the same functions the Compare page uses), the
  hand-written answers in ``TOPICS``, the glossary and the project's documents.
- Numbers, and questions with a hand-written answer, are shown as they are and never reach the model. So are the ones where
  the wording matters: production use, standards, things never measured, requests to change the lab.
- For the rest the model rewrites the paragraph that was found. ``added`` stops any sentence that brings in a number, an
  explanation in brackets, a 'not' or a 'faster' the paragraph does not have, and the paragraph itself is shown instead.

- When the code is not sure what was meant, ``understand`` lets the model pick one of the questions in ``INTENTS``. It answers
  with a number, so it can only choose among answers we wrote. Chitti says how it understood the question, or asks.
- When something does not work, ``live_lab.doctor`` looks at the lab (``Answer.trouble``).

The robot only reads. Nothing here can change the lab, start a job or delete a file. No Streamlit imports.
"""

from __future__ import annotations

import json
import math
import os
import re
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

import pandas as pd

from live_lab import compare, compare_hub, doctor, lab_guide, offline_job
from live_lab import glossary as gl
from live_lab import suite as suite_mod
from cipherops import evolution

ROOT = Path(__file__).resolve().parents[2]
NAME = "Chitti"
MAX_QUESTION = 700       # long enough to paste an error message
LAB_NOW = "the lab, as it is now"


@dataclass(frozen=True)
class Answer:
    """What the robot knows about one question. ``fixed`` answers are shown as they are, without the model."""
    facts: tuple[str, ...]
    source: str = ""
    page: tuple = ()          # (mode, step or None, settings) of the page that shows it
    fixed: bool = False
    found: bool = True
    sure: bool = True         # False: only a word or two matched, so the model may know better what was meant
    trouble: bool = False     # something does not work: ``live_lab.doctor`` should look at the lab
    key: str = ""             # the topic it came from

    @property
    def text(self) -> str:
        return " ".join(self.facts)

    @property
    def closest(self) -> str:
        """The facts themselves, for when the model could not be trusted to put them into words."""
        return self.text if self.fixed else f"This is the closest I found: {self.text}"


# ─────────────────────────── the local model ───────────────────────────

def enabled() -> bool:
    return os.environ.get("CIPHEROPS_BOT", "1") != "0"


def base_url() -> str:
    """Where Ollama listens. ``OLLAMA_HOST`` is also the server's own setting, so 0.0.0.0 means this computer."""
    host = os.environ.get("OLLAMA_HOST", "").strip().rstrip("/") or "127.0.0.1:11434"
    if "://" not in host:
        host = "http://" + host
    if not re.search(r":\d+$", host):
        host += ":11434"
    return host.replace("//0.0.0.0", "//127.0.0.1")


def find_model(timeout: float = 0.6) -> str | None:
    """The model to use, or None when Ollama is not running or has no suitable model on this computer."""
    try:
        with urllib.request.urlopen(base_url() + "/api/tags", timeout=timeout) as r:
            names = [str(m["name"]) for m in json.load(r).get("models", [])]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    wanted = os.environ.get("CIPHEROPS_BOT_MODEL", "").strip()
    if wanted:
        return next((n for n in names if n in (wanted, f"{wanted}:latest")), None)
    names = [n for n in names if "embed" not in n and not n.endswith("cloud")]  # cloud models are not local
    return next((n for n in names if n.startswith("llama3.2")), names[0] if names else None)


# A small model asked to answer uses what it half remembers; asked to pick from a note, it stays with the note.
SYSTEM = ("You pick the part of a note that answers a question. Reply with one or two short sentences, using the note's own "
          "words. Add nothing that is not in the note.")


def pick(model: str, task: str, options: list[str], shots: tuple[tuple[str, int], ...], text: str,
         timeout: float = 60.0) -> list[tuple[int, float]]:
    """Let the model choose one of ``options``. Returns (index, how sure it is from 0 to 1), the best first, or [] when it fails.

    It answers with a number and nothing else, so whatever it thinks, it can only point at something we wrote ourselves."""
    system = f"{task} Reply with its number only.\n\n" + "\n".join(f"{i}. {o}" for i, o in enumerate(options, 1))
    talk = [{"role": r, "content": str(c)} for q, n in shots for r, c in (("user", q), ("assistant", n))]
    body = {
        "model": model, "stream": False, "keep_alive": "3m", "logprobs": True, "top_logprobs": 12,
        "messages": [{"role": "system", "content": system}, *talk, {"role": "user", "content": text}],
        "options": {"temperature": 0, "num_predict": 3, "num_ctx": 2048},
    }
    req = urllib.request.Request(base_url() + "/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            reply = json.load(r)
        said = reply["message"]["content"].strip()
        tokens = (reply.get("logprobs") or [{}])[0].get("top_logprobs") or [{"token": said, "logprob": -0.7}]  # an older Ollama
        return [(int(x["token"]) - 1, math.exp(x["logprob"])) for x in tokens
                if x["token"].strip().isdigit() and 0 < int(x["token"]) <= len(options)]
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return []


def stream(model: str, question: str, facts: tuple[str, ...], timeout: float = 90.0) -> Iterator[str]:
    """The model's answer, piece by piece. Closing the generator also stops the model."""
    body = {
        "model": model, "stream": True, "keep_alive": "3m",
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": f"Question: {question}\nNote: {' '.join(facts)}\n"
                                                 "Answer in the note's own words:"}],
        "options": {"temperature": 0, "num_predict": 110, "num_ctx": 2048},
    }
    req = urllib.request.Request(base_url() + "/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for line in r:
            part = json.loads(line)
            if part.get("error"):
                raise OSError(part["error"])
            if piece := part.get("message", {}).get("content"):
                yield piece
            if part.get("done"):
                return


_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_WORD_NUMBERS = re.compile(r"\b(twice|double|triple|half|hundreds?|thousands?|millions?|billions?)\b", re.I)


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUMBER.findall(text)}


# Words that turn a sentence around. One of a group may stand for another, but the facts must have the group.
_TURNS = tuple(re.compile(rf"\b(?:{w})\b", re.I) for w in (
    r"not|no|never|none|cannot|can't|without|\w+n't", r"faster|quicker|shorter|fast|quick", r"slower|longer|slow|long",
    r"more|larger|bigger|higher|increas\w*|large|big|grows?", r"less|fewer|smaller|lower|reduc\w*|shr[iu]nk\w*|small|short",
    r"always|every|all|guarantee\w*", r"secure|safe|safer|unsafe|insecure|protect\w*", r"best|better|recommend\w*", r"worse|worst"))


def added(answer: str, facts: str, question: str = "") -> str:
    """What the answer says that the facts do not, or '' when nothing was found. A careful guess, not a proof: it looks at
    numbers, brackets, words that turn a sentence around, and how many of the words are new."""
    if new := _numbers(answer) - _numbers(facts):
        return f"number {sorted(new)[0]}"
    if new := {w.lower() for w in _WORD_NUMBERS.findall(answer)} - {w.lower() for w in _WORD_NUMBERS.findall(facts)}:
        return f"number {sorted(new)[0]}"
    for inside in re.findall(r"\(([^)]*)\)?", answer):
        if _norm(inside) not in _norm(facts):
            return f"brackets ({inside})"
    for turn in _TURNS:
        if (m := turn.search(answer)) and not turn.search(f"{facts} {question}"):
            return f"'{m.group()}'"
    if new := set(re.findall(r"\b[A-Z][A-Z0-9]{2,}\b", answer)) - set(re.findall(r"[A-Z][A-Z0-9]+", facts + question.upper())):
        return f"name {sorted(new)[0]}"
    words = _content(answer)
    have = set(_content(f"{facts} {question}"))
    new_words = [w for w in words if w not in have]
    return f"many new words ({', '.join(new_words[:4])})" if len(words) >= 8 and len(new_words) / len(words) > 0.4 else ""


def phrase(model: str, question: str, answer: Answer, stop: Callable[[], bool] = lambda: False) -> Iterator[str]:
    """The answer so far, growing. The last value is the one to keep.

    Each step is checked before it is shown. If the model adds something, gives up, says nothing or fails, the last value is
    the facts themselves."""
    said = ""
    pieces = stream(model, question, answer.facts)
    try:
        for n, piece in enumerate(pieces):
            said += piece
            done = said.rsplit(None, 1)[0] if not said[-1:].isspace() and " " in said else said  # drop a half-written word
            if added(done, answer.text, question) or (n % 12 == 0 and stop()):
                yield answer.closest
                return
            yield done
    except (OSError, ValueError):
        yield answer.closest
        return
    finally:
        pieces.close()
    said = said.strip()
    if said and said[-1] not in ".!?)":  # cut off by the length limit: keep the whole sentences
        ends = [m.end() for m in re.finditer(r"[.!?](?=\s)", said)]
        said = said[:ends[-1]] if ends else ""
    gave_up = re.search(r"\b(i don.?t know|do(es)? not (say|mention|answer|provide)|no information)\b", said, re.I)
    yield answer.closest if not said or gave_up or added(said, answer.text, question) else said


def busy() -> str:
    """What is being measured right now, or ''. The model must not use the CPU meanwhile."""
    if offline_job.is_running():
        return "an offline benchmark"
    return "a lab benchmark" if suite_mod.running_suite() else ""


# ─────────────────────────── hand-written answers ───────────────────────────

@dataclass(frozen=True)
class Topic:
    """One thing people ask. ``keys`` are phrases to look for; a phrase with several words counts for more.

    Every number in ``text`` must also be in the ``source`` document (tests/test_bot.py checks it)."""
    keys: tuple[str, ...]
    text: str
    source: str
    page: tuple = ()
    fixed: bool = False


_WHY, _MEASURE, _OPS = (("learn", None, {"learn_page": k}) for k in ("why", "measure", "ops"))
_ALGOS = ("compare", None, {"cmp_view": "algorithms"})
_UPDATES = ("compare", None, {"cmp_view": "evolution"})
_LEARN_MD, _SCOPE_MD = "docs/learn/README.md", "docs/scope-and-limits.md"
_FINDINGS_MD, _GUIDE_MD = "hackathon/feedback.md", "dashboard/live_lab/README.md"

TOPICS: dict[str, Topic] = {
    "mtl": Topic(
        ("mtl", "what is mtl", "merkle", "merkle tree", "merkle tree ladder", "ladder", "how does mtl work",
         "how mtl work", "explain mtl", "mtl mode"),
        "MTL means Merkle Tree Ladder. It puts every record set of a zone into one tree and signs only the top of the tree, "
        "called the ladder, once. Each DNS answer then carries a short path of hashes instead of a full signature. "
        "A resolver fetches the big signature once, keeps the ladder, and checks later answers with hashing alone.",
        _LEARN_MD, _WHY),
    "why_small": Topic(
        ("why is mtl small", "why mtl small", "why mtl answer small", "how does mtl reduce", "how does mtl shrink",
         "why does mtl help", "why use mtl", "why need mtl", "why we need mtl", "why dnssec need mtl", "how mtl help",
         "benefit of mtl", "advantage of mtl", "why less data", "why mtl fast", "why is mtl fast", "why so fast",
         "why is it fast"),
        "Plain SLH-DSA puts a full 7,856-byte signature on every answer, and has to make one for every record set. MTL makes "
        "one big signature for the whole zone, and each answer carries only a short path of hashes, at most 284 bytes for a "
        "zone of 10,005 record sets. That is why signing is faster and answers are smaller.",
        _LEARN_MD, _WHY),
    "slh_dsa": Topic(
        ("slh dsa", "what is slh dsa", "sphincs", "fips 205", "what is slh"),
        "SLH-DSA is a signature method that is expected to stay safe against quantum computers because it relies only on "
        "hashing. Its signatures are large, 7,856 bytes against 64 bytes for ECDSA P-256, and slow to make, about 0.6 s "
        "each on one core.",
        _LEARN_MD, _WHY),
    "dnssec": Topic(
        ("dnssec", "what is dnssec", "explain dnssec", "chain of trust", "rrsig", "what is an rrsig", "cache poisoning",
         "poisoning"),
        "DNSSEC adds a signature to DNS records, so a resolver can tell who wrote an answer and that nobody changed it. "
        "A forged reply has no valid signature and is dropped. DNSSEC does not hide or encrypt anything.",
        _LEARN_MD, _WHY),
    "quantum": Topic(
        ("quantum", "quantum computer", "quantum threat", "post quantum", "pqc", "why post quantum", "shor"),
        "A large quantum computer could work out the private key behind today's RSA and elliptic-curve keys, and then forge "
        "DNS answers that look valid. Replacing the algorithm everywhere takes years, so the replacement must be ready "
        "first. The catch is that quantum-safe signatures are large, and DNS answers have little room.",
        _LEARN_MD, _WHY),
    "packet_limit": Topic(
        ("1232", "packet size", "udp limit", "udp size", "fit in udp", "truncated", "truncation", "fragmented", "edns",
         "tcp retry", "why tcp", "big answer", "large answer"),
        "DNS answers normally travel in one UDP packet of up to 1,232 bytes. An answer with a plain SLH-DSA signature is "
        "about 6.5 times that limit, so it is cut short and asked for again over TCP, or split into pieces that are often "
        "dropped.",
        _LEARN_MD, _WHY),
    "downsides": Topic(
        ("downside", "drawback", "disadvantage", "cost of mtl", "trade off", "tradeoff", "what does mtl not solve",
         "limitation of mtl", "problem with mtl", "when is mtl worse", "when mtl worse", "is mtl always better",
         "weakness"),
        "MTL moves the cost, it does not remove it. A resolver that does not have the ladder yet pays more than plain "
        "SLH-DSA, once. Every change to the zone needs a new signed ladder, so zones that change often gain less. "
        "Every record ever added stays in the tree, so it only grows.",
        _LEARN_MD, _UPDATES),
    "two_paths": Topic(
        ("offline and simulated", "offline vs simulated", "difference between offline and simulated", "two benchmark",
         "why two", "why two benchmark", "what is the offline benchmark", "offline benchmark", "what is the simulated lab",
         "simulated lab", "dns testbed", "what is the dns testbed", "testbed", "offline and lab", "offline vs lab", "two track", "two mode"),
        "The offline benchmark times only the cryptography, on one dedicated core with no network. The DNS testbed runs "
        "real DNS servers and a checking resolver in containers, and counts real packets. The first answers how much work "
        "the signatures are. The second answers what a resolver sees.",
        _SCOPE_MD, _MEASURE),
    "mixing": Topic(
        ("compare offline with lab", "compare offline to lab", "compare offline timing", "offline faster than lab",
         "offline number and lab number", "combine offline", "mix offline", "add offline", "compare offline and simulated",
         "offline against lab", "compare the offline", "offline result with lab", "offline result with simulated"),
        "I keep those two apart. The offline benchmark and the DNS testbed use different library versions, so their "
        "timings must never be put side by side as one result. Ask me about one of them at a time and I'll show you its "
        "numbers.",
        _SCOPE_MD, _MEASURE, fixed=True),
    "production": Topic(
        ("production", "production ready", "ready for production", "use in production", "deploy on the internet",
         "real internet", "real world use", "use this on my server", "should i deploy", "should i switch", "safe to use",
         "go live", "use it today", "can i use this", "roll it out", "roll this out", "for our customers", "to customers"),
        "No, this is not for production. It measures how published libraries behave; it is not a security proof and not a "
        "production DNSSEC product. The MTL documents are still drafts and the algorithm numbers are lab placeholders, so "
        "nothing here belongs on the Internet yet.",
        _SCOPE_MD, _MEASURE, fixed=True),
    "invented": Topic(
        ("did you invent", "you invent", "new algorithm", "own algorithm", "who invented", "who made mtl", "verisign",
         "endorsed by verisign", "affiliated", "who created mtl"),
        "We did not invent MTL or any cryptography. We measure Verisign's published MTL libraries as they are, and our "
        "numbers are ours: they are not Verisign's and not a product comparison.",
        _SCOPE_MD, _MEASURE, fixed=True),
    "secure": Topic(
        ("is it secure", "is mtl secure", "security proof", "proven secure", "can it be hacked", "is it safe",
         "is mtl safe"),
        "We can't tell you that from this project. It measures time and size; it is not a security proof. What we did check "
        "is that tampered signatures are rejected, and we wrote down one library behaviour worth knowing: the first two "
        "bytes of a short MTL signature are not protected.",
        _FINDINGS_MD, _MEASURE, fixed=True),
    "standard": Topic(
        ("ietf", "rfc", "standard", "is mtl a standard", "internet draft", "draft status", "standardised", "standardized",
         "iana", "algorithm number"),
        "MTL is not a standard yet. The documents that describe it are individual Internet-Drafts; none is an RFC or adopted "
        "by an IETF working group, and no DNSSEC algorithm number is assigned. We last checked on 30 October 2026.",
        _LEARN_MD, _WHY, fixed=True),
    "not_measured": Topic(
        ("ml dsa", "mldsa", "dilithium", "falcon", "fn dsa", "kyber", "ml kem", "xmss", "lms", "mayo", "sqisign"),
        "I have no measured results for that algorithm, so I won't guess. Our measurements cover SLH-DSA-SHA2-128s with and "
        "without MTL, next to RSA-2048, ECDSA P-256 and Ed25519. Measuring ML-DSA with MTL is on our list of next steps.",
        _FINDINGS_MD, _ALGOS, fixed=True),
    "findings": Topic(
        ("finding", "what did you find", "issue found", "bug found", "interop", "interoperability", "upstream",
         "what went wrong", "problem found", "problem did you find", "issue did you find", "bug did you find"),
        "We wrote down four findings. The newer Verisign resolver answers SERVFAIL for plain SLH-DSA. The older one fails "
        "when a parent zone uses separate KSK and ZSK keys with MTL. The first two bytes of a short MTL signature are not "
        "authenticated. And a cold resolver fetches several full signatures near the root.",
        _FINDINGS_MD, (), fixed=True),
    "servfail": Topic(
        ("servfail", "why servfail", "serv fail", "latest stack", "latest profile", "validation fail", "query fail",
         "lookup fail", "dig fail", "bogus"),
        "If every lookup for plain SLH-DSA returns SERVFAIL on the latest stack, that is a known limitation of that "
        "stack's resolver, not your mistake. Use the draft06 stack for the lab: there the resolver can check all three "
        "algorithms. SERVFAIL with MTL and separate KSK and ZSK keys is also known on draft06; a single CSK per zone "
        "avoids it, and so does the lab version Newest Verisign (Nov 2026).",
        _FINDINGS_MD, ("simulated", "live", {})),
    "stacks": Topic(
        ("stack", "draft06", "stack profile", "which stack", "latest or draft06", "draft06 or latest", "which version"),
        "There are two pinned sets of software. The offline benchmark uses latest, with the final FIPS 205 form of SLH-DSA. "
        "The DNS testbed uses draft06, an older form with the same sizes, because only there does the resolver check all "
        "three algorithms.",
        _SCOPE_MD, ("simulated", "live", {})),
    "greyed": Topic(
        ("button greyed", "button disabled", "greyed out", "grayed out", "button not working", "cannot click",
         "can not click", "can t click", "sign zones disabled", "start disabled", "button is grey", "button gray", "busy"),
        "Buttons turn grey while a benchmark, an image build or a signing job is running, because it owns the lab or the CPU. "
        "Wait for it or cancel it. If Sign zones or Start is grey with nothing running, the lab images are missing or do "
        "not match: open Manage images and build or pull them.",
        "docs/getting-started.md", ("setup", None, {})),
    "run_offline": Topic(
        ("how do i run the offline", "how to run the offline", "run offline", "start offline", "run a benchmark",
         "run the benchmark", "start a benchmark", "how to benchmark", "run benchmark", "quick check", "full run",
         "how long does the benchmark take", "how long benchmark take"),
        "Open Offline benchmark, pick Quick check or Full run, and press the run button. Quick check uses 20, 60 and 200 "
        "names with 3 runs. The full run uses 50, 500 and 5,000 names with 10 runs and takes about 5 hours. It keeps going "
        "in the background if you leave the page.",
        _GUIDE_MD, ("offline", "run", {})),
    "run_lab": Topic(
        ("how do i start the lab", "how to start the lab", "start the lab", "use the lab", "sign zone", "sign the zone",
         "how to sign", "how do i query", "send a query", "how to dig", "run a lookup", "make a lookup", "see packet",
         "view packet", "capture packet", "how to run this thing", "how do i use this", "where do i begin", "where do i start"),
        "Open DNS testbed. On Prepare, choose a zone size and the algorithms, press Sign zones, then Start. After that, "
        "Query lets you send lookups, switch the algorithm, empty the cache and look at the packets. Choose the Small zone "
        "size the first time.",
        _GUIDE_MD, ("simulated", "live", {})),
    "compare_how": Topic(
        ("how do i compare", "how to compare", "compare page", "compare two run", "compare run", "run against run",
         "side by side"),
        "Open Compare. It has three views: algorithms side by side, one run against another, and zone updates. Pick a "
        "saved run on the left and it draws the charts and the table. It needs at least one finished benchmark.",
        _GUIDE_MD, _ALGOS),
    "adopt_how": Topic(
        ("adopt", "adoption", "own dns server", "my own server", "powerdns", "plugin", "use other algorithm",
         "bring my own"),
        "Open Adoption. It lists ready-made setups you can run yourself, on Verisign's DNS servers or PowerDNS, and shows "
        "where another algorithm, DNS server or draft can be plugged in.",
        _GUIDE_MD, ("adopt", None, {})),
    "statistics": Topic(
        ("confidence", "confidence interval", "how many trial", "how many run", "statistics", "reliable", "accurate",
         "trust the number", "trust these number", "can i trust", "noise", "median", "a a control", "aa control", "how accurate", "how sure",
         "are the number real", "real number", "fake"),
        "Every timing is the median of repeated runs, with a range that holds the true median. The full run has 10 trials, "
        "so that range covers it about 98% of the time; a quick run has 3 trials and covers 75%. We also run one "
        "algorithm against itself to see how much is only noise.",
        _SCOPE_MD, _MEASURE),
    "extrapolated": Topic(
        ("extrapolated", "estimated", "is the large zone measured", "large zone measured", "sampled", "really measured"),
        "One number is worked out from a sample: plain SLH-DSA signing on the large zone. Signing all of it takes too long, "
        "so we time 1,000 record sets spread across the zone and scale up, and we always label it as extrapolated. MTL was "
        "measured on the whole zone.",
        "docs/methodology.md", _MEASURE),
    "operator": Topic(
        ("operator", "dns operator", "as an operator", "what should an operator", "what changes for", "isp", "registry",
         "my zone", "who should care", "who benefits", "is it for me", "when should i use mtl", "when to use mtl",
         "when is mtl good"),
        "For an operator, MTL helps most with large zones that do not change every minute: the zone is signed once and most "
        "answers stay small. It helps least when records change all the time, because each change needs a new ladder and "
        "resolvers fetch the full signature more often. This is a lab result, not advice to deploy it today.",
        _LEARN_MD, _OPS),
    "project": Topic(
        ("what is this", "what is this project", "what is cipherops", "cipherops", "what does this do", "about this",
         "about the project", "what is this dashboard", "purpose", "ps 036", "ps036", "problem statement",
         "explain this project", "what is this lab", "goal"),
        "CipherOps measures one question: what changes for DNSSEC when quantum-safe signatures use Merkle Tree Ladders? "
        "It compares SLH-DSA with and without MTL for signing time, checking time, answer size and cache size, first in a "
        "quiet offline benchmark and then in a lab with real DNS servers.",
        _SCOPE_MD, _WHY),
    "no_ladder": Topic(
        ("not have the ladder", "without the ladder", "no ladder", "miss the ladder", "missing ladder", "ladder missing",
         "old ladder", "first lookup", "first query", "cold resolver"),
        "A resolver that does not have the ladder yet asks for the full signature, about 8.7 KB, checks it and keeps the "
        "ladder. That first answer costs more than plain SLH-DSA. After that, answers only need hashing.",
        _LEARN_MD, _WHY),
    "software": Topic(
        ("nsd", "unbound", "ldns", "which dns server", "what dns server", "which resolver", "what resolver", "software used",
         "what software", "which software", "docker", "need docker"),
        "The DNS testbed runs Verisign's MTL versions of three known tools in Docker: ldns signs the zones, NSD serves them, "
        "and Unbound is the resolver that checks the signatures. You need Docker for everything except Learn and looking at "
        "saved results.",
        _GUIDE_MD, ("simulated", "live", {})),
    "keys": Topic(
        ("ksk", "zsk", "csk", "key scheme", "key signing key", "zone signing key", "combined signing key"),
        "A CSK is one combined key that signs everything in a zone; it is what the lab uses. The other way is two keys: a KSK "
        "that signs the keys and a ZSK that signs the records. With MTL on the draft06 stack, two keys make the resolver "
        "reject the child zone, so keep the single CSK there.",
        _FINDINGS_MD, ("simulated", "live", {})),
    "networks": Topic(
        ("which network", "what network", "network profile", "choose network", "lan wan", "lossy", "packet loss"),
        "The lab has three network settings. LAN adds no delay. WAN adds delay on the way to each group of servers. Lossy adds "
        "delay and lost packets on the resolver's queries.",
        "dashboard/live_lab/glossary.py", ("simulated", "benchmark", {})),
    "open_source": Topic(
        ("open source", "license", "licence", "source code", "github", "mit license", "can i copy"),
        "Yes. The code is on GitHub under the MIT License, so you can run it and change it. The libraries it builds from keep "
        "their own licences; they are listed in the third-party notices.",
        "LICENSE", (), fixed=True),
    "elsewhere": Topic(
        ("aws", "codespace", "run in the cloud", "run this in codespace", "ec2", "my own copy", "run it myself", "install",
         "how to install", "requirement", "how do i run this", "set this up on", "server of my own"),
        "You can run your own copy on your computer, on AWS or in GitHub Codespaces. You need git, Docker, and Python 3.11 or "
        "newer for the dashboard. Install requirements-dashboard.txt with pip, then start the app with Streamlit.",
        "docs/getting-started.md", ("setup", None, {})),
    "one_core": Topic(
        ("why one core", "one core", "single core", "why one cpu", "why pin", "pinned core", "dedicated core"),
        "The offline benchmark runs on one dedicated core so that nothing else on the computer shares it. That keeps the "
        "timings steady and makes two runs comparable. The lab is different: its containers share all the CPUs, so its "
        "timings are only indicative.",
        _SCOPE_MD, _MEASURE),
    "how_measured": Topic(
        ("how is signing time measured", "how is time measured", "how do you measure", "how did you measure",
         "how is it measured", "how is verification measured", "how is signing measured", "how are they measured"),
        "Each signing and checking call of the library is timed on its own, on one dedicated core with no network. Every "
        "trial runs all the algorithms in a shuffled order, after a warm-up that is thrown away. For MTL the whole zone's "
        "work is counted: building the tree, the one big signature, and the short signature for every record set.",
        "docs/methodology.md", _MEASURE),
    "gate": Topic(
        ("go no go", "no go", "gate", "preflight"),
        "Before any timing, a go/no-go gate checks that the cryptography really works: signatures must verify, and tampered "
        "ones must be rejected. If a check fails, the run stops with NO-GO and produces no numbers.",
        "docs/getting-started.md", ("offline", "run", {})),
    "delete_how": Topic(
        ("how do i delete", "how to delete", "how do i reset", "how to reset", "how do i clear", "how to clear",
         "how do i remove", "how to remove", "how to clean", "free space"),
        "Open Reset with the red button in the sidebar of Home. Tick only what you want to clear, such as captures, "
        "signed zones or saved runs. Deleted runs do not come back. I can't press it for you.",
        _GUIDE_MD, ("reset", None, {})),
    "simple": Topic(
        ("like i m five", "like i m 5", "like i am five", "like i am 5", "simple word", "simple term", "in simple",
         "for a beginner", "for dummies", "eli5", "i don t understand", "i do not understand", "layman", "for a child"),
        "Think of a class photo day. Without MTL, a guard writes a long official letter for every single child. With MTL, the "
        "guard writes one long letter for the whole class, and each child carries a small ticket that proves they are on "
        "that letter. The letters are the big quantum-safe signatures; the tickets are what travels in each DNS answer.",
        _LEARN_MD, _WHY, fixed=True),
    "team": Topic(
        ("team", "who built this", "who made this", "who made you", "who created this", "who built you", "author", "hackathon",
         "cipherops team"),
        "I was built by team CipherOps, A3-PS036-TC161, for the AIORI hackathon. Their problem statement, PS-036, asks what "
        "MTL changes for DNSSEC, and this dashboard is how they measured it.",
        "", (), fixed=True),
    "fast_repeat": Topic(
        ("second lookup", "second query", "second time fast", "second one fast", "repeat lookup", "same query again"),
        "That is normal. The first lookup makes the resolver ask the root, the TLD and the leaf server and check every "
        "signature. It keeps the answer in its cache, so the second lookup comes straight from there. Press Flush cache in "
        "Query to see the slow first lookup again.",
        _GUIDE_MD, ("simulated", "live", {}), fixed=True),
    "safe_lab": Topic(
        ("does this touch the internet", "leave my machine", "real domain", "internet traffic", "isolated",
         "is the lab isolated", "affect real dns"),
        "Lab traffic stays on this machine. The offline benchmark runs with no network at all, the DNS testbed uses a "
        "private Docker network, and the zones use reserved names, not real domains.",
        _SCOPE_MD, ("simulated", "live", {})),
    "chitti": Topic(
        ("who are you", "what are you", "your name", "are you ai", "are you a robot", "which model", "what model",
         "how do you work", "what can you do", "help", "what can i ask", "ollama", "chatgpt", "llama", "chitti",
         "do you send data", "is this private", "my question go"),
        f"I'm {NAME}, the robot who climbs Merkle ladders. I look things up in this project's own results and documents, and "
        "a small AI model on this computer puts them into words. If something in the lab fails, ask me why and I'll take a look. Your questions stay here. I only read: I can't change the "
        "lab, and I don't make up numbers.",
        "", (), fixed=True),
}

# What people ask, for the model to choose from: the question as Chitti repeats it, and the wider wording the model reads.
# The key is a topic above, or one of the four that depend on this computer: lab_now, switch, trouble and numbers.
INTENTS: dict[str, tuple[str, str]] = {
    "run_lab": ("How do I use the lab?", "How do I start, run or use this? What do I click first? How do I send a lookup or see packets?"),
    "lab_now": ("What is running in the lab now?", "What is running, signed or ready to test in the lab right now?"),
    "switch": ("How do I switch the algorithm?", "How do I switch to another algorithm (other crypto) and try it?"),
    "trouble": ("Something is not working", "Something is broken, failing, red, hanging, gives no answer or shows an error. Help me fix it."),
    "greyed": ("Why is a button grey?", "Why is a button grey, so that I cannot press it?"),
    "numbers": ("How much does MTL save?", "How much does MTL save? Show the results and numbers."),
    "fast_repeat": ("Why is the second lookup faster?", "Why is the second lookup much faster than the first?"),
    "project": ("What is this project?", "What is this project or dashboard for?"),
    "simple": ("Explain it in simple words", "Explain it in very simple words, for a beginner."),
    "mtl": ("What is MTL?", "What is MTL? What is the ladder, or the tree?"),
    "why_small": ("Why are MTL answers smaller?", "Why are MTL answers smaller and signing faster?"),
    "no_ladder": ("What if the resolver has no ladder yet?", "What does a resolver do when it does not have the ladder yet?"),
    "slh_dsa": ("What is SLH-DSA?", "What is SLH-DSA and why are its signatures large?"),
    "dnssec": ("What is DNSSEC?", "What is DNSSEC and why sign DNS?"),
    "quantum": ("Why quantum-safe signatures?", "Why do we need quantum-safe signatures at all?"),
    "packet_limit": ("What if an answer is too big for one packet?", "What happens when an answer is too big for one packet?"),
    "downsides": ("What are the downsides of MTL?", "What are the disadvantages of MTL?"),
    "operator": ("When should an operator use MTL?", "When should a DNS operator or company use MTL?"),
    "production": ("Is this ready for production?", "Can we put this in production, on our real servers, for our company or customers?"),
    "secure": ("Is MTL secure?", "Is MTL secure? Can it be attacked or hacked?"),
    "standard": ("Is MTL a standard?", "Is MTL an official standard, approved by the IETF, an RFC?"),
    "invented": ("Who invented MTL?", "Who invented MTL? Did you make this cryptography yourselves?"),
    "statistics": ("Can I trust the numbers?", "Are the measurements accurate? Can I trust them?"),
    "two_paths": ("Offline benchmark or DNS testbed?", "What is the difference between the offline benchmark and the DNS testbed?"),
    "run_offline": ("How do I run the offline benchmark?", "How do I run the offline benchmark (the big test), and how long does it take?"),
    "compare_how": ("How do I compare two runs?", "How do I compare two runs or algorithms side by side?"),
    "adopt_how": ("Can I plug in my own DNS server?", "How do I plug in my own DNS server software, such as PowerDNS?"),
    "elsewhere": ("How do I install my own copy?", "How do I install my own copy, on AWS or another computer?"),
    "delete_how": ("How do I delete old data?", "How do I delete old data and free space?"),
    "safe_lab": ("Does the lab touch the real Internet?", "Does the lab touch the real Internet or my real domains?"),
    "open_source": ("Is it open source?", "Is it free and open source? What is the licence?"),
    "team": ("Who built this?", "Who are the people that built this?"),
    "chitti": ("Who is Chitti?", "Who is this robot, and where do my questions go?"),
    "off_topic": ("Something else", "Anything else: weather, sport, news, shopping, songs, general knowledge, sums."),
}
_PICK_TASK = ("A visitor of a DNSSEC lab dashboard asks something in casual words. Pick the question from the list that means the "
              "same.")
_PICK_SHOTS = tuple((q, 1 + list(INTENTS).index(k)) for q, k in (
    ("how do i get going", "run_lab"), ("is it up?", "lab_now"), ("i keep getting errors", "trouble"),
    ("who is the best footballer", "off_topic"), ("show me the gains", "numbers"), ("what are those merkle things", "mtl"),
    ("tell me a story", "off_topic"), ("let me test a different signature", "switch"), ("can our bank use it", "production"),
    ("3*7", "off_topic")))
SURE = 0.6       # below this, Chitti asks which one was meant instead of answering


def understand(model: str, question: str) -> list[tuple[str, float]]:
    """The questions in ``INTENTS`` that this one may mean, the likeliest first, or [] when the model cannot say."""
    found = pick(model, _PICK_TASK, [text for _, text in INTENTS.values()], _PICK_SHOTS, question[:240])
    return [(list(INTENTS)[i], p) for i, p in found]


def guess_problem(model: str, e: doctor.Evidence) -> doctor.Diagnosis | None:
    """What the model thinks an unknown message means, marked as a guess, or None when it is not sure either."""
    message = doctor.needs_a_guess(e)
    if not message:
        return None
    return doctor.guess(e, pick(model, doctor.GUESS_TASK, doctor.GUESS_OPTIONS, doctor.GUESS_SHOTS, message[-600:]))


def answer_intent(key: str, lab: lab_guide.State | None = None) -> Answer:
    """The answer to one of ``INTENTS``, always shown as written."""
    if key == "trouble":
        return Answer(("Let me look at the lab.",), fixed=True, trouble=True, key=key)
    if key == "numbers":
        return replace(_offline_facts("", ["sign_s", "wire_bytes"], []), key=key)
    if key in ("lab_now", "switch"):
        if lab is None:
            return replace(_from_topic(TOPICS["run_lab"], fixed=True), key=key)
        now = lab_guide.answer("which algorithms are signed", lab) if key == "switch" else lab_guide.note(lab).text
        return Answer((now,), LAB_NOW, ("simulated", "live", {}), fixed=True, key=key)
    if key not in TOPICS:
        return unknown()
    return replace(_from_topic(TOPICS[key], fixed=True), key=key)


def settle(answer: Answer, guesses: list[tuple[str, float]],
           lab: lab_guide.State | None = None) -> tuple[Answer, str, tuple[str, ...]]:
    """Put together what the code found and what the model thinks was meant: (answer, how the question was understood or '',
    other ``INTENTS`` to offer as buttons).

    With no clear favourite there is no answer, only the buttons. A guess is never given as if it were certain."""
    if not guesses or (guesses[0][0] == answer.key and answer.found):
        return answer, "", ()
    top, p = guesses[0]
    others = tuple(k for k, x in guesses if k != "off_topic" and x >= 0.04)
    if top == "off_topic" and p >= SURE and answer.key == "follow_up":
        return unknown(), "", ()  # a new subject, not a question about the last answer
    special = answer.found and answer.key not in INTENTS  # a paragraph or a number: the list may not have this question at all
    if (top == "off_topic" and p >= SURE) or p < 0.2 or not others or (special and p < 0.9):
        return answer, "", others[:2] if special else ()
    if top != "off_topic" and p >= SURE:
        return answer_intent(top, lab), INTENTS[top][0], tuple(k for k in others if k != top)[:2]
    if answer.found and answer.key in INTENTS and answer.key not in others:
        others = (answer.key, *others)
    return Answer(("I'm not sure what you mean. Is it one of these?",), fixed=True, key="which"), "", others[:3]


SMALL_TALK = (
    (r"(hi+|hey+|hello+|yo|namaste|good (morning|afternoon|evening))( there| chitti| robot| bot)?",
     f"Beep boop, hello! I'm {NAME}. Ask me what MTL saves, why signatures got so big, or what is on this page."),
    (r"(thanks?|thank you|thx|great|nice|cool|awesome|ok(ay)?|good( job)?|wow)( so much| a lot| chitti| robot)?",
     "My antenna is blushing. Ask me another one!"),
    (r"(bye+|goodbye|see you|good night)( chitti| robot)?", "Bye! I'll be down here in the corner, polishing my bolts."),
    (r"(tell me a joke|joke|make me laugh|say something funny)",
     "Why did the DNS answer take the ladder? Its signature was too fat for the packet."),
)

# What each page is for, shown for "what is on this page?".
PAGE_NOTES = {
    "home": ("This is Home. Learn explains the idea in short animations. DNS testbed runs real DNS servers. Offline "
             "benchmark times the cryptography alone. Compare shows what MTL saves. Adoption, in the middle, lists setups you "
             "can run yourself."),
    "learn": ("This page has three short animations: why post-quantum DNSSEC is hard and how MTL can help, what we measure, and what a DNS operator does step "
              "by step. Pick one on the left, click inside it, and use the arrow keys."),
    "offline": ("This is the offline benchmark. Run times signing and checking for every algorithm on one dedicated core with "
                "no network. Results shows the tables and charts of a finished run."),
    "simulated": ("This is the DNS testbed: real DNS servers from root to leaf, and a resolver that checks signatures. Live "
                  "lab lets you sign zones and send lookups. Benchmark measures everything in one go."),
    "compare": ("This page compares saved results. Pick a run and a zone size on the left. The cards say how much less time "
                "or data the second algorithm needs, and the charts show the same in real units. Lower is better "
                "everywhere."),
    "adopt": ("This page lists ready-made MTL setups you can run yourself, on Verisign's DNS servers or PowerDNS, and where "
              "other algorithms or servers can be plugged in."),
    "setup": ("This page shows the pinned Docker images this node needs. Build or pull them here, then check that they match "
              "before you run anything."),
    "reset": ("This page clears saved runs, signed zones and captures. It deletes only what you tick, but deleted runs do not "
              "come back, so look twice."),
}
_WHAT_IS_THIS = re.compile(r"what (is|s) (this|it|that)( about| for)?|what am i looking at here")
_PAGE_Q = re.compile(r"\b((this|current) (page|screen|tab|view)|on (the |my )?screen|am i (looking at|seeing)|where am i|"
                     r"what (do|can) i do here|what is here|what s here|(am i )?looking at)\b")

SUGGESTIONS = {
    "home": ("What is MTL?", "How much faster is signing with MTL?", "What are the downsides of MTL?"),
    "learn": ("Why are MTL answers smaller?", "Why do we need post-quantum DNSSEC?", "Is MTL a standard?"),
    "offline": ("How much faster is signing with MTL?", "How do I run the offline benchmark?", "Can I trust the numbers?"),
    "simulated": ("What happens if I press Start?", "Which algorithms can I query?", "Why do I get SERVFAIL?"),
    "compare": ("What is on this page?", "How does MTL compare with ECDSA?", "Is the large zone really measured?"),
    "adopt": ("What is on this page?", "When should an operator use MTL?", "Is this ready for production?"),
    "setup": ("What is on this page?", "Which stack should I use?", "Why is a button greyed out?"),
    "reset": ("What is on this page?", "What is MTL?", "What did you find?"),
}


# ─────────────────────────── matching words ───────────────────────────

_STOP = set("a an and are as at be been but by can could did do does for from get give had has have how i if in into is it "
            "its just like many me more most much my not of on one or our please say should so some tell than that the "
            "their them then there these they this those to too u up us use used using very was we were what when where "
            "which who why will with would you your about explain show mean s t re also any all out difference between meaning".split())


def _stem(w: str) -> str:
    """Just enough to let 'signing', 'signed' and 'signs', or 'answer' and 'answers', meet in one form."""
    while (base := _cut(w)) != w:
        w = base
    return w


def _cut(w: str) -> str:
    for end in ("ies", "ing", "ed", "er", "es", "s"):
        if w.endswith(end) and len(w) - len(end) >= 3 and not w.endswith(("ss", "us", "is")):
            base = w[:-len(end)] + ("y" if end == "ies" else "")
            return base[:-1] if len(base) > 3 and base[-1] == base[-2] and base[-1] not in "ls" else base
    return w


def _norm(text: str) -> str:
    """Lower case, no punctuation; names such as SLH-DSA and 'go/no-go' stay one word."""
    words = " ".join(re.findall(r"[a-z0-9]+", re.sub(r"(?<=\d),(?=\d)", "", text.lower())))
    return re.sub(r"\b(slh|ml|fn|ed|p) (dsa|kem|25519|256)\b", r"\1\2", words)


def _stems(text: str) -> list[str]:
    return [_stem(w).rstrip("e") or w for w in _norm(text).split()]


def _filler(words: list[str]) -> list[str]:
    """Words without the little ones that change between two ways of asking the same thing."""
    return [w for w in words if w not in {"a", "an", "th", "is", "ar", "do", "it", "this", "pleas", "ther"}]


def _has(words: list[str], phrase_words: list[str]) -> bool:
    n = len(phrase_words)
    return n > 0 and any(words[i:i + n] == phrase_words for i in range(len(words) - n + 1))


_ASKING = {"what", "why", "how", "who", "when", "wher", "which", "can", "i", "about"}
_EVERYWHERE = {"mtl", "merkl", "ladd", "dnssec", "slhdsa"}  # in most questions here, so alone they say little


def _topic_score(words: list[str], topic: Topic) -> float:
    """The squared length of the longest matching phrase, and a little for every other one."""
    sizes = []
    for phrase_words in (_filler(_stems(k)) for k in topic.keys):
        if set(phrase_words) <= _ASKING or not _has(words, phrase_words):
            continue
        sizes.append(0.5 if set(phrase_words) <= _EVERYWHERE else len(phrase_words) ** 2)
    return max(sizes) + 0.1 * len(sizes) if sizes else 0.0


def best_topic(question: str) -> tuple[str | None, float]:
    words = _filler(_stems(question))
    scores = {k: _topic_score(words, t) for k, t in TOPICS.items()}
    key = max(scores, key=scores.get)
    return (key, scores[key]) if scores[key] > 0 else (None, 0.0)


def _clear(question: str, topic: Topic) -> bool:
    """The phrases that matched are most of what was asked, not two words in the middle of another question."""
    words, asked = _filler(_stems(question)), set(_content(question))
    hit = {w for k in topic.keys if _has(words, pw := _filler(_stems(k))) for w in pw}
    return not asked or len(asked & hit) >= len(asked) / 2


# ─────────────────────────── numbers from saved results ───────────────────────────

_ALGO_WORDS = (("mtl", r"\bmtl\b|merkle|ladder"), ("ecdsa-p256", r"\becdsa\b|\bp256\b|elliptic"),
               ("ed25519", r"\bed25519\b|\beddsa\b"), ("rsa-2048", r"\brsa\b"),
               ("slh-dsa", r"\bslh|\bsphincs|without mtl|plain"))
_METRIC_WORDS = (
    ("cold_p95_ms", r"latency|response time|slow tail|p95|p50|lookup time|lookups? (take|slow|fast)|round ?trip"),
    ("cache_bytes", r"\bcache|memory|\bram\b"),
    ("truncations", r"truncat|\btc\b|tcp|fallback"),
    ("verify_s", r"verif|validat|check(ing)? (time|signature)"),
    ("size_bytes", r"signature"),
    ("wire_bytes", r"answer|response|traffic|bandwidth|\bdata\b|bytes|\bwire\b|smaller|packet|\bsize\b"),
    ("sign_s", r"\bsign(s|ed|ing)?\b|faster|slower|speed|\bquick|how fast"),
)
_WANTS_NUMBER = re.compile(
    r"how (much|many|long|big|large|fast|slow|small)|\bnumber|\bresult|faster|slower|smaller|bigger|larger|\bsav(e|es|ing)|"
    r"\bcompar|\bversus\b|\bvs\b|\bbetter\b|\bworse\b|\btime\b|\bsize\b|\bmeasured?\b|\bdifference\b|\bgain|\bimprove|"
    r"what (is|was) the (signing|verif|response|cache|latency)|\blatency\b|\bmillisecond|\bsecond|\bbytes\b|\bspeed")
_LAB_WORDS = re.compile(r"\blab\b|simulat|resolver|\bwan\b|\blan\b|lossy|packet loss|latency|real (server|dns)|unbound|\bnsd\b")
_SIZE_WORD = {"small": 0, "medium": 1, "large": 2, "biggest": 2, "largest": 2, "smallest": 0}
_NAMES = re.compile(r"(\d+(?:\.\d+)?)\s*(k|thousand|m|million|billion)?\s*(?:names?|records?|domains?|rrsets?|entries)")


def asked_names(question: str) -> int | None:
    """The zone size in a question such as 'for 1 million names', as a number."""
    m = _NAMES.search(re.sub(r"(?<=\d),(?=\d)", "", question.lower()))
    if not m:
        return None
    mult = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "billion": 1e9}.get(m.group(2) or "", 1)
    return int(float(m.group(1)) * mult)


def _best_run(cat: list[dict], size: Callable[[dict], int]) -> dict | None:
    """The most repeated run, then the one with the largest zone, then the newest (the list is newest first)."""
    return max(cat, key=lambda e: (int(e.get("trials") or 0), size(e)), default=None)


def _value_fact(frame: pd.DataFrame, col: str, algos: list[str]) -> str:
    """'signing time: SLH-DSA 7.0 min, SLH-DSA + MTL 420 ms, so SLH-DSA + MTL is 1,002× faster than SLH-DSA'."""
    title, unit = compare_hub.ALL_METRICS[col]
    f = frame.set_index("key")
    algos = [a for a in algos if a in f.index and pd.notna(f.loc[a, col])]
    if not algos:
        return ""
    parts = ", ".join(f"{compare_hub.short(a)} {compare_hub.fmt_value(f.loc[a, col], unit)}" for a in algos)
    return f"{title}: {parts}"


def _gain_fact(ratio: float | None, col: str, base: str, cand: str) -> str:
    gain = compare_hub.fmt_gain(ratio, compare_hub.ALL_METRICS[col][1])
    if gain == "—":
        return ""
    a, b = compare_hub.short(cand), compare_hub.short(base)
    if gain == "same":
        return f"so {a} and {b} are about the same"
    size, word = gain.split(" ", 1)
    if word in ("less", "more"):
        noun = {"cache_bytes": "cache", "truncations": "cut-short answers"}.get(col, "data")
        verb = {"truncations": "causes"}.get(col, "needs")
        return f"so {a} {verb} {size} {word if col != 'truncations' or word == 'more' else 'fewer'} {noun} than {b}"
    return f"so {a} is {size} {word} than {b}"


def result_facts(question: str) -> Answer | None:
    """Numbers for a question about size or speed, taken from the best saved run, or None if it is not such a question.

    One source per answer: the offline benchmark, or the DNS testbed when the question is about the lab."""
    q = _norm(question)
    cols = [c for c, pat in _METRIC_WORDS if re.search(pat, q)]
    named = [a for a, pat in _ALGO_WORDS if re.search(pat, q)]
    if not _WANTS_NUMBER.search(q) or not (cols or named) or (q.startswith("how many") and not cols):
        return None
    # Words such as 'smaller', 'faster' or 'signature' only say what kind of number it is when another word says which.
    weak = (("wire_bytes", not re.search(r"response|traffic|bandwidth|\bdata\b|\bwire\b", q)),
            ("sign_s", not re.search(r"\bsign", q)), ("size_bytes", re.search(r"how long|\btime|fast|slow", q)))
    for col, drop in weak:
        if drop and col in cols and len(cols) > 1:
            cols.remove(col)
    lab = bool(_LAB_WORDS.search(q)) and "offline" not in q
    return _lab_facts(q, cols, named) if lab else _offline_facts(q, cols, named)


def _pair(named: list[str], mtl: str, frame: pd.DataFrame) -> tuple[str, str]:
    """(baseline, candidate): what was named, else plain SLH-DSA against MTL."""
    have = set(frame.key)
    keys = [{"mtl": mtl, "ecdsa-p256": "ecdsa", "rsa-2048": "rsa"}.get(a, a) if a not in have else a for a in named]
    keys = [k for k in dict.fromkeys(keys) if k in have]
    others = [k for k in keys if k != mtl]
    if len(others) >= 2 and mtl not in keys:
        return others[1], others[0]
    return (others[0] if others else "slh-dsa"), mtl


def _missing(named: list[str], frame: pd.DataFrame) -> str:
    """An algorithm the question names and this run does not have."""
    have = set(frame.key)
    alias = {"mtl": ("slh-dsa-mtl", "mtl"), "ecdsa-p256": ("ecdsa-p256", "ecdsa"), "rsa-2048": ("rsa-2048", "rsa")}
    return next((compare_hub.short(a) for a in named if not have & set(alias.get(a, (a,)))), "")


_NO_OFFLINE = Answer(("There is no finished offline benchmark on this computer yet, so I have no numbers to show. Run one "
                      "from Offline benchmark and ask me again.",), page=("offline", "run", {}), fixed=True)


def _best_offline(cat: list[dict] | None = None) -> dict | None:
    return _best_run(compare_hub.offline_catalogue(ROOT / "results") if cat is None else cat, lambda e: len(e["datasets"]))


def machine_facts() -> Answer:
    """What the numbers were measured on."""
    run = _best_offline()
    if run is None:
        return _NO_OFFLINE
    f = run["facts"]
    return Answer((f"The offline numbers I quote were measured on this processor: {f['CPU']}, pinned to core "
                   f"{f['Cores used'].strip('[]')}. The run had {f['Runs']} trials, zone sizes {f['Zone sizes']}, and the "
                   f"{f['Stack profile']} software stack with OpenSSL {f['OpenSSL'].removeprefix('openssl-')} and liboqs {f['liboqs']}.",),
                  f"offline run {run['id']}", ("offline", "results", {}), fixed=True)


def update_facts() -> Answer | None:
    """What one change to the zone costs, from the zone-updates experiment."""
    run = _best_offline(compare_hub.evolution_catalogue(ROOT / "results"))
    if run is None:
        return None
    frames = compare_hub.load_offline(run["path"]).frames
    cost = evolution.update_cost(frames["evolution"], frames["evolution_direct"])
    cost = cost[cost["dataset"] == run["datasets"][-1]].sort_values("k")
    if cost.empty:
        return None
    facts = [f"Zone updates, {run['datasets'][-1]} zone, median of {run['trials']} trials. After any change, MTL signs one new "
             "ladder for the whole zone. Plain SLH-DSA signs every changed record again."]
    for _, c in (cost.iloc[[0, -1]] if len(cost) > 1 else cost).iterrows():
        mtl, direct = (compare_hub.fmt_value(v / 1e9, "s") for v in (c.mtl_round_ns, c.direct_round_ns))
        gain = compare_hub.fmt_gain(c.ratio, "s")
        facts.append(f"Changing {int(c.k)} record{'s' if c.k > 1 else ''}: MTL takes {mtl} and plain SLH-DSA {direct}, "
                     + ("about the same." if gain == "same" else f"so MTL is {gain}."))
    return Answer(tuple(facts), f"offline run {run['id']}",
                  ("compare", None, {"cmp_view": "evolution", "cmp_ev_run": run["id"], "cmp_ev_ds": run["datasets"][-1]}), fixed=True)


def _offline_facts(q: str, cols: list[str], named: list[str]) -> Answer:
    page = ("compare", None, {"cmp_view": "algorithms", "cmp_src": "offline"})
    run_info = _best_offline()
    if run_info is None:
        return _NO_OFFLINE
    run = compare_hub.load_offline(run_info["path"])
    sizes = {d["name"]: int(d["n_names"]) for d in run.config["datasets"]}
    names = list(sizes)
    n = asked_names(q)
    if n is not None and n not in sizes.values():
        return _unmeasured_size(n, sizes.values(), page)
    word = next((w for w in _SIZE_WORD if re.search(rf"\b{w}\b", q)), None)
    if n is not None:
        ds = next(k for k, v in sizes.items() if v == n)
    else:
        ds = names[min(_SIZE_WORD[word], len(names) - 1)] if word else names[len(names) // 2]
    frame = compare_hub.offline_frame(run, ds)
    if missing := _missing(named, frame):
        return Answer((f"The saved offline benchmark has no numbers for {missing}, so I won't guess.",), page=page, fixed=True)
    base, cand = _pair(named, "slh-dsa-mtl", frame)
    ratios = compare_hub.focus_ratios(frame, base, cand, compare_hub.offline_paired(run, ds, base))
    cols = [c for c in cols if not frame[c].isna().all()] or ["sign_s", "wire_bytes"]
    facts = _facts(frame, cols, base, cand, ratios)
    note = ""
    extrapolated = frame.set_index("key").sign_basis == "extrapolated"
    if "sign_s" in cols and any(extrapolated.get(k, False) for k in (base, cand)):
        note = " SLH-DSA signing on this zone is extrapolated from a sample."
    where = f"From the offline benchmark: {ds} zone with {sizes[ds]:,} names, median of {run_info['trials']} trials."
    return Answer((*facts, where + note), f"offline run {run_info['id']}",
                  (*page[:2], {**page[2], "cmp_a_offline": run_info["id"], "cmp_ds_offline": ds}), fixed=True)


def _lab_facts(q: str, cols: list[str], named: list[str]) -> Answer:
    page = ("compare", None, {"cmp_view": "algorithms", "cmp_src": "live"})
    cat = [compare_hub.live_suite_entry(s) for s in suite_mod.list_suites() if s["complete"]]
    net = next((w for w in ("lossy", "wan", "lan") if re.search(rf"\b{w}\b", q)), "lossy" if "packet loss" in q else None)
    n = asked_names(q)
    measured = sorted({d for e in cat for d in e["datasets"]})
    if n is not None and cat and n not in measured:
        return _unmeasured_size(n, measured, page)
    fits = [e for e in cat if (net is None or net in (e["networks"] or ["lan"])) and (n is None or n in e["datasets"])]
    if net is None:
        fits = [e for e in fits if "lan" in (e["networks"] or ["lan"])] or fits
    run_info = _best_run(fits, lambda e: max(e["datasets"], default=0))
    if run_info is None:
        return Answer(("There is no finished lab benchmark for that on this computer, so I have no numbers to show. "
                       "Run one from DNS testbed, Benchmark, and ask me again.",),
                      page=("simulated", "benchmark", {}), fixed=True)
    size = n or max(run_info["datasets"])
    saved = compare.load_suite(Path(run_info["path"]))
    summary = saved["bench"].get(size)
    profiles = [str(p) for p in summary["profile"].dropna().unique()] if "profile" in summary else []
    profile = net if net in profiles else (profiles[0] if profiles else None)
    udps = [int(u) for u in summary["udp_limit"].dropna().unique()] if "udp_limit" in summary else []
    udp = 1232 if 1232 in udps else (udps[0] if udps else None)
    frame = compare_hub.live_frame(compare.suite_frame(saved, size, profile, udp))
    if missing := _missing(named, frame):
        return Answer((f"The saved lab benchmark has no numbers for {missing}, so I won't guess.",), page=page, fixed=True)
    base, cand = _pair(named, "mtl", frame)
    if not {base, cand} <= set(frame.key):
        return Answer(("The saved lab benchmark does not have both algorithms, so I can't compare them.",), page=page,
                      fixed=True)
    cols = [c for c in cols if not frame[c].isna().all()] or ["wire_bytes", "cold_p95_ms"]
    facts = _facts(frame, cols, base, cand, compare_hub.focus_ratios(frame, base, cand))
    where = (f"From the DNS testbed: {profile if profile == 'lossy' else (profile or 'lan').upper()} network, {size:,} names, {run_info['trials']} runs, empty cache at "
             "the start. Lab timings are only indicative.")
    return Answer((*facts, where), f"lab benchmark {run_info['id']}",
                  (*page[:2], {**page[2], "cmp_a_live": run_info["id"], "cmp_ds_live": size}), fixed=True)


_CLASSICAL = ("ecdsa-p256", "ecdsa", "ed25519", "rsa-2048", "rsa")


def _facts(frame: pd.DataFrame, cols: list[str], base: str, cand: str, ratios: dict[str, float]) -> list[str]:
    out = []
    for col in cols[:2]:
        values, gain = _value_fact(frame, col, [base, cand]), _gain_fact(ratios.get(col), col, base, cand)
        if values:
            out.append(values + (f", {gain}" if gain else "") + ".")
    if base in _CLASSICAL and "mtl" in cand:
        out.append(f"{compare_hub.short(base)} is cheaper, but a large quantum computer could break it; SLH-DSA is meant to "
                   "resist that.")
    return out


def _unmeasured_size(n: int, sizes, page: tuple) -> Answer:
    have = ", ".join(f"{s:,}" for s in sorted(sizes))
    return Answer((f"We did not measure a zone with {n:,} names, and I don't guess. The saved runs have {have} names.",),
                  page=page, fixed=True)


# ─────────────────────────── the project's documents ───────────────────────────

DOCS = (_LEARN_MD, _SCOPE_MD, _FINDINGS_MD, "docs/getting-started.md", "docs/methodology.md", "docs/design-decisions.md",
        "hackathon/readout.md", _GUIDE_MD, "docs/codespaces.md")


@dataclass
class Index:
    """Paragraphs of the documents and the glossary, with how rare each word is."""
    parts: list[tuple[str, str, str, frozenset]] = field(default_factory=list)  # (source, heading, text, stems)
    rare: dict[str, float] = field(default_factory=dict)


def _plain(md: str) -> str:
    md = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", md)
    md = re.sub(r"[*`]|^#+\s*|^>\s*|^\s*(?:[-+]|\d+\.)\s+", "", md, flags=re.M)
    return re.sub(r"\s+", " ", md).strip()


def _paragraphs(md: str) -> Iterator[tuple[str, str]]:
    """(heading, text) for every paragraph, list item and table row, without code and link targets."""
    heading, buf = "", []
    md = re.sub(r"```.*?```", "", md, flags=re.S)
    lines = [*md.splitlines(), ""]
    for line, below in zip(lines, [*lines[1:], ""]):
        if re.match(r"\s*\|[\s:|-]+$", below) or re.match(r"\s*\|[\s:|-]+$", line):
            continue  # a table's heading row and the line under it
        row = line.lstrip().startswith("|")
        if buf and (not line.strip() or row or re.match(r"\s*(#|[-*+] |\d+\. )", line)):
            yield heading, _plain("\n".join(buf))
            buf = []
        if line.startswith("#"):
            heading = re.sub(r"^\d+(\.\d+)*\.?\s*", "", _plain(line))
        elif row:
            cells = [_plain(c) for c in line.strip().strip("|").split("|")]
            if any(re.search(r"[a-z]", c) for c in cells):
                yield heading, ": ".join(c for c in cells if c)
        elif line.strip():
            buf.append(line)


def build_index() -> Index:
    """Read once and keep: the caller caches it."""
    idx = Index()
    for source in DOCS:
        try:
            md = (ROOT / source).read_text(encoding="utf-8")
        except OSError:
            continue
        for heading, text in _paragraphs(md):
            if 60 <= len(text) <= 900 and not text.endswith(":") and "codespaces.new" not in text:
                idx.parts.append((source, heading, text, frozenset(_content(f"{heading} {text}"))))
    for term, tip in gl.TERMS.values():
        idx.parts.append(("glossary", term, f"{term}: {tip}", frozenset(_content(f"{term} {term} {tip}"))))
    count: dict[str, int] = {}
    for part in idx.parts:
        for w in part[3]:
            count[w] = count.get(w, 0) + 1
    idx.rare = {w: math.log(1 + len(idx.parts) / c) for w, c in count.items()}
    return idx


def _content(text: str) -> list[str]:
    return [_stem(w).rstrip("e") for w in _norm(text).split() if w not in _STOP and len(w) > 1]


def search_docs(question: str, idx: Index) -> Answer | None:
    """The paragraph that covers the question best, or None when too few of its words are there."""
    words = list(dict.fromkeys(_content(question)))
    if not words or not idx.parts:
        return None
    unseen = math.log(1 + len(idx.parts))
    total = sum(idx.rare.get(w, unseen) for w in words)

    def score(part) -> float:
        hit = sum(idx.rare[w] for w in words if w in part[3])
        head = sum(idx.rare[w] for w in words if w in set(_content(part[1])))
        return (hit + 0.5 * head) / total - len(part[2]) / 9000  # prefer the shorter of two equal paragraphs

    best = max(idx.parts, key=score)
    hits = [w for w in words if w in best[3]]
    if sum(idx.rare[w] for w in hits) / total < 0.6 or (len(hits) < 2 and best[0] != "glossary"):
        return None
    source, heading, text, _ = best
    text = text if len(text) <= 520 else text[:520].rsplit(". ", 1)[0].rstrip(".") + "."
    if source == "glossary":
        return Answer((text,), "the glossary", fixed=True)
    return Answer((text,), f"{source}, {heading}" if heading else source, sure=len(words) > 2 and len(hits) == len(words))


# ─────────────────────────── one question, one answer ───────────────────────────

_COMMAND = re.compile(
    r"^(?:(?:please|now|just|ok|hey|chitti|go ahead and|can you|could you|will you|would you|i want you to|you should) )*"
    r"(delete|remove|erase|wipe|clear|reset|drop|kill|stop|start|restart|run|launch|build|pull|sign|flush|install|cancel|"
    r"switch|change|set|execute|shut ?down|rm|sudo|docker|push|commit)\b")
_COMMAND_PAGE = {"delete": "reset", "remove": "reset", "erase": "reset", "wipe": "reset", "clear": "reset", "reset": "reset",
                 "drop": "reset", "build": "setup", "pull": "setup", "install": "setup"}


_WRITE_FOR_ME = re.compile(r"^(please )?(write|generate|create|compose|translate|draw|code|make)\b.*"
                           r"\b(script|code|poem|essay|email|program|song|story|letter|image|picture)\b")
_HEADLINE = re.compile(r"(what (is|are|was|were) )?(the |your )?((main|key|final|overall|big|best) )?"
                       r"(results?|numbers|summary|conclusion|headline|outcome|takeaway)( so far| please)?")
_MACHINE = re.compile(r"\b(what|which) (cpu|processor|hardware|machine|computer|server)\b|measured on what|where (was|were) "
                      r"(it|this|they|these|the numbers) measured|\bhardware\b")
_UPDATE = re.compile(r"\b(add(ing|s)?|chang(e|es|ed|ing)|updat(e|es|ed|ing)|edit(ing)?|modif(y|ied))\b.{0,20}"
                     r"\b(records?|zones?|names?|entry)\b|\b(zones?|records?) (updates?|changes?)\b|\bre ?sign")
_HOW_MEASURED = re.compile(r"\bhow (is|are|was|were|do you|did you)\b.*\b(measure|calculat|comput|tim|count|estimat)(e|es|ed|d)?\b")


# Plain words for "it does not work". ``_norm`` has already turned "doesn't" into "doesn t".
_TROUBLE = re.compile(
    r"\b(errors?|failed|fail(s|ing|ure)?|broken?|crash\w*|hang(s|ing)?|hung|stuck|fro?ee?ze?n?|died|time ?outs?|timed out|servfail|"
    r"serv fail|nxdomain|bogus|unhealthy|unreachable|refused|not (work|start|respond|answer|load|connect|com)(ing|s)?|"
    r"(doesn|don|won|didn|isn|can|wouldn) t ((it|the \w+|my \w+|this) )?(work|start|run|load|respond|answer|connect|open|sign|query|com(e|ing))(ing)?|"
    r"(does|do|did|will|can)(not| not) (work|start|run|load|respond|answer|connect|sign|query)|"
    r"nothing (comes|came|happens|happened|shows|works)|(no|any) (answer|response|reply|output) (comes?|back|from)|"
    r"(everything|all|it|lab|status|container|containers|dot|dots) (is |are |s )?(all )?red|something( is| s)? wrong|goes wrong|"
    r"(have|got|there is|s) an? (problem|issue)|(problem|issue) with (the|my|start|sign)\w*|(how do i|help me|can you) fix|troubleshoot)\b")
_NOT_TROUBLE = re.compile(r"\bwhat (happens|would happen|if)\b|\bhow (often|many|much)\b|\b(did|have) you (find|found|see|seen)\b|"
                          r"\bwhat does \w+ mean\b|^what (is|s) (an? |the )?\w+$|"
                          r"\bcan (mtl|it|this|the \w+) (fail|break|be broken)\b|\bbroken? by\b|\bbreak (mtl|rsa|ecdsa|dnssec)\b")
_REPEAT = re.compile(r"\b(second|2nd|again|repeated?|next)\b.*\b(fast\w*|quick\w*|instant\w*|0 ms|shorter|less time)\b|"
                     r"\bfirst\b.*\bslow\w*\b")


def answer_for(question: str, idx: Index, mode: str = "home", previous: str = "",
               lab: lab_guide.State | None = None) -> Answer:
    """Everything the robot knows about this question. ``previous`` is the last question, for follow-ups like 'why?';
    ``lab`` is what the Live lab is doing now, for questions such as 'what happens if I press Start?'."""
    q = _norm(question[:MAX_QUESTION])
    if not q:
        return unknown()
    for pattern, reply in SMALL_TALK:
        if re.fullmatch(pattern, q):
            return Answer((reply,), fixed=True)
    key, score = best_topic(question)
    topic = TOPICS.get(key) if key else None
    other = topic is not None and score >= 4 and key not in ("servfail", "greyed")  # a full phrase of another topic
    if doctor.recognise(question) or doctor.needs_a_guess(doctor.Evidence(asked=question)) and _TROUBLE.search(q):
        return Answer(("Let me look at the lab.",), fixed=True, trouble=True, key="trouble")
    if key == "servfail" or (_TROUBLE.search(q) and not _NOT_TROUBLE.search(q) and not other):
        return Answer((TOPICS["servfail"].text if key == "servfail" else "Let me look at the lab.",), _FINDINGS_MD if
                      key == "servfail" else "", fixed=True, trouble=True, key=key or "trouble")
    if lab and re.search(r"\bfrom (slh|mtl|ecdsa|ed25519|rsa|ml)\w* to (slh|mtl|ecdsa|ed25519|rsa|ml)", q):
        return answer_intent("switch", lab)
    if lab and re.match(r"(please )?(switch|change|set)\b.*\b(to|algorithm|crypto)\b", q) and "zone" not in q:
        return answer_intent("switch", lab)
    if (m := _COMMAND.match(q)) and not re.search(r"\bhow\b", q):
        target = _COMMAND_PAGE.get(m.group(1), "simulated" if re.search(r"\blab\b|zone|quer|dig|simulat", q) else "offline")
        step = {"simulated": "live", "offline": "run"}.get(target)
        return Answer(("I only look and explain, so I can't do that for you. I can take you to the page where you do it "
                       "yourself.",), page=(target, step, {}), fixed=True)
    if _WRITE_FOR_ME.match(q):
        return unknown()
    if _WHAT_IS_THIS.fullmatch(q) and mode == "home":
        return _from_topic(TOPICS["project"], fixed=True)
    if _PAGE_Q.search(q) or _WHAT_IS_THIS.fullmatch(q):
        return Answer((PAGE_NOTES.get(mode, PAGE_NOTES["home"]),), fixed=True)

    if lab and (now := lab_guide.answer(q, lab)):
        return Answer((now,), LAB_NOW, () if mode == "simulated" else ("simulated", "live", {}), fixed=True)

    if _REPEAT.search(q):
        return replace(_from_topic(TOPICS["fast_repeat"]), key="fast_repeat")
    if topic and topic.fixed:
        return replace(_from_topic(topic), sure=key not in INTENTS or (score >= 4 and _clear(question, topic)), key=key)
    if _HEADLINE.fullmatch(q):
        return _offline_facts(q, ["sign_s", "wire_bytes"], [])
    if _MACHINE.search(q):
        return machine_facts()
    if _UPDATE.search(q) and (changes := update_facts()):
        return changes
    numbers = None if _HOW_MEASURED.search(q) else result_facts(question)
    # "How much ..." wants numbers; otherwise a long matching phrase ("why is mtl small") beats them.
    if numbers and (score < 4 or re.match(r"how (much|many|long|big|large|fast|slow)\b", q)):
        return replace(numbers, sure=bool([a for a, pat in _ALGO_WORDS if re.search(pat, q)]
                                          or re.search(r"\bhow (much|many|long|big|large|fast|slow)\b|number|result|\bsav", q)))
    if topic and score >= 4:
        return replace(_from_topic(topic, fixed=True), sure=_clear(question, topic), key=key)
    found = search_docs(question, idx)
    if topic and (found is None or len(_content(question)) <= 2):
        return replace(_from_topic(topic, fixed=len(_content(question)) <= 2), sure=False, key=key)
    if found:
        return found
    if previous and len(q.split()) <= 6 and all(w in idx.rare for w in _content(question)):  # 'why?', 'and for ecdsa?'
        return replace(answer_for(f"{question} {previous}", idx, mode, lab=lab), sure=not _content(question), key="follow_up")
    return unknown()


def _from_topic(t: Topic, fixed: bool = False) -> Answer:
    return Answer((t.text,), t.source, t.page, fixed or t.fixed)


def unknown() -> Answer:
    return Answer(("I don't know that one. I only answer from this project's results and documents, and I'd rather say so "
                   "than make something up. Try one of these:",), fixed=True, found=False, sure=False)
