"""Full DNS packet decode for live-dashboard pcaps (convincing panel view)."""

from __future__ import annotations

import socket
import struct
import sys
from pathlib import Path

import dns.flags
import dns.message
import dns.rdatatype
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from cipherops.pcap import _records  # noqa: E402

NAMES = {
    "10.53.0.100": "client",
    "10.53.0.53": "unbound",
    "10.53.0.2": "root",
}
MTL_FULL = 65050
MTL_ALGS = (130, 112, 118)        # SLH-DSA-MTL; the ietf127 stack's numbers for SLH-DSA-MTL and ML-DSA-44-MTL

PHASE_LABELS = {
    "client_query": "Client asks Unbound",
    "referral_root": "Root referral (NS/DS)",
    "referral_tld": "TLD referral (NS/DS)",
    "auth_answer": "Authoritative answer",
    "dnskey_fetch": "DNSKEY / trust material",
    "mtl_ladder_tcp": "MTL full ladder (TCP)",
    "client_answer": "Unbound answers client",
    "tcp_noise": "TCP handshake / ACK",
    "other": "Other",
}


def _name(ip: str) -> str:
    if ip in NAMES:
        return NAMES[ip]
    if ip.startswith("10.53.0."):
        last = int(ip.rsplit(".", 1)[1])
        if 11 <= last < 20:
            return f"tld-{last}"
        if 21 <= last < 50:
            return f"sld-{last}"
    return ip


def _role(label: str) -> str:
    if label == "client":
        return "client"
    if label == "unbound":
        return "unbound"
    if label == "root":
        return "root"
    if label.startswith("tld"):
        return "tld"
    if label.startswith("sld"):
        return "sld"
    return "other"


def _lists_ladders(recs) -> bool:
    """True for captures of the ietf127 stack. There every upstream query carries option 65050 to list the resolver's
    ladders, and the servers echo it empty; on the older stacks the option itself asks for a full signature."""
    echo = struct.pack(">HH", MTL_FULL, 0)
    for _, ip in recs:
        body = ip[(ip[0] & 0x0F) * 4:] if len(ip) >= 20 else b""
        if len(body) > 8 and ip[9] == 17 and body[:2] == struct.pack(">H", 53) and echo in body[8:][-64:]:
            return True
    return False


def _describe(wire: bytes, asks_full: bool = True) -> dict:
    try:
        m = dns.message.from_wire(wire, ignore_trailing=True)
    except Exception as e:  # noqa: BLE001
        return {"summary": f"(undecodable: {e})", "qname": "", "qtype": "", "rcode": "",
                "flags": "", "ad": False, "aa": False, "tc": False, "mtl_full": False,
                "rrsigs": "", "an": 0, "ns": 0, "is_resp": False}
    q = m.question[0] if m.question else None
    mtl_full = asks_full and any(o.otype == MTL_FULL for o in (m.options or []))
    sigs = []
    for sec in (m.answer, m.authority):
        for rrset in sec:
            if rrset.rdtype != dns.rdatatype.RRSIG:
                continue
            for rd in rrset:
                kind = ""
                if rd.algorithm in MTL_ALGS and rd.signature:
                    kind = {0: "condensed", 1: "FULL", 2: "condensed"}.get(rd.signature[0], "?")
                sigs.append(
                    f"{dns.rdatatype.to_text(rd.type_covered)} alg{rd.algorithm} "
                    f"{len(rd.signature)}B{('/' + kind) if kind else ''}"
                )
    is_resp = bool(m.flags & dns.flags.QR)
    summary = ("RESP" if is_resp else "QUERY")
    if q is not None:
        summary += f" {q.name} {dns.rdatatype.to_text(q.rdtype)}"
    if is_resp:
        summary += f" {dns.rcode.to_text(m.rcode())}"
    if mtl_full:
        summary += " [MTL-FULL]"
    if sigs:
        summary += " | " + "; ".join(sigs[:4])
    return {
        "summary": summary,
        "qname": q.name.to_text() if q is not None else "",
        "qtype": dns.rdatatype.to_text(q.rdtype) if q is not None else "",
        "rcode": dns.rcode.to_text(m.rcode()) if is_resp else "",
        "flags": dns.flags.to_text(m.flags),
        "ad": bool(m.flags & dns.flags.AD),
        "aa": bool(m.flags & dns.flags.AA),
        "tc": bool(m.flags & dns.flags.TC),
        "mtl_full": mtl_full,
        "rrsigs": "; ".join(sigs),
        "an": sum(len(r) for r in m.answer),
        "ns": sum(len(r) for r in m.authority),
        "is_resp": is_resp,
    }


