"""Home dock: the pages as cards in the same style as the pages they open.

Each card is drawn as HTML and an invisible Streamlit button is laid over it, so a click navigates exactly
like the plain buttons did. Chips and step numbers reuse the page-wide ``co-`` classes from ``app.py``.
"""

from __future__ import annotations

import math
from html import escape
from typing import Callable
from urllib.parse import quote

import streamlit as st

_ON = ':is([class*="st-key-co_card_"]:hover,[class*="st-key-co_card_"]:has(button:focus-visible))'

_CSS = """
<style>
[data-testid="stHorizontalBlock"]:has([class*="st-key-co_card_"]){align-items:stretch}
[data-testid="stColumn"]:has([class*="st-key-co_card_"]) > [data-testid="stVerticalBlock"],
[data-testid="stLayoutWrapper"]:has(> [class*="st-key-co_card_"]){height:100%}
[class*="st-key-co_card_"]{position:relative;height:100%}
[class*="st-key-co_card_"] > [data-testid="stElementContainer"]:first-child{flex:1}
[class*="st-key-co_card_"] .stHtml,[class*="st-key-co_card_"] .stHtml > div{height:100%}
[class*="st-key-co_card_"] > [data-testid="stElementContainer"]:has(.stButton){position:absolute;inset:0;z-index:3;margin:0;
  width:100% !important;max-width:none}  /* Streamlit shrinks it to the label, which left the arrow outside the button */
[class*="st-key-co_card_"] .stButton,[class*="st-key-co_card_"] .stButton button{width:100%;height:100%;opacity:0;cursor:pointer}

.seg{height:100%;box-sizing:border-box;border:1px solid var(--co-line);border-radius:.75rem;background:var(--co-card);
  transition:border-color .2s,background .2s,transform .2s}
.seg.feat{padding:1rem 1.1rem;display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;column-gap:.9rem}
.seg.round{border:1.5px solid #8d86a8;border-radius:50%;background:radial-gradient(circle at 50% 30%,#23222a,var(--co-page) 75%);display:flex;flex-direction:column;align-items:center;justify-content:center;gap:.4rem}
/* Each card has its own quiet colour: a faint glow and a dotted wave in the corner, and the status in the same colour. */
.st-key-co_card_learn{--tint:112,146,214}
.st-key-co_card_simulated{--tint:92,180,132}
.st-key-co_card_offline{--tint:152,124,212}
.st-key-co_card_compare{--tint:208,156,84}
.st-key-co_card_adopt{--tint:152,124,212}
.seg.feat{position:relative;overflow:hidden;
  background-image:linear-gradient(180deg,rgba(255,255,255,.025),transparent 40%),
    radial-gradient(90% 130% at 100% 100%,rgba(var(--tint),.16),rgba(var(--tint),.04) 55%,transparent 80%)}
.seg.feat::after{content:"";position:absolute;right:0;bottom:0;width:62%;height:62%;pointer-events:none;background:rgba(var(--tint),.42);
  -webkit-mask:%WAVE% right bottom/100% 100% no-repeat;mask:%WAVE% right bottom/100% 100% no-repeat}
.seg.feat > *{position:relative;z-index:1}
.seg.feat .co-info{background:rgba(var(--tint),.18);color:color-mix(in srgb,rgb(var(--tint)) 55%,#d0d0d0)}
.seg.round{box-shadow:0 0 0 .3rem var(--co-page),0 0 34px .4rem rgba(var(--tint),.2)}  /* the dark rim separates it from the cards */
.st-key-co_card_adopt{flex:none;width:var(--ring);height:var(--ring);margin:auto}
.st-key-co_card_adopt .stButton button{border-radius:50%}

/* Two equal rows of two cards, with Adoption as a circle over the point where the four meet. */
.st-key-co_ring{--ring:7.75rem;--row:clamp(9rem,23vh,12.5rem);position:relative}
@media (min-width:641px){
  .st-key-co_ring{display:grid;grid-template-columns:minmax(0,1fr);grid-auto-rows:minmax(var(--row),1fr);align-items:stretch;gap:1rem}
  .st-key-co_ring > [data-testid="stLayoutWrapper"]{height:100%}
  .st-key-co_ring > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"]{height:100%;gap:1rem;flex-wrap:nowrap}
  .st-key-co_ring [data-testid="stColumn"]{flex:1 1 0;min-width:0}
  .st-key-co_ring > [data-testid="stLayoutWrapper"]:has(> .st-key-co_card_adopt){position:absolute;top:50%;left:50%;z-index:4;
    width:var(--ring);height:var(--ring);transform:translate(-50%,-50%)}
}
%ON% .seg{border-color:var(--co-glow);background-color:#222;transform:translateY(-2px)}
%ON% .seg.feat{border-color:rgba(var(--tint),.55)}
%ON% .seg.round{border-color:#b9a6e6;transform:scale(1.04)}
[class*="st-key-co_card_"]:has(button:focus-visible) .seg{outline:2px solid var(--co-glow);outline-offset:2px}

/* Text starts at the same height on every card, so the names line up; icon and arrow sit in the middle, clear of the circle. */
.seg .body{align-self:start;padding-top:1.1rem;display:flex;flex-direction:column;gap:.45rem;min-width:0}
.seg .head{display:flex;flex-wrap:wrap;align-items:center;gap:.25rem .55rem}
.seg .title{font-weight:600;line-height:1.3}
.seg.feat .title{font-size:1.3rem;color:#dadada}
.seg.round .title{font-size:1.05rem}
.seg .desc{opacity:.78;font-size:.87rem;line-height:1.4}
.seg .co-steps{margin:0}
.seg .co-n{background:#2e2e2e;color:#c6c6c6;transition:background .2s,color .2s}
%ON% .seg .co-n{background:var(--co-blue);color:#e0e0e0}

.tile{width:3rem;height:3rem;border-radius:.9rem;display:grid;place-items:center;background:rgba(var(--tint),.13);
  box-shadow:inset 0 0 0 1px rgba(var(--tint),.28)}
.ico{display:block;width:1.7rem;height:1.7rem;background:color-mix(in srgb,rgb(var(--tint)) 78%,#e0e0e0);
  transform-origin:50% 85%;will-change:transform}
.seg.round .ico{width:1.9rem;height:1.9rem;animation:co-bob 2.2s ease-in-out infinite}
%ICONS%

/* Each card's icon wakes up on hover: ring, bob, tip, flip. */
%ON% .ico-offline{animation:co-ring .45s ease-in-out infinite}
%ON% .ico-simulated{animation:co-bob .65s ease-in-out infinite}
%ON% .ico-compare{animation:co-tip .7s ease-in-out infinite}
%ON% .seg.round .ico{animation-duration:.65s}
%ON% .ico-learn{animation:co-flip .75s ease-in-out infinite}

.go{width:2.1rem;height:2.1rem;border-radius:50%;display:flex;align-items:center;justify-content:center;
  color:rgba(250,250,250,.6);box-shadow:inset 0 0 0 1px rgba(250,250,250,.2);transition:color .2s,background .2s,box-shadow .2s}
.go i{width:14px;height:14px;background:currentColor;transition:transform .25s;
  -webkit-mask:%ARROW% center/contain no-repeat;mask:%ARROW% center/contain no-repeat}
%ON% .go{color:#e0e0e0;background:var(--co-blue);box-shadow:none}
%ON% .go i{transform:translateX(2px)}

@media (min-height:781px) and (min-width:1200px){.seg.feat .title{font-size:1.45rem}.seg .desc{font-size:.95rem}
  .tile{width:3.4rem;height:3.4rem}}
@media (max-width:1199px) and (min-width:641px){.seg.feat .title{font-size:1.1rem}.seg .desc{font-size:.82rem;line-height:1.35}
  .st-key-co_ring{--ring:6rem}.seg.feat{column-gap:.6rem;padding-left:.8rem;padding-right:.8rem}.seg .body{gap:.3rem;padding-top:.6rem}
  .tile{width:2.4rem;height:2.4rem;border-radius:.7rem}.ico{width:1.4rem;height:1.4rem}}

/* Wider than the other pages, up to a limit on a large monitor. */
[data-testid="stMainBlockContainer"]{padding:3.6rem 2.6rem 1.6rem;max-width:82rem}
.co-hero h1{font-size:2.45rem;letter-spacing:-.02em;color:#dcdcdc !important}
@media (max-width:1199px){.co-hero h1{font-size:2rem}}
/* Short sidebar buttons, so the picture beside them is not cut; red marks the one that deletes. */
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has([data-testid^="stBaseButton"]){width:10.2rem !important}
[data-testid="stSidebar"] hr{width:10.2rem}
/* Reset: an open bin above its name in a circle, like Adoption. The lid opens further under the pointer. */
.st-key-open_reset{margin-top:1.8rem}
.st-key-open_reset button{width:5.5rem !important;height:5.5rem;min-height:0;margin:0 auto;padding:.3rem 0 0;border-radius:50%;
  display:flex;flex-direction:column;align-items:center;justify-content:center;gap:.1rem;
  background:#1d1718 !important;border:1.5px solid rgba(224,100,106,.5) !important;color:#dcaeb0 !important;
  box-shadow:0 0 18px rgba(224,100,106,.12);transition:border-color .2s,box-shadow .2s}
.st-key-open_reset button::before{content:"";width:2.6rem;height:2.6rem;flex:none;background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32' fill='none' stroke='%23e0646a' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M8 13h16l-1.300 14.200a2 2 0 0 1-2 1.800h-9.400a2 2 0 0 1-2-1.800z' fill='%23e0646a' fill-opacity='.14'/%3E%3Cpath d='M13.300 17.500l.4 7M18.700 17.500l-.4 7'/%3E%3Cg transform='rotate(24 25 10)'%3E%3Cpath d='M6.500 10h19M13 10V7.500h6V10'/%3E%3C/g%3E%3C/svg%3E") center/contain no-repeat}
.st-key-open_reset button:hover{border-color:rgba(224,100,106,.85) !important;box-shadow:0 0 22px rgba(224,100,106,.25)}
.st-key-open_reset button:hover::before{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32' fill='none' stroke='%23e0646a' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M8 13h16l-1.300 14.200a2 2 0 0 1-2 1.800h-9.400a2 2 0 0 1-2-1.800z' fill='%23e0646a' fill-opacity='.14'/%3E%3Cpath d='M13.300 17.500l.4 7M18.700 17.500l-.4 7'/%3E%3Cg transform='rotate(42 25 10)'%3E%3Cpath d='M6.500 10h19M13 10V7.500h6V10'/%3E%3C/g%3E%3C/svg%3E")}
.st-key-open_reset button > div{flex:none;width:auto;height:auto}
.st-key-open_reset button p{font-size:.88rem;font-weight:600;line-height:1.1}

/* Home fits one screen: no empty space under the sidebar, and tighter spacing in a short (laptop) window. */
[data-testid="stSidebarUserContent"]{padding-bottom:1rem}
@media (max-height:780px) and (min-width:900px){
  [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"]{gap:.65rem}
  [data-testid="stMain"] [data-testid="stColumn"] iframe{height:150px}
  .co-hero h1{padding-top:0}
  .st-key-co_ring{--ring:6.9rem;--row:clamp(8.5rem,calc((100vh - 21.2rem)/2),13rem)}  /* the cards fill what the title leaves */
  [data-testid="stMainBlockContainer"]:has([data-testid="stAlert"]) .st-key-co_ring{--row:8.5rem}
  [data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"]{gap:.6rem}
  [data-testid="stSidebarUserContent"] hr{margin:.75rem 0}
  .co-sb-panel{margin-bottom:1.2rem}
}

@keyframes co-ring{0%,100%{transform:rotate(0)}20%{transform:rotate(18deg)}40%{transform:rotate(-16deg)}
  60%{transform:rotate(12deg)}80%{transform:rotate(-8deg)}}
@keyframes co-bob{0%,100%{transform:translateY(0)}50%{transform:translateY(-4px) scale(1.06)}}
@keyframes co-tip{0%,100%{transform:rotate(0)}30%{transform:rotate(-18deg)}70%{transform:rotate(16deg)}}
@keyframes co-flip{0%,100%{transform:rotateY(0)}50%{transform:rotateY(55deg)}}
@media (prefers-reduced-motion:reduce){.seg,.seg *{animation:none !important;transition:none !important}%ON% .seg{transform:none}}
</style>
"""


