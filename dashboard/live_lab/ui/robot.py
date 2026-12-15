"""Chitti on the screen: the animated robot at the bottom right of every page and its small chat panel.

``live_lab.bot`` decides what to say; this module only draws. Remove the call in ``app.main`` (or set ``CIPHEROPS_BOT=0``)
and the dashboard is as it was."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from html import escape
from pathlib import Path

import streamlit as st
from streamlit.errors import StreamlitAPIException

from live_lab import bot, doctor, driver, lab_guide, minimal
from live_lab.ui import common

_ASSET = Path(__file__).resolve().parents[1] / "assets" / "robot.html"
_KEEP = 12              # questions kept in the panel
_PAUSE_S = 3.0          # between two questions of one visitor on a shared node

_CSS = """<style>
[data-testid="stLayoutWrapper"]:has(> .st-key-co_bot),.st-key-co_bot{position:fixed;right:0;bottom:0;width:0 !important;height:0 !important;z-index:999970}
.st-key-co_bot_toggle{position:fixed;width:1px;height:1px;overflow:hidden;opacity:0;pointer-events:none}
.st-key-co_bot_panel{position:fixed;right:14px;bottom:92px;width:min(390px,calc(100vw - 28px)) !important;background:#1b1b1b;
  border:1px solid rgba(208,168,84,.3);border-radius:16px;padding:.7rem .85rem .75rem;gap:.5rem;box-shadow:0 14px 40px rgba(0,0,0,.55)}