def _phase_for_row(hop: str, info: dict, proto: str) -> str:
    summary = str(info.get("summary") or "")
    if proto == "TCP" and summary.startswith("TCP[") and "QUERY" not in summary and "RESP" not in summary:
        return "tcp_noise"
    if "(segment of" in summary and "RESP" not in summary and "QUERY" not in summary:
        return "tcp_noise"

    parts = hop.split(" → ")
    if len(parts) != 2:
        return "other"
    src, dst = _role(parts[0]), _role(parts[1])
    qtype = info.get("qtype") or ""
    is_resp = bool(info.get("is_resp"))
    aa = bool(info.get("aa"))
    mtl_full = bool(info.get("mtl_full"))
    rrsigs = str(info.get("rrsigs") or "")
    has_full = "FULL" in rrsigs

    if src == "client" and dst == "unbound" and not is_resp:
        return "client_query"
    if src == "unbound" and dst == "client" and is_resp:
        return "client_answer"

    if qtype == "DNSKEY" or mtl_full or has_full:
        if proto == "TCP" or has_full or mtl_full:
            return "mtl_ladder_tcp" if (mtl_full or has_full or proto == "TCP") else "dnskey_fetch"
        return "dnskey_fetch"

    if not is_resp:
        if dst == "root":
            return "referral_root"
        if dst == "tld":
            return "referral_tld"
        if dst == "sld":
            return "auth_answer"
        return "other"

    # responses
    if src == "root":
        return "referral_root"
    if src == "tld" and not aa:
        return "referral_tld"
    if src == "tld" and aa and qtype == "DNSKEY":
        return "dnskey_fetch"
    if src == "tld":
        return "referral_tld"
    if src == "sld" and aa:
        return "auth_answer" if qtype != "DNSKEY" else "dnskey_fetch"
    if src == "sld":
        return "auth_answer"
    return "other"