def _mask(paths: str, stroke: float) -> str:
    """An outline icon as a CSS mask: st.html drops inline <svg>, but a data URI in a style survives."""
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#000" '
           f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{paths}</svg>')
    return f'url("data:image/svg+xml,{quote(svg)}")'


_ICONS = {
    "learn": '<path d="M12 6.5C10 5 7 4.5 3.5 4.8v13.4c3.5-.3 6.5.2 8.5 1.7 2-1.5 5-2 8.5-1.7V4.8C17 4.5 14 5 12 6.5z"/>'
             '<path d="M12 6.5v13.4"/>',
    "simulated": '<path d="M9.5 3.5h5M10.5 3.5v6L5.3 18.3a1.5 1.5 0 0 0 1.3 2.2h10.8a1.5 1.5 0 0 0 1.3-2.2L13.5 9.5v-6"/>'
                 '<path d="M7.8 14.8h8.4"/>',
    "offline": '<circle cx="12" cy="13.5" r="7.2"/><path d="M12 13.5l2.8-3M9.8 3h4.4M12 3v3.2M18 7l1.3-1.3"/>',
    "compare": '<path d="M12 4v16M8 20h8M5 7h14"/><path d="M5 7l-2.8 6.5a2.9 2.9 0 0 0 5.6 0zM19 7l-2.8 6.5a2.9 2.9 0 0 0 5.6 0z"/>',
    "adopt": '<path d="M9 3v5M15 3v5M6.5 8h11v3.5a5.5 5.5 0 0 1-11 0zM12 17v4"/>',
}


