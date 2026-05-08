# SPDX-License-Identifier: MIT

"""ASCII H/R/D/T/O packet codec compatible with the fixed-SF7 mesh firmware."""


class PacketDecodeError(ValueError):
    pass


class HelloPacket:
    __slots__ = ("src", "role", "sf", "neighbors")
    def __init__(self, src, role="?", sf=7, neighbors=None):
        self.src = int(src)
        self.role = str(role) if role else "?"
        self.sf = int(sf) if sf else 7
        self.neighbors = dict(neighbors) if neighbors else {}  # {nid: (rssi, snr)}


class RouteAdPacket:
    __slots__ = ("orig", "fwd", "mid", "hops")
    def __init__(self, orig, fwd, mid, hops):
        self.orig = int(orig)
        self.fwd = int(fwd)
        self.mid = int(mid) & 0xFF
        self.hops = int(hops)


class DataPacket:
    __slots__ = ("src", "dst", "next_hop", "mid", "ttl", "payload")
    def __init__(self, src, dst, next_hop, mid, ttl, payload):
        self.src = int(src)
        self.dst = int(dst)
        self.next_hop = int(next_hop)
        self.mid = int(mid) & 0xFF
        self.ttl = int(ttl)
        self.payload = str(payload)


class TopologyPacket:
    __slots__ = ("src", "seq", "neighbors")
    def __init__(self, src, seq, neighbors):
        self.src = int(src)
        self.seq = int(seq) & 0xFF
        self.neighbors = dict(neighbors)  # {node_id: (rssi, snr)} or legacy {node_id: rssi}


class OrientationPacket:
    __slots__ = ("src", "dst", "seq", "routes")
    def __init__(self, src, dst, seq, routes):
        self.src = int(src)
        self.dst = int(dst)
        self.seq = int(seq) & 0xFF
        self.routes = dict(routes)  # {dest: hops}


class PacketCodec:
    def encode_hello(self, src, role="?", sf=7, neighbors=None):
        """Encode hello, optionally appending piggyback neighbour RSSI list.
        Extended format: H:src:role:sf:nid,rssi,snr;nid,rssi,snr;...
        """
        base = "H:{0}:{1}:{2}".format(int(src), role or "?", int(sf))
        if neighbors:
            parts = []
            for nid, val in sorted(neighbors.items()):
                if isinstance(val, tuple):
                    r, s = val
                else:
                    r, s = int(val), 0.0
                parts.append("{0},{1},{2:.0f}".format(int(nid), int(r), s))
            base += ":" + ";".join(parts)
        return base.encode("utf-8")

    def encode_route_ad(self, orig, fwd, mid, hops):
        return "R:{0}:{1}:{2}:{3}".format(
            int(orig), int(fwd), int(mid) & 0xFF, int(hops)
        ).encode("utf-8")

    def encode_data(self, src, dst, next_hop, mid, ttl, payload):
        return "D:{0}:{1}:{2}:{3}:{4}:{5}".format(
            int(src),
            int(dst),
            int(next_hop),
            int(mid) & 0xFF,
            int(ttl),
            str(payload),
        ).encode("utf-8")

    def encode_topology(self, src, seq, neighbors):
        """Returns a string payload for use inside a D packet.
        Format: T:<src>:<seq>:<nid1>,<rssi1>,<snr1>;<nid2>,<rssi2>,<snr2>;...
        """
        header = "T:{0}:{1}".format(int(src), int(seq) & 0xFF)
        parts = []
        for n, val in sorted(neighbors.items()):
            if isinstance(val, tuple):
                rssi, snr = val
            else:
                rssi, snr = val, 0.0
            parts.append("{0},{1},{2:.1f}".format(int(n), int(rssi), float(snr)))
        return header + ":" + ";".join(parts) if parts else header + ":*"

    def encode_orientation(self, src, dst, seq, routes):
        """Returns a string payload for use inside a D packet.
        Format: O:<src>:<dst>:<seq>:<dest1>,<hops1>;<dest2>,<hops2>;...
        """
        header = "O:{0}:{1}:{2}".format(int(src), int(dst), int(seq) & 0xFF)
        entries = ";".join("{0},{1}".format(int(d), int(h)) for d, h in sorted(routes.items()))
        return header + ":" + entries if entries else header + ":*"

    def decode(self, raw):
        if raw is None:
            return None
        if isinstance(raw, str):
            text = raw.strip()
        else:
            try:
                text = bytes(raw).decode("utf-8", "ignore").strip()
            except Exception as exc:
                raise PacketDecodeError("packet is not text") from exc
        if not text:
            return None
        if text.startswith("H:"):
            return self._decode_hello(text)
        if text.startswith("R:"):
            return self._decode_route_ad(text)
        if text.startswith("D:"):
            return self._decode_data(text)
        return None

    def _decode_hello(self, text):
        parts = text[2:].split(":")
        if len(parts) < 1:
            raise PacketDecodeError("invalid HELLO")
        role = parts[1] if len(parts) > 1 else "?"
        sf = int(parts[2]) if len(parts) > 2 else 7
        neighbors = {}
        if len(parts) > 3 and parts[3]:
            for entry in parts[3].split(";"):
                try:
                    nid, r, s = entry.split(",")
                    neighbors[int(nid)] = (int(r), float(s))
                except (ValueError, TypeError):
                    pass
        return HelloPacket(int(parts[0]), role=role, sf=sf, neighbors=neighbors)

    def _decode_route_ad(self, text):
        parts = text[2:].split(":")
        if len(parts) != 4:
            raise PacketDecodeError("invalid ROUTE_AD")
        return RouteAdPacket(int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3]))

    def _decode_data(self, text):
        parts = text[2:].split(":", 5)
        if len(parts) != 6:
            raise PacketDecodeError("invalid DATA")
        return DataPacket(
            int(parts[0]),
            int(parts[1]),
            int(parts[2]),
            int(parts[3]),
            int(parts[4]),
            parts[5],
        )

    def _decode_topology(self, payload):
        """Decode a T: payload string extracted from a D packet."""
        rest = payload[2:].split(":", 2)
        if len(rest) < 2:
            raise PacketDecodeError("bad TOPOLOGY")
        src = int(rest[0])
        seq = int(rest[1])
        neighbors = {}
        if len(rest) > 2 and rest[2] != "*":
            for item in rest[2].split(";"):
                item = item.strip()
                if not item:
                    continue
                parts = item.split(",")
                nid = int(parts[0])
                rssi = int(parts[1])
                snr = float(parts[2]) if len(parts) > 2 else 0.0
                neighbors[int(nid)] = (rssi, snr)
        return TopologyPacket(src, seq, neighbors)

    def _decode_orientation(self, payload):
        """Decode an O: payload string extracted from a D packet."""
        rest = payload[2:].split(":", 3)
        if len(rest) < 3:
            raise PacketDecodeError("bad ORIENTATION")
        src = int(rest[0])
        dst = int(rest[1])
        seq = int(rest[2])
        routes = {}
        if len(rest) > 3:
            for item in rest[3].split(";"):
                item = item.strip()
                if not item:
                    continue
                dest, hops = item.split(",")
                routes[int(dest)] = int(hops)
        return OrientationPacket(src, dst, seq, routes)