def decode_pcap(path: Path | str) -> pd.DataFrame:
    path = Path(path)
    if not path.exists() or path.stat().st_size < 24:
        return pd.DataFrame()
    recs = list(_records(path.read_bytes()))
    if not recs:
        return pd.DataFrame()
    t0 = recs[0][0]
    asks_full = not _lists_ladders(recs)
    streams: dict = {}
    rows = []
    for no, (ts, ip) in enumerate(recs, 1):
        if len(ip) < 20 or ip[0] >> 4 != 4:
            continue
        ihl = (ip[0] & 0x0F) * 4
        total = struct.unpack(">H", ip[2:4])[0]
        body = ip[ihl:total]
        src, dst = socket.inet_ntoa(ip[12:16]), socket.inet_ntoa(ip[16:20])
        hop = f"{_name(src)} → {_name(dst)}"
        ms = round((ts - t0) * 1000, 2)
        base = {"src_ip": src, "dst_ip": dst, "hop": hop, "ms": ms, "#": no}
        if ip[9] == 17 and len(body) >= 8:
            ulen = struct.unpack(">H", body[4:6])[0]
            dns_len = max(ulen - 8, 0)
            info = _describe(body[8:8 + dns_len], asks_full) if dns_len >= 4 else {
                "summary": "(short)", "qname": "", "qtype": "", "rcode": "", "flags": "",
                "ad": False, "aa": False, "tc": False, "mtl_full": False, "rrsigs": "",
                "an": 0, "ns": 0, "is_resp": False,
            }
            phase = _phase_for_row(hop, info, "UDP")
            rows.append({
                **base, "proto": "UDP", "bytes": dns_len, "dns_bytes": dns_len,
                "phase": phase, "phase_label": PHASE_LABELS.get(phase, phase), **info,
            })
        elif ip[9] == 6 and len(body) >= 20:
            sport, dport, seq = struct.unpack(">HHI", body[:8])
            off = (body[12] >> 4) * 4
            flags = "".join(n for b, n in ((2, "S"), (16, "."), (8, "P"), (1, "F"), (4, "R")) if body[13] & b)
            data = body[off:]
            key = (src, sport, dst, dport)
            st = streams.setdefault(key, {"buf": b""})
            summary = f"TCP[{flags}]"
            info = {"summary": summary, "qname": "", "qtype": "", "rcode": "", "flags": "",
                    "ad": False, "aa": False, "tc": False, "mtl_full": False, "rrsigs": "",
                    "an": 0, "ns": 0, "is_resp": False}
            # Wire bytes = this TCP segment payload. dns_bytes = reassembled DNS
            # message length when this segment completed a message (TCP length prefix).
            dns_bytes = None
            pending_dns = None
            if data:
                st["buf"] += data
                parts = []
                while len(st["buf"]) >= 2:
                    ln = struct.unpack(">H", st["buf"][:2])[0]
                    if len(st["buf"]) < 2 + ln:
                        parts.append(f"(segment of {ln} B DNS)")
                        pending_dns = ln
                        break
                    info = _describe(st["buf"][2:2 + ln], asks_full)
                    parts.append(f"len={ln} {info['summary']}")
                    dns_bytes = ln
                    st["buf"] = st["buf"][2 + ln:]
                info = {**info, "summary": " | ".join(parts) if parts else summary}
            phase = _phase_for_row(hop, info, "TCP")
            rows.append({
                **base, "proto": "TCP", "bytes": len(data),
                "dns_bytes": dns_bytes if dns_bytes is not None else pending_dns,
                "phase": phase, "phase_label": PHASE_LABELS.get(phase, phase), **info,
            })
    return pd.DataFrame(rows)


def wire_summary(df: pd.DataFrame) -> dict:
    """Client↔unbound vs upstream byte totals and MTL FULL count."""
    if df is None or df.empty:
        return {"client_bytes": 0, "upstream_bytes": 0, "packets": 0, "mtl_full_packets": 0}
    # hops that include "client"
    is_client = df["hop"].astype(str).str.contains("client")
    client_bytes = int(df.loc[is_client, "bytes"].sum())
    upstream_bytes = int(df.loc[~is_client, "bytes"].sum())
    mtl_full = int(
        ((df["mtl_full"] == True) | df["rrsigs"].astype(str).str.contains("FULL", na=False)).sum()  # noqa: E712
    )
    return {
        "client_bytes": client_bytes,
        "upstream_bytes": upstream_bytes,
        "packets": len(df),
        "mtl_full_packets": mtl_full,
    }


_SEQ_ACTORS = ("Client", "Unbound", "Root", "TLD", "SLD")


def _actor_from_endpoint(label: str) -> str | None:
    """Map a hop endpoint (name or 10.53.0.x) to a sequence-diagram actor."""
    lab = str(label or "").strip()
    if not lab or lab.lower() in {"nan", "none"}:
        return None
    low = lab.lower()
    if low == "client" or lab.endswith(".100"):
        return "Client"
    if low == "unbound" or lab.endswith(".53"):
        return "Unbound"
    if low == "root" or lab.endswith(".2"):
        return "Root"
    if low.startswith("tld"):
        return "TLD"
    if low.startswith("sld"):
        return "SLD"
    # Raw lab addresses: TLD .11-.19, SLD .21-.49
    if lab.startswith("10.53.0."):
        try:
            last = int(lab.rsplit(".", 1)[1])
        except ValueError:
            return None
        if 11 <= last < 20:
            return "TLD"
        if 21 <= last < 50:
            return "SLD"
    return None