def _wave() -> str:
    """Dotted lines that rise and spread to the right, as a CSS mask; they fade out toward the card's text."""
    lines = []
    for row in range(11):
        pts = " ".join(f"{x},{92 - (x / 400) ** 1.5 * (14 + row * 5.5) - 9 * math.sin(x / 62 + row * .16) + row * 3.2:.1f}"
                       for x in range(0, 401, 10))
        lines.append(f'<polyline points="{pts}" stroke-opacity="{1 - row * .06:.2f}"/>')
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 120" preserveAspectRatio="none"><defs>'
           '<linearGradient id="f"><stop offset=".05" stop-color="#000"/><stop offset="1" stop-color="#fff"/></linearGradient>'
           '<mask id="m" maskUnits="userSpaceOnUse" x="0" y="0" width="400" height="120"><rect width="400" height="120" fill="url(#f)"/></mask></defs>'
           '<g mask="url(#m)" fill="none" stroke="#000" stroke-width="1.3" stroke-linecap="round" stroke-dasharray="0 5">'
           f'{"".join(lines)}</g></svg>')
    return f'url("data:image/svg+xml,{quote(svg)}")'


_CSS = (_CSS.replace("%ON%", _ON).replace("%WAVE%", _wave())
        .replace("%ICONS%", "\n".join(f".ico-{mode}{{-webkit-mask:{m} center/contain no-repeat;mask:{m} center/contain no-repeat}}"
                                      for mode, m in ((k, _mask(v, 1.6)) for k, v in _ICONS.items())))
        .replace("%ARROW%", _mask('<path d="M3.75 12h16.5M14.25 6l6 6-6 6"/>', 2.7)))


