"""Recompute per-hop counts of run 20261014-142918 from its packet captures and derive response sizes.

usage: python analyse_captures.py RUN_DIR OUT_DIR   (needs pandas and dnspython; src/cipherops on PYTHONPATH)
Writes capture_check.csv  - one row per cold capture: recomputed totals, compared with passes.csv
       response_sizes.csv - sizes of the upstream DNS responses and RRSIGs in every cold capture
       full_requests.csv  - every mtl-mode-full (EDNS 65050) query Unbound sent to the root, MTL cold passes
"""
import re
import sys
from pathlib import Path

import dns.flags
import dns.message
import dns.rdatatype
import pandas as pd

from cipherops.pcap import read, _records
import socket
import struct

UB, ROOT, CLIENT = "10.53.0.53", "10.53.0.2", "10.53.0.100"
TIER = {CLIENT: "client", ROOT: "root", "10.53.0.11": "tld", "10.53.0.12": "tld", "10.53.0.21": "sld", "10.53.0.22": "sld"}
run, out = Path(sys.argv[1]), Path(sys.argv[2])
passes = pd.read_csv(run / "passes.csv")


def messages(path):
    """Yield (t, src, dst, transport, wire) for each DNS message; TCP reassembled per direction by sequence number."""
    streams, t0 = {}, None
    for ts, ip in _records(path.read_bytes()):
        t0 = ts if t0 is None else t0
        ihl = (ip[0] & 15) * 4
        body = ip[ihl:struct.unpack(">H", ip[2:4])[0]]
        src, dst = socket.inet_ntoa(ip[12:16]), socket.inet_ntoa(ip[16:20])
        if ip[9] == 17:
            n = struct.unpack(">H", body[4:6])[0]
            yield ts - t0, src, dst, "udp", n - 8, body[8:n]
        elif ip[9] == 6:
            sp, dp, seq = struct.unpack(">HHI", body[:8])
            data = body[(body[12] >> 4) * 4:]
            k = (src, sp, dst, dp)
            if body[13] & 2:
                streams[k] = [(seq + 1) % 2**32, b""]
            elif data:
                st = streams.setdefault(k, [seq, b""])
                skip = (st[0] - seq) % 2**32
                if skip >= len(data):
                    if skip < 2**31:
                        continue
                    raise RuntimeError(f"gap in TCP stream {k} of {path.name}")
                st[1] += data[skip:]
                st[0] = (seq + len(data)) % 2**32
                while len(st[1]) >= 2 and len(st[1]) >= 2 + struct.unpack(">H", st[1][:2])[0]:
                    n = struct.unpack(">H", st[1][:2])[0]
                    yield ts - t0, src, dst, "tcp", n, st[1][2:2 + n]
                    st[1] = st[1][2 + n:]


chk, sizes, full = [], [], []
for path in sorted((run / "pcap").glob("*-cold.pcap")):
    m = re.match(r"(.+)-(1232|4096)-(lan|wan)-t(\d)-cold", path.stem)
    key = dict(zip(("scenario", "udp_limit", "profile", "trial"), (m[1], int(m[2]), m[3], int(m[4]))))
    df = read(path)
    up = df[(df.src != CLIENT) & (df.dst != CLIENT) & df.proto.isin(["UDP", "TCP"])]
    got = {"upstream_bytes": int(up.payload.sum()),
           "upstream_queries": int(((up.dns_qr == False) & (up.payload > 0)).sum()),  # noqa: E712
           "upstream_truncated": int(((up.proto == "UDP") & (up.dns_tc == True)).sum()),  # noqa: E712
           "upstream_tcp_connections": int((up.tcp_flags == "SYN").sum())}
    p = passes[(passes["pass"] == "cold") & (passes[list(key)] == pd.Series(key)).all(axis=1)].iloc[0]
    chk.append({**key, **got, "matches_passes_csv": all(int(p[k]) == v for k, v in got.items())})

    udpq = udptc = tcpq = 0
    udp_ok, tcp_len, sig, ttypes, nfull = [], [], set(), {}, 0
    for t, src, dst, tr, n, wire in messages(path):
        if CLIENT in (src, dst):
            continue
        try:
            q = dns.message.from_wire(wire, ignore_trailing=True)
        except Exception:  # noqa: BLE001 - UDP datagram whose later IP fragments were not captured
            udp_ok.append(n)
            continue
        isfull = any(o.otype == 65050 for o in q.options)
        if not q.flags & dns.flags.QR:
            udpq += tr == "udp"
            tcpq += tr == "tcp"
            if isfull and tr == "udp":
                nfull += 1
            if isfull and dst == ROOT:
                full.append({**key, "ms": round(t * 1000, 2), "transport": tr, "qname": str(q.question[0].name),
                             "qtype": dns.rdatatype.to_text(q.question[0].rdtype)})
            continue
        if tr == "udp" and q.flags & dns.flags.TC:
            udptc += 1
        elif tr == "udp":
            udp_ok.append(n)
        else:
            tcp_len.append(n)
        for s in (q.answer, q.authority):
            for rr in s:
                if rr.rdtype == dns.rdatatype.RRSIG:
                    sig |= {(rd.algorithm, len(rd.signature)) for rd in rr}
    sizes.append({**key, "udp_queries": udpq, "udp_truncated": udptc, "udp_full_option_queries": nfull, "tcp_queries": tcpq,
                  "udp_untruncated_responses": len(udp_ok), "udp_response_max": max(udp_ok, default=None),
                  "tcp_responses": len(tcp_len), "tcp_response_min": min(tcp_len, default=None),
                  "tcp_response_max": max(tcp_len, default=None),
                  "rrsig_sizes": " ".join(f"alg{a}:{min(x for b, x in sig if b == a)}-{max(x for b, x in sig if b == a)}"
                                          for a in sorted({a for a, _ in sig}))})
pd.DataFrame(chk).to_csv(out / "capture_check.csv", index=False, lineterminator="\n")
pd.DataFrame(sizes).to_csv(out / "response_sizes.csv", index=False, lineterminator="\n")
pd.DataFrame(full).to_csv(out / "full_requests.csv", index=False, lineterminator="\n")