def _split_hop(hop: str) -> tuple[str, str] | None:
    text = str(hop or "")
    for sep in (" → ", " →", "→ ", "→", " -> ", "->"):
        if sep in text:
            a, b = text.split(sep, 1)
            a, b = a.strip(), b.strip()
            if a and b:
                return a, b
    return None


def _seq_label(row) -> str:
    qname = str(row.get("qname") or "")
    qtype = str(row.get("qtype") or "")
    phase = str(row.get("phase") or "")
    if qname.lower() in {"nan", "none"}:
        qname = ""
    if qtype.lower() in {"nan", "none"}:
        qtype = ""
    disp = qname.rstrip(".") if qname and qname != "." else ("root" if qname == "." else "")
    label = f"{qtype} {disp}".strip() if (qtype or disp) else (phase or "msg")
    if bool(row.get("is_resp")):
        rcode = str(row.get("rcode") or "").strip()
        if rcode.lower() in {"nan", "none"}:
            rcode = ""
        full = ("FULL" in str(row.get("rrsigs") or "")) or bool(row.get("mtl_full"))
        # Real rcode beats the hop phase. Root NXDOMAIN was tagged [referral]
        # and, sitting next to a later SLD query, looked like Root answered the SLD.
        if rcode and rcode not in {"NOERROR"}:
            note = f"{rcode} MTL-FULL" if full else rcode
        elif full:
            note = "MTL-FULL"
        elif row.get("ad"):
            note = "AD"
        elif row.get("tc"):
            note = "TC referral" if phase.startswith("referral") else "TC"
        elif phase.startswith("referral"):
            note = "referral"
        else:
            note = "OK"
        label = f"{label} [{note}]".strip()
    return " ".join(str(label).replace("\n", " ").split())[:72] or "msg"


def format_bytes(n) -> str:
    """Humanize byte counts for arrow chips (B under 1 KB)."""
    try:
        v = int(n)
    except (TypeError, ValueError):
        return "?"
    if v < 1024:
        return f"{v} B"
    if v < 1024 * 1024:
        return f"{v / 1024:.1f} KB"
    return f"{v / (1024 * 1024):.2f} MB"


def _row_num(row, key: str, default: float = 0.0) -> float:
    try:
        v = row.get(key)
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def build_sequence_steps(df: pd.DataFrame) -> list[dict]:
    """Build sequence steps only from this capture — never a canned diagram."""
    if df is None or df.empty:
        return []
    interesting = df[df["phase"] != "tcp_noise"].copy() if "phase" in df.columns else df
    if interesting.empty:
        interesting = df

    steps: list[dict] = []
    seen: set[tuple] = set()
    prev_ms: float | None = None
    for _, r in interesting.iterrows():
        parts = _split_hop(str(r.get("hop") or ""))
        if not parts:
            src = _actor_from_endpoint(str(r.get("src_ip") or ""))
            dst = _actor_from_endpoint(str(r.get("dst_ip") or ""))
        else:
            src = _actor_from_endpoint(parts[0])
            dst = _actor_from_endpoint(parts[1])
        if not src or not dst or src == dst:
            continue
        is_resp = bool(r.get("is_resp"))
        label = _seq_label(r)
        key = (src, dst, label, is_resp)
        if key in seen:
            continue
        seen.add(key)
        ms = _row_num(r, "ms", 0.0)
        delta = None if prev_ms is None else round(ms - prev_ms, 2)
        prev_ms = ms
        phase = str(r.get("phase") or "")
        mtl_full = bool(r.get("mtl_full")) or ("FULL" in str(r.get("rrsigs") or ""))
        try:
            packet_no = int(_row_num(r, "#", len(steps) + 1))
        except (TypeError, ValueError):
            packet_no = len(steps) + 1
        # Prefer reassembled DNS length over TCP segment size so Max answer
        # matches Queries tcp_response_bytes / summary len=… (not one segment).
        dns_b = _row_num(r, "dns_bytes", 0.0)
        wire_b = _row_num(r, "bytes", 0.0)
        show_b = int(dns_b if dns_b > 0 else wire_b)
        steps.append({
            "src": src,
            "dst": dst,
            "label": label,
            "response": is_resp,
            "bytes": show_b,
            "wire_bytes": int(wire_b),
            "ms": round(ms, 2),
            "delta_ms": delta,
            "packet_no": packet_no,
            "phase": phase,
            "phase_label": str(r.get("phase_label") or PHASE_LABELS.get(phase, phase) or ""),
            "proto": str(r.get("proto") or ""),
            "mtl_full": mtl_full,
            "ad": bool(r.get("ad")),
            "rcode": str(r.get("rcode") or ""),
        })
    return steps