.st-key-co_bot_head{align-items:center}
.st-key-co_bot_panel [data-testid="stMarkdownContainer"],.st-key-co_bot_panel [data-testid="stCaptionContainer"]{margin-bottom:0 !important}
.st-key-co_bot_head p{margin:0;font-weight:650;color:#d3cdc2}
.st-key-co_bot_head p small{font-weight:400;color:#8d8d8d;margin-left:.35rem}
/* The AI light: only there while the local model can be reached. The marker is redrawn every few seconds by itself. */
.co-bot-ai-on{display:none;margin-left:.5rem;font-size:.78rem;font-weight:600;color:#8fc9a6;white-space:nowrap}
.co-bot-ai-on::before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;background:#6fb893;margin-right:.32rem;
  box-shadow:0 0 6px rgba(111,184,147,.8)}
.stApp:has(.co-bot-ai) .co-bot-ai-on{display:inline}
.stApp:has(.co-bot-ai) .co-bot-ai-off{display:none}
.st-key-co_bot [data-testid="stElementContainer"]:has(.co-bot-ai){position:absolute;height:0}
.st-key-co_bot_head button{min-height:1.9rem;padding:0 .5rem;color:#a0a0a0}
.st-key-co_bot_log{max-height:calc(100vh - 330px)}
.st-key-co_bot_log p{font-size:.92rem;line-height:1.48;margin:0}
.st-key-co_bot_panel [class*="st-key-co_bot_q_"]{align-self:flex-end;max-width:88%;width:fit-content !important;background:#2b2f36;
  border-radius:12px 12px 3px 12px;padding:.42rem .7rem}
.st-key-co_bot_panel [class*="st-key-co_bot_a_"]{background:#232221;border-radius:12px 12px 12px 3px;padding:.55rem .75rem;gap:.3rem;max-width:95%}
.st-key-co_bot_panel [class*="st-key-co_bot_a_"] [data-testid="stCaptionContainer"] p{font-size:.76rem;color:#8d8d8d;overflow-wrap:anywhere}
.st-key-co_bot_panel [class*="st-key-co_bot_go_"] button{min-height:1.8rem;padding:.1rem .7rem;font-size:.82rem}
.st-key-co_bot_panel [class*="st-key-co_bot_ask_"] button{min-height:1.9rem;padding:.15rem .7rem;border-radius:999px;
  border-color:rgba(208,168,84,.3);background:none;justify-content:flex-start;text-align:left}
.st-key-co_bot_panel [class*="st-key-co_bot_ask_"] button p{font-size:.85rem}
.st-key-co_bot_panel [class*="st-key-co_bot_alt_"] button{min-height:1.8rem;padding:.1rem .7rem;border-radius:999px;background:none;
  border-color:rgba(208,168,84,.3);justify-content:flex-start;text-align:left}
.st-key-co_bot_panel [class*="st-key-co_bot_alt_"] button p{font-size:.82rem}
.st-key-co_bot_panel [class*="st-key-co_bot_a_"] [data-testid="stCode"] pre{font-size:.72rem;max-height:130px;white-space:pre-wrap}
/* What the lab is doing now, said without being asked. It looks like the robot is speaking. */
.st-key-co_bot_note{position:fixed;right:82px;bottom:14px;width:min(372px,calc(100vw - 100px)) !important;background:#1f1e1c;
  border:1px solid rgba(208,168,84,.5);border-radius:16px 16px 4px 16px;padding:.75rem .95rem .7rem;gap:.55rem;
  box-shadow:0 14px 40px rgba(0,0,0,.55);max-height:calc(100vh - 90px);overflow:auto}
.co-bot-note{font-size:.9rem;line-height:1.45;color:#c9c4ba}
.co-bot-note b.t{display:block;font-size:1rem;color:#e0c998;margin-bottom:.25rem}
.co-bot-note p{margin:0 0 .45rem;font-size:.9rem;line-height:1.45}
.co-bot-note ul{list-style:none;margin:0 0 .5rem;padding:0}
.co-bot-note li{margin:0 0 .2rem;padding-left:1.1rem;position:relative;font-size:.86rem}
.co-bot-note li::before{content:"";position:absolute;left:.15rem;top:.48em;width:8px;height:8px;border-radius:50%;background:#555}
.co-bot-note li.up::before{background:#6fb893}
.co-bot-note li b{color:#d8d3c9}
.st-key-co_bot_note button{min-height:1.9rem;padding:.1rem .8rem}
.st-key-co_bot_note button p{font-size:.86rem}
.st-key-co_bot_panel [data-testid="stElementContainer"]:has(.co-bot-state){position:absolute;height:0}
</style>"""

# Put the robot on the page itself, once: Streamlit redraws its own elements, and the animation must not restart each time.
_LOADER = """<script>
(function () {
  const HTML = __HTML__, V = "__V__", win = window.parent, doc = win.document;
  const frame = window.frameElement, slot = frame && frame.closest("[data-testid='stElementContainer']");
  if (slot) Object.assign(slot.style, { position: "absolute", height: "0", overflow: "hidden" });
  const old = doc.getElementById("co-robot-root");
  if (old && old.dataset.v === V) return;
  if (old) { if (win.__coRobot) win.__coRobot.stop(); old.remove(); }
  const root = doc.createElement("div");
  root.id = "co-robot-root"; root.dataset.v = V; root.innerHTML = HTML;
  doc.body.appendChild(root);
  root.querySelectorAll("script").forEach(s => { const n = doc.createElement("script"); n.textContent = s.textContent; s.replaceWith(n); });
})();
</script>"""


@st.cache_data(ttl=20, show_spinner=False)
def _model(url: str, wanted: str) -> str | None:
    """Asked again every 20 s, so the robot comes and goes with Ollama. The arguments only separate cached answers."""
    return bot.find_model()


@st.cache_resource(show_spinner=False)
def _index(stamp: float) -> bot.Index:
    return bot.build_index()


@st.cache_resource(show_spinner=False)
def _one_at_a_time() -> threading.Lock:
    """Shared by every visitor: the model answers one question at a time."""
    return threading.Lock()


def _index_stamp() -> float:
    return max((p.stat().st_mtime for p in (bot.ROOT / d for d in bot.DOCS) if p.is_file()), default=0.0)


@st.cache_resource(ttl=170, show_spinner=False)
def _warm_up(model: str) -> None:
    """Load the model while the first question is being typed; that takes up to half a minute. Once for everybody."""
    threading.Thread(target=bot.understand, args=(model, "hello"), daemon=True).start()


@contextmanager
def _may_think(model: str) -> Iterator[bool]:
    """Whether the model may be used for this question. It answers one question at a time, and a visitor of a shared node
    waits a moment between two."""
    ss = st.session_state
    soon = minimal.enabled() and time.monotonic() - float(ss.get("co_bot_last", 0.0)) < _PAUSE_S
    if not model or soon or not _one_at_a_time().acquire(timeout=0.5):
        yield False
        return
    try:
        yield True
    finally:
        ss.co_bot_last = time.monotonic()
        _one_at_a_time().release()


def render(mode: str, lab: lab_guide.State | None = None) -> None:
    """Draw the robot, unless it is turned off. ``lab`` is what the Live lab is doing now: the robot explains it on that page
    without being asked, and answers questions about it everywhere. Without a local model it still does all of that and still
    recognises problems; it only understands fewer ways of asking."""
    if not bot.enabled():
        return
    html = _ASSET.read_text(encoding="utf-8")
    st.html(_CSS)
    with st.container(key="co_bot"):
        common._embed_html(_LOADER.replace("__HTML__", json.dumps(html).replace("</", "<\\/"))
                           .replace("__V__", hashlib.sha1(html.encode()).hexdigest()[:10]), height=1)
        # While something is being measured the robot sleeps, and looks every few seconds whether it may wake up.
        busy = bool(bot.busy())
        _speak_up(mode, lab, busy)
        st.fragment(_chat, run_every=10 if busy else None)(mode, lab)
        st.fragment(_ai_light, run_every=None if busy else 15)()


def _current_model() -> str:
    return _model(bot.base_url(), os.environ.get("CIPHEROPS_BOT_MODEL", "")) or ""


def _speak_up(mode: str, lab: lab_guide.State | None, busy: bool) -> None:
    """What Chitti says without being asked, while its panel is closed: an offer to look at a failure, or a note on the lab.

    Drawn with the whole page, not in the chat fragment. A click on a fragment's button only redraws the fragment, and a click
    elsewhere on the page during that short redraw was lost: the page kept its old content, as if it hung."""
    ss = st.session_state
    ss.co_bot_spoke = False
    if busy or not ss.get("co_bot_speaks", True) or ss.get("co_bot_open"):  # muted in the sidebar: speak only when asked
        return
    wrong, wrong_key = _trouble()
    if wrong:
        _offer_to_look(wrong, wrong_key)
        ss.co_bot_spoke = True
        return
    note = _lab_note(mode, lab)
    if note and note.kind != "signing" and _is_news(note):  # the page itself shows the signing as it happens
        _say_note(note)
        ss.co_bot_spoke = True


def _ai_light() -> None:
    """A marker that is only there while the local model can be used. The green light in the panel and the antenna follow it, so
    they go on and off by themselves when Ollama is started or stopped."""
    if _current_model() and not bot.busy():
        st.html('<i class="co-bot-ai"></i>')


def _state(slot, name: str) -> None:
    slot.html(f'<i class="co-bot-state is-{name}"></i>')


def _set_open(value: bool) -> None:
    st.session_state.co_bot_open = value  # what the click asked for, so clicking twice on a slow page does no harm


def _ask(question: str, intent: str = "") -> None:
    """``intent`` is the question in ``bot.INTENTS`` that was clicked, so that nobody has to guess what is meant."""
    st.session_state.co_bot_pending = question[:bot.MAX_QUESTION]
    st.session_state.co_bot_intent = intent


def _again() -> None:
    """Redraw only the chat. When the whole page is being drawn, as after a click elsewhere, Streamlit allows only that."""
    try:
        st.rerun(scope="fragment")
    except StreamlitAPIException:
        st.rerun()


def _clear() -> None:
    st.session_state.co_bot_log = []
    st.session_state.pop("co_bot_pending", None)


# ─────────────────────────── when something went wrong ───────────────────────────

def _last_events() -> tuple[dict, dict, str]:
    """(the action that failed last, the last lookup, what makes this moment different from the one before)."""
    ss = st.session_state
    log = ss.get("activity") or []
    entry, h = doctor.newest_lookup(log), ss.get("lab_handle")
    dig = (ss.get("dig_log") or [None])[0] if entry.get("source") == "dig" else None
    query = ss.get("last_query") if entry.get("source") == "probe" else None
    lookup = doctor.lookup_of(query, dig, (h.active_scenario() or "") if h and entry else "", driver.UNBOUND_IP)
    failure = {} if lookup.get("rcode") not in (None, "", "NOERROR") else doctor.last_failure(log)
    event = failure or entry
    return failure, lookup, f"{event.get('t')}|{event.get('title')}"


def _trouble() -> tuple[str, str]:
    """(what went wrong, its key) when Chitti should offer to look at it, or ('', '')."""
    failure, lookup, key = _last_events()
    title = doctor.worth_a_look(failure, lookup)
    return (title, key) if title and st.session_state.get("co_bot_trouble_seen") != key else ("", "")


def _leave_it(key: str) -> None:
    st.session_state.co_bot_trouble_seen = key


def _look(title: str, key: str) -> None:
    _leave_it(key)
    _set_open(True)
    _ask(f"{title}. What is wrong?", "trouble")


def _offer_to_look(title: str, key: str) -> None:
    with st.container(key="co_bot_note"):
        st.html(f'<div class="co-bot-note"><b class="t">{escape(title)}</b><p>Want me to look? I check the lab and tell you what '
                "happened and what to do.</p></div>")
        with st.container(horizontal=True, gap="small"):
            st.button("Yes, look", key="co_bot_look", type="primary", on_click=_look, args=(title, key))
            st.button("No, thanks", key="co_bot_leave", on_click=_leave_it, args=(key,))


def _evidence(asked: str) -> doctor.Evidence:
    """Everything the doctor needs, as it is at this moment. It only reads."""
    failure, lookup, _ = _last_events()
    h = common._handle()
    stt = common._status(h)
    lab = common.lab_state(h, stt)
    log = ""
    if lab.docker and lab.prepared:
        try:
            log = driver.container_logs(h, "unbound", 60)
        except Exception:  # noqa: BLE001 - the log is only one of the clues
            pass
    return doctor.Evidence(
        error=str(failure.get("detail") or ""), failed=str(failure.get("title") or ""), asked=asked, lookup=lookup, lab=lab, log=log,
        stack=h.stack, split_keys=lab_guide.split_keys(h, str(lookup.get("algorithm") or lab.active)), docker=lab.docker)


def _examine(question: str, answer: bot.Answer, clicked: bool, model: str) -> dict:
    """The doctor's answer as a turn of the talk."""
    e = _evidence("" if clicked else question)
    d = doctor.diagnose(e)
    if d is None and model and doctor.needs_a_guess(e):
        d = bot.guess_problem(model, e)
    d = d or doctor.nothing_known(e)
    if d.key in ("healthy", "not_ready") and answer.key == "servfail":  # a question about SERVFAIL, and none has happened
        return {"a": answer.text, "source": answer.source, "page": answer.page, "found": True, "facts": "", "doctor": None}
    return {"a": d.text, "source": "", "page": d.page, "found": True, "facts": "", "doctor": d}


def _prescription(d: doctor.Diagnosis) -> None:
    """What happened, why, what to do, and what shows it."""
    st.markdown(f"**{_safe(d.title)}**")
    if not d.sure and d.key != "unknown":
        st.markdown("This is my best guess, not a certain answer.")
    if d.why:
        st.markdown(_safe(d.why))
    if d.do:
        st.markdown(f"**What to do:** {_safe(d.do)}")
    if d.seen:
        st.caption(_safe(d.seen if d.seen.startswith(("Checked", "Resolver log")) else f"What I saw: {d.seen}"))
    if d.raw:
        with st.expander("The full message"):
            st.code(d.raw[-1500:], language="text", wrap_lines=True)


def _lab_note(mode: str, lab: lab_guide.State | None) -> lab_guide.Note | None:
    """What to say about the lab on the page that is open, or None on every other page."""
    if lab is None or mode != "simulated" or common.current_step("simulated") != "live":
        return None
    focus = st.session_state.get("live_lab_focus") or ("query" if minimal.enabled() else "prepare")
    return lab_guide.note(lab, focus)


def _said(key: str) -> str:
    """The note without the panel it was shown on: the same message in Prepare and in Query is one message."""
    kind, _focus, rest = key.split("|", 2)
    return f"{kind}|{rest}"


def _is_news(note: lab_guide.Note) -> bool:
    """False once the visitor has pressed 'Got it' on this message, until something in the lab changes."""
    return _said(note.key) not in st.session_state.get("co_bot_told", set())


def _got_it(key: str) -> None:
    told = st.session_state.setdefault("co_bot_told", set())
    told.add(_said(key))


def _to_query(key: str) -> None:
    _got_it(key)
    st.session_state["live_lab_focus"] = "query"


def _say_note(note: lab_guide.Note) -> None:
    with st.container(key="co_bot_note"):
        listed = "".join(f'<li{" class=up" if note.kind == "running" else ""}><b>{escape(n)}</b>: {escape(role)}</li>'
                         for n, role in lab_guide.grouped(note.containers))
        st.html(f'<div class="co-bot-note"><b class="t">{escape(note.title)}</b>'
                + (f"<p>{escape(note.before)}</p>" if note.before else "") + (f"<ul>{listed}</ul>" if listed else "")
                + (f"<p>{escape(note.after)}</p>" if note.after else "") + "</div>")
        with st.container(horizontal=True, gap="small"):
            st.button("Got it", key="co_bot_got_it", on_click=_got_it, args=(note.key,))
            if note.kind == "running":
                st.button("Open Query", key="co_bot_to_query", on_click=_to_query, args=(note.key,))


def _chat(mode: str, lab: lab_guide.State | None = None) -> None:
    ss = st.session_state
    model = _current_model()
    if ss.get("co_bot_open") and ss.get("co_bot_spoke"):
        st.rerun()  # the panel was opened while a note drawn with the whole page is still there: redraw the page without it
    busy = bot.busy()
    state = st.empty()
    _state(state, "sleeping" if busy else "idle")
    st.button("Open or close the helper robot", key="co_bot_toggle", on_click=_set_open,
              args=(not ss.get("co_bot_open"),))
    if not ss.get("co_bot_open"):
        return  # what it says unasked is drawn with the page (_speak_up)
    quiet = busy or not ss.get("co_bot_speaks", True)  # muted in the sidebar: speak only when asked
    note = None if quiet else _lab_note(mode, lab)
    wrong, wrong_key = ("", "") if quiet else _trouble()
    if model and not busy and not minimal.enabled():
        _warm_up(model)
    log: list[dict] = ss.setdefault("co_bot_log", [])
    with st.container(key="co_bot_panel"):
        with st.container(key="co_bot_head", horizontal=True, horizontal_alignment="distribute"):
            st.markdown(f"{bot.NAME}<span class='co-bot-ai-on' title='Connected to the local AI model (Ollama)'>AI on</span> "
                        "<small>answers from this project</small>", unsafe_allow_html=True)
            with st.container(horizontal=True, width="content", gap=None):
                if log:
                    st.button("Clear", key="co_bot_clear", type="tertiary", on_click=_clear)
                st.button("✕", key="co_bot_close", type="tertiary", on_click=_set_open, args=(False,), help="Close")
        pending = ss.get("co_bot_pending")
        with st.container(key="co_bot_log", height=300 if log or pending else "content", border=False, autoscroll=True):
            if not log and not pending:
                with st.container(key="co_bot_a_hello"):
                    st.markdown(f"Zzz. {busy.capitalize()} is running, and I'd use the same processor and spoil its timings. "
                                "I'll wake up when it's done." if busy else
                                _safe(note.text) if note else
                                f"Hi, I'm {bot.NAME}! I look things up in this project's results and documents, and I tell you "
                                "where I found them. If something in the lab fails, ask me why."
                                "<span class='co-bot-ai-off'> My language model (Ollama) is off on this computer, so short, plain "
                                "questions work best.</span>", unsafe_allow_html=True)
            for i, turn in enumerate(log):
                _turn(i, turn, last=i == len(log) - 1 and not pending)
            if pending and not busy:
                _reply(pending, mode, model, state, len(log), lab)
            elif wrong:
                st.button(f"{wrong}. Look at it", key="co_bot_ask_wrong", on_click=_look, args=(wrong, wrong_key))
            elif not busy and (not log or not log[-1]["found"]):
                for n, q in enumerate(bot.SUGGESTIONS.get(mode, bot.SUGGESTIONS["home"])):
                    st.button(q, key=f"co_bot_ask_{n}", on_click=_ask, args=(q,))
        if typed := st.chat_input("Asleep while a benchmark runs" if busy else "Ask me something", key="co_bot_input",
                                  max_chars=bot.MAX_QUESTION, disabled=bool(busy)):
            _ask(typed)
            _again()


def _turn(i: int, turn: dict, last: bool = False) -> None:
    with st.container(key=f"co_bot_q_{i}"):
        st.text(turn["q"])
    with st.container(key=f"co_bot_a_{i}"):
        if turn.get("heard"):
            st.caption(f"I took that as: {_safe(turn['heard'])}")
        if turn.get("doctor"):
            _prescription(turn["doctor"])
        else:
            st.markdown(_safe(turn["a"]))
        _below(i, turn)
        if last and turn.get("options"):
            if turn.get("heard"):
                st.caption("Or did you mean:")
            for n, key in enumerate(turn["options"]):
                label = bot.INTENTS[key][0]
                st.button(label, key=f"co_bot_alt_{i}_{n}", on_click=_ask, args=(label, key))


def _below(i: int, turn: dict) -> None:
    """Where the answer comes from, the facts behind a rewritten answer, and the page that shows it."""
    if turn["source"]:
        st.caption(f"From {_safe(turn['source'])}" + (" · put into words by the local AI model" if turn["facts"] else ""))
    if turn["facts"]:
        with st.expander("The exact facts"):
            st.markdown(_safe(turn["facts"]))
    page = turn["page"]
    if page and minimal.mode_allowed(page[0]):
        settings = dict(page[2])
        panel = settings.pop("panel", "")
        if st.button(f"Open {panel.capitalize() or common.TILES[page[0]]['title']}", key=f"co_bot_go_{i}"):
            if panel:
                st.session_state["live_lab_focus"] = panel
            for name, value in settings.items():  # the settings of that page, so it opens on what was talked about
                common.set_cfg(name, value)
            common._go(page[0], page[1])
            st.session_state.co_bot_open = False  # the panel would cover what was asked for; the talk is kept
            st.rerun()


def _safe(text: str) -> str:
    """Plain text for markdown: the answers may contain $, * or < that are not formatting."""
    for ch in "\\`*_$<>[]~#|":
        text = text.replace(ch, "\\" + ch)
    return text.replace(":", "\\:")


def _reply(question: str, mode: str, model: str, state, i: int, lab: lab_guide.State | None = None) -> None:
    """Answer the waiting question. If the visitor clicks elsewhere meanwhile, Streamlit stops this run, the model stops
    too, and the question is still waiting when the page is drawn again."""
    ss = st.session_state
    previous = ss.co_bot_log[-1]["q"] if ss.co_bot_log else ""
    clicked = ss.get("co_bot_intent") or ""
    with st.container(key=f"co_bot_q_{i}"):
        st.text(question)
    with st.container(key=f"co_bot_a_{i}"):
        out = st.empty()
        out.markdown("*Hmm, let me look…*")
        _state(state, "thinking")
        answer = bot.answer_intent(clicked, lab) if clicked else \
            bot.answer_for(question, _index(_index_stamp()), mode, previous, lab)
        heard, options = "", ()
        with _may_think(model if (not answer.fixed or not answer.sure or answer.trouble) else "") as may:
            if may and not answer.sure:
                answer, heard, options = bot.settle(answer, bot.understand(model, question), lab)
            if answer.trouble:
                out.markdown("*Let me look at the lab…*")
                turn = _examine(question, answer, bool(clicked), model if may else "")
            else:
                text = answer.text if answer.fixed else _phrase(question, answer, model, state, out) if may else answer.closest
                turn = {"a": text, "source": answer.source, "page": answer.page, "found": answer.found,
                        "facts": "" if text in (answer.text, answer.closest) else answer.text}
    if turn.get("doctor"):
        _leave_it(_last_events()[2])  # it has been looked at, so there is no need to offer it again
    ss.co_bot_log = [*ss.co_bot_log, {"q": question, "heard": heard, "options": options, **turn}][-_KEEP:]
    ss.pop("co_bot_pending", None)
    ss.pop("co_bot_intent", None)
    _again()


def _phrase(question: str, answer: bot.Answer, model: str, state, out) -> str:
    """The answer in the model's words, shown as it grows."""
    text = ""
    try:
        for text in bot.phrase(model, question, answer, stop=lambda: bool(bot.busy())):
            if text:
                if not st.session_state.get("co_bot_talking"):
                    _state(state, "talking")
                    st.session_state.co_bot_talking = True
                out.markdown(_safe(text) + " ▌")
    finally:
        st.session_state.pop("co_bot_talking", None)
    return text or answer.closest