def styles() -> None:
    """Card styles; call once on the page before the cards."""
    st.html(_CSS)


def _chip(chip: tuple[str, str] | None) -> str:
    return f'<span class="co-chip co-{chip[1]}">{escape(chip[0])}</span>' if chip else ""


def _steps(names: list[str]) -> str:
    bits = [f'<span class="co-step"><span class="co-n">{i}</span>{escape(name)}</span>'
            for i, name in enumerate(names, 1)]
    return f'<div class="co-steps">{"<span class=co-arr>→</span>".join(bits)}</div>'


def _clickable(mode: str, html: str, label: str, on_click: Callable, args: tuple) -> None:
    with st.container(key=f"co_card_{mode}"):
        st.html(html)
        st.button(label, key=f"open_{mode}", on_click=on_click, args=args)


def _ico(mode: str) -> str:
    return f'<span class="ico ico-{escape(mode)}" aria-hidden="true"></span>'


def feature(mode: str, title: str, chip: tuple[str, str] | None, desc: str | None, steps: list[str],
            on_click: Callable, args: tuple) -> None:
    """A wide card: icon, name and status, purpose, and the numbered steps where the page has them."""
    body = (f'<span class="body"><span class="head"><span class="title">{escape(title)}</span>'
            f'{_chip(chip)}</span>'
            + (f'<span class="desc">{escape(desc)}</span>' if desc else "")
            + (_steps(steps) if steps else "") + "</span>")
    html = f'<div class="seg feat"><span class="tile">{_ico(mode)}</span>{body}<span class="go"><i aria-hidden="true"></i></span></div>'
    _clickable(mode, html, f"Open {title}", on_click, args)


def circle(mode: str, title: str, on_click: Callable, args: tuple) -> None:
    """A round card that sits where the four wide ones meet: the icon, always gently moving, and the name."""
    html = (f'<div class="seg round">{_ico(mode)}<span class="title">{escape(title)}</span></div>')
    _clickable(mode, html, f"Open {title}", on_click, args)