def sequence_summary(steps: list[dict]) -> dict:
    """Compact metrics for the sequence chrome strip."""
    if not steps:
        return {
            "messages": 0,
            "client_bytes": 0,
            "max_bytes": 0,
            "span_ms": 0.0,
            "mtl_full": 0,
        }
    client_bytes = 0
    for s in steps:
        pair = {s["src"], s["dst"]}
        if "Client" in pair:
            client_bytes += int(s.get("bytes") or 0)
    sizes = [int(s.get("bytes") or 0) for s in steps]
    times = [float(s.get("ms") or 0) for s in steps]
    return {
        "messages": len(steps),
        "client_bytes": client_bytes,
        "max_bytes": max(sizes) if sizes else 0,
        "span_ms": round(max(times) - min(times), 2) if times else 0.0,
        "mtl_full": sum(1 for s in steps if s.get("mtl_full")),
    }


def _arrow_display_label(step: dict) -> str:
    size = format_bytes(step.get("bytes"))
    base = str(step.get("label") or "msg")
    return f"{base} · {size}"


def _hover_text(step: dict) -> str:
    delta = step.get("delta_ms")
    delta_s = "—" if delta is None else f"{delta} ms"
    flags = []
    if step.get("ad"):
        flags.append("AD")
    if step.get("mtl_full"):
        flags.append("MTL-FULL")
    if str(step.get("phase") or "").startswith("referral"):
        flags.append("referral")
    flag_s = ", ".join(flags) if flags else "—"
    kind = "response" if step.get("response") else "query"
    return (
        f"<b>{step['src']} → {step['dst']}</b><br>"
        f"{step.get('label') or 'msg'}<br>"
        f"Bytes: <b>{int(step.get('bytes') or 0):,}</b> ({format_bytes(step.get('bytes'))})<br>"
        f"t = {step.get('ms', 0)} ms · Δ = {delta_s}<br>"
        f"Packet #{step.get('packet_no', '?')} · {step.get('proto') or '?'} · {kind}<br>"
        f"Phase: {step.get('phase_label') or step.get('phase') or '—'}<br>"
        f"Flags: {flag_s}"
    )


def sequence_plotly_figure(steps: list[dict]):
    """Interactive sequence diagram with size on arrows and rich hover."""
    import plotly.graph_objects as go

    if not steps:
        raise ValueError("no sequence steps to draw")

    actors = list(_SEQ_ACTORS)
    xpos = {a: i for i, a in enumerate(actors)}
    n = len(steps)
    fig = go.Figure()

    # Lifelines
    y_top, y_bot = -0.35, n - 0.15
    for a in actors:
        x = xpos[a]
        fig.add_shape(
            type="line", x0=x, x1=x, y0=y_top, y1=y_bot,
            line=dict(color="#888888", width=1.5),
        )
        for y in (y_top - 0.15, y_bot + 0.25):
            fig.add_annotation(
                x=x, y=y, text=f"<b>{a}</b>", showarrow=False,
                bgcolor="#eef3ff", bordercolor="#111111", borderwidth=1,
                font=dict(size=12, color="#111111"),
            )

    max_b = max((int(s.get("bytes") or 0) for s in steps), default=1) or 1

    for i, step in enumerate(steps):
        src, dst = step["src"], step["dst"]
        if src not in xpos or dst not in xpos:
            continue
        x0, x1 = xpos[src], xpos[dst]
        y = float(i)
        nbytes = int(step.get("bytes") or 0)
        # Stroke width scales mildly with payload (1.5 … 4.5)
        width = 1.5 + 3.0 * min(nbytes / max_b, 1.0)
        if step.get("mtl_full"):
            color = "#C4782A"
        elif step.get("response"):
            color = "#1F4E79"
        else:
            color = "#111111"
        dash = "dash" if step.get("response") else "solid"
        direction = 1.0 if x1 > x0 else -1.0

        # Shaft runs exactly lifeline-to-lifeline so both ends touch the actor spines.
        fig.add_trace(go.Scatter(
            x=[x0, x1], y=[y, y],
            mode="lines",
            line=dict(color=color, width=width, dash=dash),
            hoverinfo="skip",
            showlegend=False,
        ))
        # Arrowhead only: a very short solid stub whose tip sits on the destination lifeline.
        fig.add_annotation(
            x=x1, y=y, ax=x1 - direction * 0.07, ay=y,
            xref="x", yref="y", axref="x", ayref="y",
            showarrow=True,
            arrowhead=2, arrowsize=1.4, arrowwidth=min(width, 2.5),
            arrowcolor=color,
            standoff=0, startstandoff=0,
        )
        # Hover target stays on the shaft; the readable label is anchored at the
        # SENDER. A centered label on Unbound→SLD was landing on Root/TLD and
        # looked like the wrong server had answered.
        fig.add_trace(go.Scatter(
            x=[(x0 + x1) / 2], y=[y],
            mode="markers",
            marker=dict(size=14, color="rgba(255,255,255,0.01)"),
            hovertext=[_hover_text(step)],
            hoverinfo="text",
            showlegend=False,
        ))
        span = x1 - x0
        if span >= 0:
            lx = x0 + min(0.12, abs(span) * 0.08)
            xanchor = "left"
        else:
            lx = x0 - min(0.12, abs(span) * 0.08)
            xanchor = "right"
        fig.add_annotation(
            x=lx, y=y, text=_arrow_display_label(step),
            showarrow=False, xanchor=xanchor, yanchor="bottom",
            yshift=1,
            font=dict(size=10, color="#111111"),
            bgcolor="rgba(255,255,255,0.92)",
        )

    # Legend proxies
    fig.add_trace(go.Scatter(
        x=[None], y=[None], mode="lines",
        line=dict(color="#111111", width=2, dash="solid"),
        name="Query",
    ))
    fig.add_trace(go.Scatter(
        x=[None], y=[None], mode="lines",
        line=dict(color="#1F4E79", width=2, dash="dash"),
        name="Response",
    ))
    fig.add_trace(go.Scatter(
        x=[None], y=[None], mode="lines",
        line=dict(color="#C4782A", width=3, dash="solid"),
        name="MTL-FULL",
    ))

    # Force light-theme ink: Streamlit dark theme otherwise paints legend/hover white-on-white.
    fig.update_layout(
        template="plotly_white",
        height=max(520, 160 + 58 * n),
        margin=dict(l=40, r=40, t=72, b=48),
        plot_bgcolor="#ffffff",
        paper_bgcolor="#ffffff",
        font=dict(color="#111111", size=12),
        xaxis=dict(
            range=[-0.5, len(actors) - 0.5],
            tickvals=list(range(len(actors))),
            ticktext=actors,
            showgrid=False, zeroline=False, visible=False,
        ),
        yaxis=dict(
            range=[n - 0.25, -1.05],
            showgrid=False, zeroline=False, visible=False,
            autorange=False,
        ),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.08,
            x=0,
            font=dict(color="#111111", size=13),
            bgcolor="#ffffff",
            bordercolor="#bbbbbb",
            borderwidth=1,
            itemsizing="constant",
        ),
        hoverlabel=dict(
            bgcolor="#ffffff",
            bordercolor="#222222",
            font=dict(size=13, color="#111111", family="Segoe UI, Arial, sans-serif"),
            align="left",
        ),
        hovermode="closest",
    )
    # Pin legend/hover colors even if a parent theme tries to restyle traces
    fig.update_traces(selector=dict(name="Query"), line=dict(color="#111111"))
    fig.update_traces(selector=dict(name="Response"), line=dict(color="#1F4E79"))
    fig.update_traces(selector=dict(name="MTL-FULL"), line=dict(color="#C4782A"))
    return fig


def sequence_png_bytes(steps: list[dict]) -> bytes:
    """Render a high-contrast sequence diagram (white bg, dark ink) via matplotlib."""
    import io

    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

    if not steps:
        raise ValueError("no sequence steps to draw")
    actors = list(_SEQ_ACTORS)
    xpos = {a: i for i, a in enumerate(actors)}
    n = max(len(steps), 1)
    fig_h = max(3.5, 1.2 + 0.55 * n)
    fig, ax = plt.subplots(figsize=(10.5, fig_h), dpi=140)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")
    ax.set_xlim(-0.35, len(actors) - 0.65)
    ax.set_ylim(n + 0.85, -0.55)
    ax.axis("off")

    max_b = max((int(s.get("bytes") or 0) for s in steps), default=1) or 1

    for a, x in xpos.items():
        ax.plot([x, x], [-0.15, n + 0.35], color="#444444", lw=1.2, zorder=1)
        for y in (-0.35, n + 0.55):
            box = FancyBboxPatch(
                (x - 0.38, y - 0.18),
                0.76,
                0.36,
                boxstyle="round,pad=0.02,rounding_size=0.05",
                linewidth=1.2,
                edgecolor="#111111",
                facecolor="#eef3ff",
                zorder=3,
            )
            ax.add_patch(box)
            ax.text(x, y, a, ha="center", va="center", fontsize=10, fontweight="bold",
                    color="#111111", zorder=4)

    for i, step in enumerate(steps):
        y = i + 0.35
        x0, x1 = xpos[step["src"]], xpos[step["dst"]]
        nbytes = int(step.get("bytes") or 0)
        width = 1.4 + 2.5 * min(nbytes / max_b, 1.0)
        if step.get("mtl_full"):
            color = "#C4782A"
        else:
            color = "#111111"
        ls = "--" if step.get("response") else "-"
        arrow = FancyArrowPatch(
            (x0, y),
            (x1, y),
            arrowstyle="-|>",
            mutation_scale=12,
            linewidth=width,
            linestyle=ls,
            color=color,
            connectionstyle="arc3,rad=0",
            zorder=2,
        )
        ax.add_patch(arrow)
        span = x1 - x0
        if span >= 0:
            tx = x0 + min(0.15, abs(span) * 0.12)
            ha = "left"
        else:
            tx = x0 - min(0.15, abs(span) * 0.12)
            ha = "right"
        ax.text(
            tx,
            y - 0.02,
            _arrow_display_label(step),
            ha=ha,
            va="bottom",
            fontsize=7.5,
            color="#111111",
            zorder=5,
            bbox=dict(boxstyle="round,pad=0.15", facecolor="#ffffff", edgecolor="#cccccc", linewidth=0.4),
        )

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=140, facecolor="#ffffff", bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)
    return buf.getvalue()


def build_story(df: pd.DataFrame) -> list[str]:
    """Numbered plain-English steps from phase-tagged packets (DNS only)."""
    if df is None or df.empty:
        return []
    interesting = df[df["phase"] != "tcp_noise"].copy()
    if interesting.empty:
        interesting = df
    steps: list[str] = []
    seen: set[tuple] = set()

    for _, r in interesting.iterrows():
        phase = r.get("phase") or "other"
        qname = r.get("qname") or ""
        qtype = r.get("qtype") or ""
        hop = r.get("hop") or ""
        is_resp = bool(r.get("is_resp"))
        key = (phase, hop, qname, qtype, is_resp, bool(r.get("mtl_full")), "FULL" in str(r.get("rrsigs") or ""))
        # allow a few repeats for distinct hops but collapse identical
        if key in seen:
            continue
        seen.add(key)

        if phase == "client_query":
            steps.append(
                f"Client asks Unbound for `{qname} {qtype}`. Unbound does not know the answer yet."
            )
        elif phase == "referral_root" and not is_resp:
            steps.append(
                f"Unbound asks the **root** for `{qname} {qtype}` "
                f"(often just the TLD label — root does not store the full hostname)."
            )
        elif phase == "referral_root" and is_resp:
            steps.append(
                "Root answers with a **referral**: NS/DS for the next zone (not the final A record). "
                "That DS starts the DNSSEC chain toward the TLD."
            )
        elif phase == "referral_tld" and not is_resp:
            steps.append(
                f"Unbound asks the **TLD** for `{qname} {qtype}` — walking one label deeper."
            )
        elif phase == "referral_tld" and is_resp:
            steps.append(
                "TLD returns another **referral** (NS/DS) toward the second-level zone."
            )
        elif phase == "auth_answer" and not is_resp:
            steps.append(
                f"Unbound asks the **SLD** authoritative server for `{qname} {qtype}`."
            )
        elif phase == "auth_answer" and is_resp:
            aa = " (AA=authoritative)" if r.get("aa") else ""
            steps.append(
                f"SLD answers `{qname} {qtype}`{aa}. "
                + ("RRSIGs present for Unbound to check." if r.get("rrsigs") else "")
            )
        elif phase == "dnskey_fetch" and not is_resp:
            steps.append(
                f"Unbound fetches `{qname} {qtype}` to obtain keys for validation."
            )
        elif phase == "dnskey_fetch" and is_resp:
            steps.append(
                f"DNSKEY answer for `{qname}` arrives"
                + (" with condensed MTL RRSIG." if "condensed" in str(r.get("rrsigs")) else ".")
            )
        elif phase == "mtl_ladder_tcp" and not is_resp:
            steps.append(
                f"Unbound requests **MTL-FULL** for `{qname}` "
                f"(ladder too large for UDP → TCP)."
            )
        elif phase == "mtl_ladder_tcp" and is_resp:
            dns_b = int(r.get("dns_bytes") or 0)
            seg_b = int(r.get("bytes") or 0)
            if dns_b > 0 and dns_b != seg_b:
                size_note = f"DNS message {dns_b:,} B (this TCP segment {seg_b:,} B)"
            else:
                size_note = f"~{dns_b or seg_b:,} B"
            steps.append(f"Full MTL ladder received for `{qname}` ({size_note}).")
        elif phase == "client_answer":
            ad = "AD=1 (validated)" if r.get("ad") else "AD=0"
            dns_b = int(r.get("dns_bytes") or r.get("bytes") or 0)
            steps.append(
                f"Unbound returns `{qname} {qtype}` to the client — {ad}, "
                f"{dns_b:,} B DNS message to the stub."
            )
        else:
            if qname:
                steps.append(f"{hop}: {r.get('summary')}")

    # number them
    return [f"{i}. {s}" for i, s in enumerate(steps, 1)]
