# SPDX-License-Identifier: MIT
# mesh_core.py — single-file mesh firmware library (flat root, no subdirectories)

import hashlib
import os
import random
import time
import sys

try:
    import microcontroller          # CircuitPython only
except ImportError:
    microcontroller = None

# ═══════════════════════════════════════════════════════════════════════════════
# CONFIG (from software/config.py)
# ═══════════════════════════════════════════════════════════════════════════════

GROUP_ID   = 13
NODE_ID    = 1
BOARD_PROFILE = "esp32_sx1262"
ROLE       = "R"
ALLOW_EXTERNAL_COMMANDS = (ROLE == "C")
CONTROLLER_ID  = 2            # node ID of the controller/gateway that aggregates topology
REPORT_TOPOLOGY = True        # patched by flash tool; runtime value in _cfg['report_topo']
SF_AUTO_ENABLED = False        # FROZEN: future auto-SF code is disabled in this build
SF_SCAN_TIMEOUT_S = 8.0       # seconds to listen at each SF during boot scan
SF_SCAN_ENABLED = False        # FROZEN: no SF scan/sweep while the network is SF7-only

FREQ_BASE_MHZ   = 900.0
FREQ_STEP_MHZ   = 1.0
LORA_BW_KHZ     = 125.0
LORA_SF         = 7
LORA_CR         = 5
LORA_TX_POWER   = 22
# RF switch: True = GPIO high enables TX path, False = GPIO low enables TX path.
# Wio-SX1262 on ESP32-S3: True. If RSSI is ~-110 dBm at 10 cm, flip to False.
LORA_RF_SW_TX_HIGH = False

# ── Adaptive SF thresholds ───────────────────────────────────────────────────
# Based on Semtech SX1262 demodulation floors at 125 kHz BW + 3 dB margin.
# Escalation triggers when SNR drops near the floor; de-escalation requires
# sustained margin above the next SF's floor.
# Demod floors: SF7=-7.5  SF8=-10  SF9=-12.5  SF10=-15  SF11=-17.5  SF12=-20 dB
SF_HOLD = {7: -7.5, 8: -10.0, 9: -12.5, 10: -15.0, 11: -17.5, 12: -99.0}
# SNR must exceed these ceilings for ALL neighbors before downgrading
SF_DOWN = {8: 5.0, 9: 2.5, 10: 0.0, 11: -2.5, 12: -5.0}
# RSSI floors: if any link's RSSI drops below, upgrade SF (secondary trigger)
SF_RSSI_HOLD = {7: -115, 8: -118, 9: -121, 10: -124, 11: -127, 12: -130}
SF_DOWN_HOLD_S = 60.0
SF_UP_CONSECUTIVE = 2  # consecutive bad readings required before escalating

# ── Mutable runtime config (dict avoids `global` in methods — CircuitPython compat) ──
_cfg = {
    'report_topo':    REPORT_TOPOLOGY,
    'topo_interval':  0,        # 0 = mode-based; >0 = override seconds
    'sf_mode':        "7",     # FROZEN: SF7-only until base connectivity is solid
    'network_sf':     LORA_SF,  # current operating SF
    'sf_good_since':  None,     # downgrade hysteresis timestamp
    'sf_bad_count':   0,        # consecutive bad-SNR readings for escalation
}

TTL_DEFAULT       = 6
ROUTE_TTL         = 5
HELLO_INTERVAL_S  = 10.0
ROUTE_AD_INTERVAL_S = 30.0
EXPIRE_INTERVAL_S = 30.0
NEIGHBOR_EXPIRE_S = 120.0
ROUTE_EXPIRE_S    = 90.0
TOPOLOGY_EXPIRE_S = 90.0  # three beacons of a node in QUIET mode, which sends one every 30 s

CACHE_SIZE    = 60
UNREAD_MAX    = 8     # packets kept from the time in which the node was busy
CACHE_AGE_S   = 60.0  # A node counts its packets from a new number after a restart. Its old numbers must be forgotten.
ROUTE_STALE_S = 45.0  # a route that was not confirmed for this long gives way to any fresh one

# Nodes that send their beacons at the same moment, again and again, never hear each other.
BEACON_JITTER = 0.3   # each interval is shortened by a random part of up to this share
MODE_SPREAD_S = 3.0   # the first beacon after a change of the mode, which many nodes make at once, waits up to this long
DTN_TTL_S     = 30.0
DTN_RETRY_S   = 3.0
DTN_QUEUE_MAX = 16

ROUTE_SWITCH_MARGIN  = 0
ROUTE_RSSI_MARGIN_DB = 4
ROUTE_RSSI_PER_HOP   = 20  # dB advantage that offsets 1 additional hop in composite metric

# Routing mode: 1 = HOP_FIRST (fewer hops wins), 2 = RSSI_FIRST (best link quality wins)
# Mode 1: rssi_per_hop=200 (hop difference >> RSSI range, hops always dominate)
# Mode 2: rssi_per_hop=20 (one extra hop is worth 20 dB of signal strength)
ROUTING_MODE         = 2  # 1=HOP_FIRST, 2=RSSI_FIRST (default)
_ROUTING_RSSI_PER_HOP = {1: 200, 2: 20}  # mode 2: need 20dB/hop advantage to prefer extra hop

# ── Reliable delivery (follow-up, evaluated in simulation only) ───────────────
# Both were evaluated in simulation only, see simulation/README.md. The firmware tested on the boards is the tag `submitted`.
# LINK_MARGIN: a link close to the demodulation limit counts as several extra hops.
# HOP_CONFIRM: every hop of a unicast packet is confirmed. The sender hears the next node
# forward the packet; the last node answers with "A:<src>:<mid>", which older firmware ignores.
# Without confirmation the packet is repeated, then sent over another neighbour. A packet
# that comes back, because the next node routes over this one, also goes to another neighbour.
LINK_MARGIN        = False
WEAK_LINK_DBM      = -118    # 6 dB above the limit of SF7 at 125 kHz
WEAK_LINK_PENALTY  = 60      # the cost of three hops in routing mode 2
HOP_CONFIRM        = True    # all boards of a network need the same setting
HOP_CONFIRM_S      = 0.7     # longest wait for the confirmation of one hop
HOP_TRIES          = 3       # transmissions to the same neighbour
HOP_AVOID_S        = 30.0    # time without new packets over a neighbour that did not answer, unless it is heard again
_NOT_CONFIRMED     = ("WELCOME:", "O:", "T:", "CMD:ROUTING:")  # management packets

RELAY_JITTER_MIN_S = 0.05
RELAY_JITTER_MAX_S = 0.20
ROUTE_JITTER_MIN_S = 0.02
ROUTE_JITTER_MAX_S = 0.12

CONTROL_PREFIXES = ("CMD:", "ENDPOINT:", "SERVO:", "CAPS?", "PING",
                    "CTRL:", "ROV:", "SIM:",
                    "F", "B", "L", "R", "S", "+", "-",
                    "FORWARD", "BACKWARD", "LEFT", "RIGHT", "STOP",
                    "H:", "V:", "HEADING:", "SPEED:", "FWD:", "BACK:", "MOVE:", "REV:")

ENDPOINT_ACTUATOR        = "pwm_servo"
ENDPOINT_ENABLE_PWM_SERVO = True
ENDPOINT_SERVO_PIN       = "D7"
ENDPOINT_SERVO_MIN_ANGLE = 0
ENDPOINT_SERVO_MAX_ANGLE = 180
ENDPOINT_SERVO_MIN_US    = 500
ENDPOINT_SERVO_MAX_US    = 2500
ENDPOINT_DEBUG_TARGET_NODE = 1
ENDPOINT_DEBUG_INTERVAL_S  = 10.0

LOG_TO_FILE = False             # set True to write mesh_log.csv on CIRCUITPY
LOG_FILE_MAX_LINES = 500        # rotate when exceeded

BLE_GROUP_ID      = GROUP_ID
BLE_NAME_PREFIX   = "MESH_G"
BLE_NOTIFY_MAX_LEN = 100

# ── Adaptive check intervals ──────────────────────────────────────────────────
MODE_BOOT   = 0
MODE_ACTIVE = 1
MODE_NORMAL = 2
MODE_QUIET  = 3

MODE_INTERVALS = {
    # (hello_s, route_s, topo_max_s)
    # Hello piggyback carries neighbour RSSI — topology updates every hello.
    # T: packets are a rare fallback for cross-validation. Cooldown = 15 s min gap.
    MODE_BOOT:   (5,  5,  30),  # hello 5s carries topo; T: fallback 30s
    MODE_ACTIVE: (5,  10, 60),  # hello 5s carries topo; T: fallback 60s
    MODE_NORMAL: (10, 30, 120), # hello 10s carries topo; T: fallback 120s
    MODE_QUIET:  (30, 60, 300), # hello 30s carries topo; T: fallback 300s
}

# Route metric hysteresis per mode: tighter in ACTIVE to accept better routes fast,
# looser in QUIET to resist flapping on minor RSSI variance.
_MODE_RSSI_MARGIN = {MODE_ACTIVE: 2, MODE_NORMAL: 4, MODE_QUIET: 6}

MGMT_TX_GAP_S       = 0.75  # minimum gap between periodic H/R/T packets
ROUTE_TX_OFFSET_S   = 1.0   # stagger route ads after hello
TOPO_TX_OFFSET_S    = 2.0   # stagger topology after hello/route
TOPO_CHANGE_RSSI_DB = 8     # RSSI change that triggers an immediate topology report
TOPO_MIN_GAP_S      = 15    # minimum seconds between consecutive topology reports
BOOT_DURATION       = 30    # seconds in BOOT before transitioning to ACTIVE
# ── Protection of packets (follow-up, tested in simulation only) ──────────────
# Without a key, packets are plain text, which is the firmware tested on the boards. The key is
# one line in settings.toml on the drive of every board: MESH_KEY = "at least 16 characters"
# It is never part of this file. All nodes of a network need the same key. See docs/protocol.md.
NETWORK_KEY        = os.getenv("MESH_KEY")
KEY_MIN_LENGTH     = 16
TAG_BYTES          = 4
COUNTER_BLOCK      = 4096    # packets between two writes to the permanent memory

# Stable-period thresholds (each period = _last_mode_check interval ≈ 10s)
ACTIVE_STABLE_CHECKS  = 2   # ~20s stable in ACTIVE → NORMAL
NORMAL_STABLE_CHECKS  = 9   # ~90s stable in NORMAL → QUIET
UNSTABLE_ESCALATE     = 2   # consecutive unstable periods before forcing ACTIVE
RSSI_CHANGE_THRESH    = 6   # dB change that counts as a topology change

# Broadcast payloads that relay nodes must forward even though they start with
# a CONTROL_PREFIXES token.  Actuator commands (SERVO:, FWD:, etc.) are NOT here.
_RELAY_ALLOWED_BROADCAST = (
    "WELCOME:", "TOPO:", "MODE:", "SF:", "T:", "O:", "RERR:", "CMD:ROUTING:",
)

# ═══════════════════════════════════════════════════════════════════════════════
# PROTOCOL PACKETS (from software/protocol/packets.py)
# ═══════════════════════════════════════════════════════════════════════════════

class PacketDecodeError(ValueError):
    pass

class HelloPacket:
    __slots__ = ("src", "role", "sf", "neighbors")
    def __init__(self, src, role="?", sf=7, neighbors=None):
        self.src = int(src); self.role = str(role) if role else "?"
        self.sf = int(sf) if sf else LORA_SF
        self.neighbors = dict(neighbors) if neighbors else {}  # {nid: (rssi, snr)}

class RouteAdPacket:
    __slots__ = ("orig", "fwd", "mid", "hops")
    def __init__(self, orig, fwd, mid, hops):
        self.orig = int(orig); self.fwd = int(fwd)
        self.mid  = int(mid) & 0xFF; self.hops = int(hops)

class DataPacket:
    __slots__ = ("src", "dst", "next_hop", "mid", "ttl", "payload")
    def __init__(self, src, dst, next_hop, mid, ttl, payload):
        self.src = int(src); self.dst = int(dst)
        self.next_hop = int(next_hop); self.mid = int(mid) & 0xFF
        self.ttl = int(ttl); self.payload = str(payload)

class TopologyPacket:
    __slots__ = ("src", "seq", "neighbors", "roles")
    def __init__(self, src, seq, neighbors, roles=None):
        self.src = int(src); self.seq = int(seq) & 0xFF
        self.neighbors = dict(neighbors)  # {node_id: (rssi, snr)} or legacy {node_id: rssi}
        self.roles = dict(roles or {})    # {node_id: role}

class OrientationPacket:
    __slots__ = ("src", "dst", "seq", "routes")
    def __init__(self, src, dst, seq, routes):
        self.src = int(src); self.dst = int(dst)
        self.seq = int(seq) & 0xFF
        self.routes = dict(routes)  # {dest: hops}

class PacketCodec:
    def encode_hello(self, src, role="?", sf=7, neighbors=None):
        """Encode hello, optionally appending piggyback neighbour RSSI list.
        Extended format: H:src:role:sf:nid,rssi,snr;nid,rssi,snr;…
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
            int(orig), int(fwd), int(mid) & 0xFF, int(hops)).encode("utf-8")

    def encode_data(self, src, dst, next_hop, mid, ttl, payload):
        return "D:{0}:{1}:{2}:{3}:{4}:{5}".format(
            int(src), int(dst), int(next_hop), int(mid) & 0xFF,
            int(ttl), str(payload)).encode("utf-8")

    def encode_topology(self, src, seq, neighbors, roles=None):
        # Returns a string payload for use inside a D packet
        # Format: T:<src>:<seq>:<nid1>,<rssi1>,<snr1>[,<role1>];<nid2>,<rssi2>,<snr2>[,<role2>];...
        # Older firmware ignores the role.
        header = "T:{0}:{1}".format(int(src), int(seq) & 0xFF)
        parts = []
        for n, val in sorted(neighbors.items()):
            if isinstance(val, tuple):
                rssi, snr = val
            else:
                rssi, snr = val, 0.0
            entry = "{0},{1},{2:.1f}".format(int(n), int(rssi), float(snr))
            role = (roles or {}).get(n, "?")
            parts.append(entry if role == "?" else entry + "," + role)
        return header + ":" + ";".join(parts) if parts else header + ":*"

    def encode_orientation(self, src, dst, seq, routes):
        # Returns a string payload for use inside a D packet
        # Format: O:<src>:<dst>:<seq>:<dest1>,<hops1>;<dest2>,<hops2>;...
        header = "O:{0}:{1}:{2}".format(int(src), int(dst), int(seq) & 0xFF)
        entries = ";".join("{0},{1}".format(int(d), int(h)) for d, h in sorted(routes.items()))
        return header + ":" + entries if entries else header + ":*"

    def _decode_topology(self, payload):
        # Decode a T: payload string extracted from a D packet
        # Format: nid,rssi,snr,role  or legacy: nid,rssi,snr  or nid,rssi
        rest = payload[2:].split(":", 2)
        if len(rest) < 2: raise PacketDecodeError("bad TOPOLOGY")
        src = int(rest[0]); seq = int(rest[1])
        neighbors = {}; roles = {}
        if len(rest) > 2 and rest[2] != "*":
            for item in rest[2].split(";"):
                item = item.strip()
                if not item: continue
                parts = item.split(",")
                nid = int(parts[0])
                rssi = int(parts[1])
                snr = float(parts[2]) if len(parts) > 2 else 0.0
                neighbors[int(nid)] = (rssi, snr)
                if len(parts) > 3 and parts[3]: roles[int(nid)] = parts[3]
        return TopologyPacket(src, seq, neighbors, roles)

    def _decode_orientation(self, payload):
        # Decode an O: payload string extracted from a D packet
        rest = payload[2:].split(":", 3)
        if len(rest) < 3: raise PacketDecodeError("bad ORIENTATION")
        src = int(rest[0]); dst = int(rest[1]); seq = int(rest[2])
        routes = {}
        if len(rest) > 3:
            for item in rest[3].split(";"):
                item = item.strip()
                if not item: continue
                dest, hops = item.split(",")
                routes[int(dest)] = int(hops)
        return OrientationPacket(src, dst, seq, routes)

    def decode(self, raw):
        if raw is None: return None
        if isinstance(raw, str): text = raw.strip()
        else:
            try: text = bytes(raw).decode("utf-8", "ignore").strip()
            except Exception as e: raise PacketDecodeError("not text") from e
        if not text: return None
        if text.startswith("H:"): return self._decode_hello(text)
        if text.startswith("R:"): return self._decode_route_ad(text)
        if text.startswith("D:"): return self._decode_data(text)
        return None

    def _decode_hello(self, text):
        parts = text[2:].split(":")
        if len(parts) < 1: raise PacketDecodeError("bad HELLO")
        role = parts[1] if len(parts) > 1 else "?"
        sf = int(parts[2]) if len(parts) > 2 else LORA_SF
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
        if len(parts) != 4: raise PacketDecodeError("bad ROUTE_AD")
        return RouteAdPacket(int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3]))

    def _decode_data(self, text):
        parts = text[2:].split(":", 5)
        if len(parts) != 6: raise PacketDecodeError("bad DATA")
        return DataPacket(int(parts[0]), int(parts[1]), int(parts[2]),
                          int(parts[3]), int(parts[4]), parts[5])

# ═══════════════════════════════════════════════════════════════════════════════
# CACHE (from software/network/cache.py)
# ═══════════════════════════════════════════════════════════════════════════════

class DedupCache:
    def __init__(self, capacity=60, max_age_s=CACHE_AGE_S):
        self.capacity = int(capacity); self.max_age_s = float(max_age_s)
        self._items = []  # [(key, time)], the oldest first

    def seen(self, key):
        oldest = time.monotonic() - self.max_age_s
        while self._items and self._items[0][1] < oldest: self._items.pop(0)
        return any(item[0] == key for item in self._items)

    def mark(self, key):
        self._items.append((key, time.monotonic()))
        while len(self._items) > self.capacity: self._items.pop(0)

# ═══════════════════════════════════════════════════════════════════════════════
# NEIGHBOR TABLE (from software/network/neighbor_table.py)
# ═══════════════════════════════════════════════════════════════════════════════

class NeighborTable:
    def __init__(self, expire_s=120.0):
        self.expire_s = float(expire_s); self._items = {}

    def update(self, node_id, rssi=None, snr=None, role=None, now_s=0.0):
        node_id = int(node_id)
        prev = self._items.get(node_id, {})
        self._items[node_id] = {
            "rssi": int(rssi) if rssi is not None else prev.get("rssi", -999),
            "snr":  float(snr) if snr is not None else prev.get("snr", 0.0),
            "role": str(role) if role else prev.get("role", "?"),
            "seen": float(now_s),
        }
        return self._items[node_id]

    def get(self, node_id): return self._items.get(int(node_id))

    def has(self, node_id): return int(node_id) in self._items

    def expire(self, now_s):
        dead = []
        for nid, item in list(self._items.items()):
            if float(now_s) - item["seen"] > self.expire_s:
                dead.append(nid); del self._items[nid]
        return dead

    def items(self): return self._items.items()

    def snapshot(self):
        """Return {node_id: (rssi, snr)} for mode-transition diff and topology encoding."""
        return {nid: (item["rssi"], item["snr"]) for nid, item in self._items.items()}

    def roles(self): return {nid: item["role"] for nid, item in self._items.items()}

    def changed_since(self, prev_snapshot, rssi_thresh=6):
        """Return True if the neighbor set or RSSI values changed significantly."""
        cur = self.snapshot()
        if set(cur.keys()) != set(prev_snapshot.keys()):
            return True
        for nid in cur:
            cur_rssi = cur[nid][0] if isinstance(cur[nid], tuple) else cur[nid]
            prev_val = prev_snapshot.get(nid, -999)
            prev_rssi = prev_val[0] if isinstance(prev_val, tuple) else prev_val
            if abs(cur_rssi - prev_rssi) > int(rssi_thresh):
                return True
        return False

# ═══════════════════════════════════════════════════════════════════════════════
# ROUTE TABLE (from software/network/route_table.py)
# ═══════════════════════════════════════════════════════════════════════════════

class RouteTable:
    def __init__(self, expire_s=90.0, rssi_margin_db=4, rssi_per_hop=ROUTE_RSSI_PER_HOP):
        self.expire_s = float(expire_s)
        self.rssi_margin_db = int(rssi_margin_db)
        self.rssi_per_hop = int(rssi_per_hop)
        self._items = {}

    def update(self, dest, next_hop, advertised_hops, link_rssi=None, now_s=0.0):
        dest = int(dest); next_hop = int(next_hop)
        total_hops = int(advertised_hops) + 1
        rssi = int(link_rssi) if link_rssi is not None else -999
        cur = self._items.get(dest)
        improved = False
        if cur is None or float(now_s) - cur["seen"] > ROUTE_STALE_S:
            improved = True
        else:
            new_score = _route_score(total_hops, rssi, self.rssi_per_hop)
            cur_score = _route_score(cur["hops"], cur["link_rssi"], self.rssi_per_hop)
            if new_score + self.rssi_margin_db < cur_score:
                improved = True
        if improved:
            self._items[dest] = {"next_hop": next_hop, "hops": total_hops,
                                 "link_rssi": rssi, "seen": float(now_s)}
            return True
        if cur is not None and cur["next_hop"] == next_hop:
            cur["seen"] = float(now_s); cur["link_rssi"] = rssi
        return False

    def next_hop(self, dest):
        r = self._items.get(int(dest)); return r["next_hop"] if r else None

    def get(self, dest): return self._items.get(int(dest))

    def expire(self, now_s, dead_neighbors=None):
        dead_neighbors = set(dead_neighbors or [])
        dead = []
        for d, r in list(self._items.items()):
            if float(now_s) - r["seen"] > self.expire_s or r["next_hop"] in dead_neighbors:
                dead.append(d); del self._items[d]
        return dead

    def items(self): return self._items.items()

# ═══════════════════════════════════════════════════════════════════════════════
# DTN QUEUE (from software/network/dtn_queue.py)
# ═══════════════════════════════════════════════════════════════════════════════

class DtnQueue:
    def __init__(self, max_items=16, ttl_s=30.0, retry_s=3.0):
        self.max_items = int(max_items); self.ttl_s = float(ttl_s)
        self.retry_s = float(retry_s); self._items = []

    def enqueue(self, packet, now_s):
        if getattr(packet, "ttl", 0) <= 0: return False
        key = (packet.src, packet.mid)
        for item in self._items:
            if item["key"] == key: return False
        while len(self._items) >= self.max_items: self._items.pop(0)
        self._items.append({"key": key, "packet": packet,
                            "born": float(now_s),
                            "next_try": float(now_s) + self.retry_s})
        return True

    def wake(self, dst, now_s):
        for item in self._items:
            if item["packet"].dst == int(dst): item["next_try"] = float(now_s)

    def pop_ready(self, route_table, now_s):
        ready = []; keep = []
        for item in self._items:
            p = item["packet"]
            if float(now_s) - item["born"] > self.ttl_s: continue
            if float(now_s) < item["next_try"]: keep.append(item); continue
            nh = route_table.next_hop(p.dst)
            if nh is None: item["next_try"] = float(now_s) + self.retry_s; keep.append(item); continue
            p.next_hop = nh; ready.append(p)
        self._items = keep
        return ready

    def __len__(self): return len(self._items)

# ═══════════════════════════════════════════════════════════════════════════════
# PROTECTION OF PACKETS
# ═══════════════════════════════════════════════════════════════════════════════

class PacketCounter:
    """Numbers that never repeat, also not after a restart.

    The permanent memory holds the first number that was not reserved yet. A restart continues
    there, so a write is needed only once for each block of numbers.
    """
    MARK = b"MC1"

    def __init__(self, memory=None):
        self.memory = memory
        self.next = self.reserved = 0
        if memory is not None and bytes(memory[0:3]) == self.MARK:
            self.next = self.reserved = int.from_bytes(bytes(memory[3:7]), "big")

    def take(self):
        if self.next >= self.reserved:
            self.reserved = self.next + COUNTER_BLOCK
            if self.memory is not None:
                self.memory[0:7] = self.MARK + self.reserved.to_bytes(4, "big")
        self.next += 1
        return self.next


class PacketGuard:
    """Appends sender, counter and tag to a packet, and checks them on arrival.

    The tag is the start of HMAC-SHA256 over the packet, the sender and the counter. The sender
    is the node that transmits, which for a forwarded packet is not its origin.
    """
    TRAILER = 1 + 4 + TAG_BYTES

    def __init__(self, key, node_id, memory=None):
        key = key.encode("utf-8") if isinstance(key, str) else bytes(key)
        if len(key) < KEY_MIN_LENGTH:
            raise ValueError("MESH_KEY needs at least {0} characters".format(KEY_MIN_LENGTH))
        if len(key) > 64: key = self._sha256(key)
        key = key + bytes(64 - len(key))
        self._inner = bytes(b ^ 0x36 for b in key)
        self._outer = bytes(b ^ 0x5C for b in key)
        self.node_id = int(node_id)
        self.counter = PacketCounter(memory)
        self.newest = {}            # {sender: highest counter that was accepted}

    @staticmethod
    def _sha256(data): return hashlib.new("sha256", data).digest()

    def _tag(self, data):
        return self._sha256(self._outer + self._sha256(self._inner + data))[:TAG_BYTES]

    def seal(self, packet):
        data = bytes(packet) + bytes([self.node_id]) + self.counter.take().to_bytes(4, "big")
        return data + self._tag(data)

    def open(self, data):
        """The packet without its trailer, or None if it is forged, changed or repeated."""
        data = bytes(data)
        if len(data) <= self.TRAILER: return None
        signed, tag = data[:-TAG_BYTES], data[-TAG_BYTES:]
        difference = 0
        for a, b in zip(self._tag(signed), tag): difference |= a ^ b
        if difference: return None
        sender, counter = signed[-5], int.from_bytes(signed[-4:], "big")
        if sender == self.node_id or counter <= self.newest.get(sender, 0): return None
        self.newest[sender] = counter
        return signed[:-5]


# ═══════════════════════════════════════════════════════════════════════════════
# RADIO ADAPTER (from software/network/radio_adapter.py)
# ═══════════════════════════════════════════════════════════════════════════════

class RadioAdapter:
    def __init__(self, hardware):
        self.hardware = hardware
        self.guard = None           # set by the mesh if the network has a key
        self._unread = []           # [(packet, rssi, snr)], received while the node was busy
        self._signal = (-999, 0.0)  # rssi and snr of the packet that is processed

    def _keep_unread(self, radio):
        """The chip forgets a received packet as soon as it sends or checks the channel."""
        try:
            result = radio.recv_poll() if hasattr(radio, "recv_poll") else None
            if result and result[0] and len(self._unread) < UNREAD_MAX:
                self._unread.append((result[0], radio.getRSSI(), radio.getSNR()))
        except Exception as e:
            print("radio rx err: {0}".format(e))

    def send(self, packet_bytes, use_lbt=False):
        radio = self.hardware.lora
        if radio is None: return False
        self._keep_unread(radio)
        if self.guard is not None: packet_bytes = self.guard.seal(packet_bytes)
        try:
            if use_lbt and hasattr(radio, "send_lbt"):
                ok = radio.send_lbt(packet_bytes, max_tries=3, base_backoff_ms=20)
            else:
                radio.send(packet_bytes); ok = True
            if hasattr(radio, "recv_start"): radio.recv_start()
            return bool(ok)
        except Exception as e:
            print("radio tx err: {0}".format(e))
            time.sleep(0.01)  # let driver recovery settle
            try:
                if hasattr(radio, "recv_start"): radio.recv_start()
            except Exception: pass
            return False

    def start_rx(self):
        radio = self.hardware.lora
        if radio is not None and hasattr(radio, "recv_start"):
            try: radio.recv_start()
            except Exception: pass

    def set_sf(self, sf):
        radio = self.hardware.lora
        if radio is not None and hasattr(radio, "set_sf"):
            radio.set_sf(int(sf))

    def cad(self, timeout_ms=250):
        """Hardware Channel Activity Detection. Returns True if LoRa preamble detected."""
        radio = self.hardware.lora
        if radio is not None and hasattr(radio, "cad"):
            try: return bool(radio.cad(timeout_ms=timeout_ms))
            except Exception: pass
        return False

    def poll(self, timeout_ms=300):
        radio = self.hardware.lora
        if radio is None: return None
        try:
            if self._unread:
                raw, *self._signal = self._unread.pop(0)
            else:
                if hasattr(radio, "recv_poll"):
                    result = radio.recv_poll()
                    if result is None: return None
                else:
                    result = radio.recv(timeout_en=True, timeout_ms=int(timeout_ms))
                raw = result[0] if result and isinstance(result, tuple) else None
                if raw: self._signal = (radio.getRSSI(), radio.getSNR())
                if hasattr(radio, "recv_start"): radio.recv_start()
                if not raw: return None
            if self.guard is None: return raw
            packet = self.guard.open(raw)
            if packet is None: print("packet rejected")
            return packet
        except Exception as e:
            print("radio rx err: {0}".format(e))
            try:
                if hasattr(radio, "recv_start"): radio.recv_start()
            except Exception: pass
            return None

    def rssi(self): return self._signal[0]

    def snr(self): return self._signal[1]

# ═══════════════════════════════════════════════════════════════════════════════
# MESH NETWORK (from software/network/mesh.py)
# ═══════════════════════════════════════════════════════════════════════════════

class MeshNetwork:
    def __init__(self, node_id, radio, endpoint=None, event_sink=None, role='relay'):
        self.node_id = int(node_id); self.radio = radio
        if NETWORK_KEY:
            memory = microcontroller.nvm if microcontroller is not None else None
            radio.guard = PacketGuard(NETWORK_KEY, self.node_id, memory)
        self.endpoint = endpoint; self.event_sink = event_sink
        self.role = role
        self.codec = PacketCodec()
        self.neighbors = NeighborTable(expire_s=NEIGHBOR_EXPIRE_S)
        self._routing_mode = int(ROUTING_MODE)
        self.routes = RouteTable(expire_s=ROUTE_EXPIRE_S,
                                 rssi_margin_db=ROUTE_RSSI_MARGIN_DB,
                                 rssi_per_hop=_ROUTING_RSSI_PER_HOP.get(self._routing_mode, ROUTE_RSSI_PER_HOP))
        self.dtn = DtnQueue(max_items=DTN_QUEUE_MAX, ttl_s=DTN_TTL_S, retry_s=DTN_RETRY_S)
        self.data_cache  = DedupCache(CACHE_SIZE)
        self.route_cache = DedupCache(CACHE_SIZE)
        self.topo_tracker = TopologyTracker(cache_size=CACHE_SIZE, expire_s=TOPOLOGY_EXPIRE_S)
        # Others may still remember the numbers from before a restart.
        self.msg_id = random.randint(0, 255); self.route_mid = random.randint(0, 255)
        now = time.monotonic()
        h, r, _t = MODE_INTERVALS[MODE_BOOT]
        self._last_hello  = now - h
        self._last_route  = now - r + ROUTE_TX_OFFSET_S
        self._last_expire = now
        self._last_mgmt_tx = now - MGMT_TX_GAP_S
        self._topo_due = None           # a report was asked for, at this time
        self._last_topo_snapshot = {}   # for event-driven topology: skip if unchanged
        self._last_topo_sent = now - TOPO_MIN_GAP_S        # timestamp of last topology TX (for max-interval fallback)
        # Adaptive mode state
        self._mode = MODE_BOOT
        self._boot_start = now
        self._stable_periods = 0
        self._unstable_periods = 0
        self._neighbor_snapshot = {}
        self._last_mode_check = now
        self._topo_seq = 0
        self._orient_seq = 0
        self._current_sf = LORA_SF
        self._last_neighbor_seen = now  # for isolation detection
        self._reconnect_scan_at = 0     # next scheduled re-scan (0 = none)
        self._unconfirmed = {}          # {(src, mid): [packet, tries, due]}
        self._avoid = {}                # {neighbour that did not answer: until}
        self._tried = {}                # {(src, mid): [ttl sent, neighbours used]}

    def notify(self, msg):
        if self.event_sink is not None: self.event_sink.notify(msg)

    # ── SF scanning (boot discovery) ─────────────────────────────────────────

    def scan_for_network(self):
        """CAD-based fast SF scan. Returns True if existing network found."""
        if not SF_AUTO_ENABLED or _cfg['sf_mode'] != "auto":
            self.radio.set_sf(LORA_SF)
            self._current_sf = LORA_SF
            _cfg['network_sf'] = LORA_SF
            print("SCAN: SF7-only mode, skipping SF sweep")
            return False

        if not SF_SCAN_ENABLED:
            print("SCAN: disabled, staying at SF{0}".format(LORA_SF))
            return False

        # Reconnect fast path: try last-known SF first
        if self._current_sf != LORA_SF:
            print("SCAN: trying last SF{0}...".format(self._current_sf))
            self.radio.set_sf(self._current_sf)
            if self._cad_and_listen(self._current_sf):
                return True

        # CAD sweep SF7→SF12 (<100ms total)
        candidates = []
        print("SCAN: CAD sweep SF7→12...")
        for sf in range(7, 13):
            self.radio.set_sf(sf)
            self._current_sf = sf
            if self.radio.cad(timeout_ms=100):
                candidates.append(sf)
        print("SCAN: CAD hits at {0}".format(candidates))

        if not candidates:
            self.radio.set_sf(LORA_SF)
            self._current_sf = LORA_SF
            print("SCAN: no activity, starting at SF{0}".format(LORA_SF))
            return False

        # Listen on candidate SFs
        for sf in candidates:
            self.radio.set_sf(sf)
            self._current_sf = sf
            print("SCAN: listening SF{0}...".format(sf))
            if self._listen_for_hello(sf):
                return True

        self.radio.set_sf(LORA_SF)
        self._current_sf = LORA_SF
        print("SCAN: no HELLO heard, starting at SF{0}".format(LORA_SF))
        return False

    def _cad_and_listen(self, sf, listen_s=None):
        if listen_s is None: listen_s = SF_SCAN_TIMEOUT_S
        if not self.radio.cad(timeout_ms=100):
            return False
        return self._listen_for_hello(sf, listen_s)

    def _listen_for_hello(self, sf, listen_s=None):
        if listen_s is None: listen_s = SF_SCAN_TIMEOUT_S
        deadline = time.monotonic() + listen_s
        while time.monotonic() < deadline:
            raw = self.radio.poll(timeout_ms=200)
            if raw is None: continue
            try:
                pkt = self.codec.decode(raw)
                if isinstance(pkt, HelloPacket) and pkt.src != self.node_id:
                    net_sf = getattr(pkt, 'sf', 7)
                    if SF_AUTO_ENABLED and _cfg['sf_mode'] == "auto" and net_sf != sf:
                        self.radio.set_sf(net_sf)
                        self._current_sf = net_sf
                    print("SCAN: found N{0} SF{1}".format(pkt.src, net_sf))
                    return True
            except Exception: pass
        return False

    def _reconnect_scan(self):
        """Re-run CAD sweep to find the network after prolonged isolation.
        Called periodically when no neighbors are visible.
        In locked mode, only checks the locked SF (fast). In auto mode, sweeps all SFs.
        """
        if not SF_AUTO_ENABLED or _cfg['sf_mode'] != "auto":
            self.radio.set_sf(LORA_SF)
            self._current_sf = LORA_SF
            _cfg['network_sf'] = LORA_SF
            print("RECONNECT: SF7-only mode, no SF scan")
            return False

        print("RECONNECT: isolated, re-scanning SF7→12...")
        # CAD sweep
        candidates = []
        for sf in range(7, 13):
            self.radio.set_sf(sf)
            if self.radio.cad(timeout_ms=100):
                candidates.append(sf)
        print("RECONNECT: CAD hits at {0}".format(candidates))

        if not candidates:
            self.radio.set_sf(self._current_sf)
            return False

        # Listen on candidate SFs
        for sf in candidates:
            self.radio.set_sf(sf)
            if self._listen_for_hello(sf, SF_SCAN_TIMEOUT_S):
                return True

        # Nothing found — stay at current SF and keep trying
        self.radio.set_sf(self._current_sf)
        print("RECONNECT: no network found, staying SF{0}".format(self._current_sf))
        return False

    # ── transmit ────────────────────────────────────────────────────────────

    def _send_beacon(self, packet):
        """Listen first, so that the beacon does not cover another packet. The check can report a busy channel
        by mistake, and a node without beacons is lost for the others, so in the end it is sent anyway."""
        return self.radio.send(packet, use_lbt=True) or self.radio.send(packet)

    def send_hello(self, role=None):
        r = role or "?"
        sf = getattr(self, '_current_sf', LORA_SF)
        # Piggyback neighbour RSSI list so every hello carries a mini topology report.
        nb = {nid: val for nid, val in self.neighbors.snapshot().items()
              if (val[0] if isinstance(val, tuple) else val) > -999}
        ok = self._send_beacon(self.codec.encode_hello(self.node_id, r, sf, neighbors=nb))
        if ok:
            log_event("TX_H", "N{0}|{1}|SF{2}".format(self.node_id, r, sf))
        else:
            log_event("TX_FAIL", "H N{0}|{1}|SF{2}".format(self.node_id, r, sf))
        return ok

    def send_route_ad(self):
        self.route_mid = (self.route_mid + 1) & 0xFF
        ok = self._send_beacon(self.codec.encode_route_ad(
            self.node_id, self.node_id, self.route_mid, 0))
        if ok:
            print("TX R mid={0}".format(self.route_mid))
        else:
            print("TX_FAIL R mid={0}".format(self.route_mid))
        return ok

    def _next_hop_for(self, dst, tried=()):
        nh = self._best_next_hop(dst, set(self._avoid) | set(tried))
        # A neighbour that did not answer lately is better than none.
        if nh is None and self._avoid: nh = self._best_next_hop(dst, set(tried))
        return nh

    def _best_next_hop(self, dst, avoid):
        dst = int(dst)
        nh = self.routes.next_hop(dst)
        if nh is not None and nh not in avoid:
            return nh
        if LINK_MARGIN:
            # Prefer a path of strong links, known from the topology reports.
            strong = [n for n, (rssi, _s) in self.neighbors.snapshot().items()
                      if rssi >= WEAK_LINK_DBM]
            nh = self.topo_tracker.next_hop(self.node_id, dst, strong, avoid, WEAK_LINK_DBM)
            if nh is not None and self.neighbors.has(nh):
                return nh
        if self.neighbors.has(dst) and dst not in avoid:
            nb = self.neighbors.get(dst)
            direct_rssi = nb["rssi"] if nb else -999
            # Weak direct link (< -80 dBm): try topology tracker for a better relay path.
            if direct_rssi < -80:
                nh = self.topo_tracker.next_hop(self.node_id, dst,
                                                self.neighbors.snapshot().keys(), avoid)
                if nh is not None and nh != dst and self.neighbors.has(nh):
                    print("TOPO_ROUTE dst=N{0} via=N{1} (weak direct rssi={2})".format(
                        dst, nh, direct_rssi))
                    return nh
            return dst
        nh = self.topo_tracker.next_hop(self.node_id, dst, self.neighbors.snapshot().keys(),
                                        avoid)
        if nh is not None:
            if not self.neighbors.has(nh) and self.routes.next_hop(nh) is None:
                print("TOPO_ROUTE stale nh=N{0} not reachable, discarding".format(nh))
                return None
            print("TOPO_ROUTE dst=N{0} via=N{1}".format(dst, nh))
        return nh

    def send_data(self, dst, payload, allow_dtn=True, use_lbt=True):
        self.msg_id = (self.msg_id + 1) & 0xFF
        self.data_cache.mark(_packet_key(self.node_id, self.msg_id, payload))
        next_hop = 0 if int(dst) == 0 else self._next_hop_for(dst)
        pkt = DataPacket(self.node_id, int(dst), next_hop or 0,
                         self.msg_id, TTL_DEFAULT, payload)
        if int(dst) != 0 and next_hop is None:
            if allow_dtn and not _is_control_payload(payload):
                self.dtn.enqueue(pkt, time.monotonic())
                self.notify("MESH_ERR:NO_ROUTE:{0}".format(dst))
                print("DTN queue dst=N{0} mid={1}".format(dst, self.msg_id))
            else:
                self.notify("MESH_ERR:NO_ROUTE:{0}".format(dst))
            return False
        ok = self.radio.send(
            self.codec.encode_data(pkt.src, pkt.dst, pkt.next_hop,
                                   pkt.mid, pkt.ttl, pkt.payload),
            use_lbt=use_lbt)
        self._await_confirmation(pkt)
        if ok:
            self.notify("MESH_TX:{0}|{1}|{2}|{3}|{4}|{5}".format(
                pkt.src, pkt.dst, pkt.next_hop, pkt.mid, pkt.ttl, pkt.payload))
            if pkt.next_hop and pkt.next_hop != pkt.dst:
                hop = "→N{0}→".format(pkt.next_hop)
            else:
                hop = "→"
            log_event("TX_D", "N{0}{1}N{2} mid={3} '{4}'".format(
                pkt.src, hop, pkt.dst, pkt.mid, pkt.payload))
        return ok

    # ── confirmation of each hop ────────────────────────────────────────────

    def _await_confirmation(self, pkt):
        """Remember a unicast packet until the next node has confirmed it."""
        if not HOP_CONFIRM or pkt.next_hop == 0 or pkt.payload.startswith(_NOT_CONFIRMED): return
        key = (pkt.src, pkt.mid)
        for store in (self._unconfirmed, self._tried):
            if key not in store and len(store) >= DTN_QUEUE_MAX: del store[next(iter(store))]
        self._unconfirmed[key] = [pkt, 1, time.monotonic() + HOP_CONFIRM_S]
        used = self._tried.pop(key, [0, []])[1]
        self._tried[key] = [pkt.ttl, used + [pkt.next_hop]]

    def _confirm(self, pkt):
        self.radio.send("A:{0}:{1}".format(pkt.src, pkt.mid).encode("utf-8"))

    def _send_over_another(self, pkt, ttl):
        """Send a packet over a neighbour that has not been used for it. False if none is left."""
        other = self._next_hop_for(pkt.dst, self._tried[(pkt.src, pkt.mid)][1])
        print("OTHER_HOP dst=N{0} mid={1} via N{2}".format(pkt.dst, pkt.mid, other))
        if other is None or ttl < 1: return False
        pkt = DataPacket(pkt.src, pkt.dst, other, pkt.mid, ttl, pkt.payload)
        self.radio.send(self.codec.encode_data(
            pkt.src, pkt.dst, pkt.next_hop, pkt.mid, pkt.ttl, pkt.payload), use_lbt=True)
        self._await_confirmation(pkt)
        return True

    def _repeat_unconfirmed(self, now):
        for nh in [n for n, until in self._avoid.items() if now >= until]:
            del self._avoid[nh]
        for key, (pkt, tries, due) in list(self._unconfirmed.items()):
            if now < due: continue
            if tries < HOP_TRIES:
                self.radio.send(self.codec.encode_data(
                    pkt.src, pkt.dst, pkt.next_hop, pkt.mid, pkt.ttl, pkt.payload), use_lbt=True)
                self._unconfirmed[key] = [pkt, tries + 1, time.monotonic() + HOP_CONFIRM_S
                                          + random.uniform(0.0, 0.2)]
                continue
            # The neighbour does not answer: forget its routes for a while.
            print("NO_CONFIRM N{0}".format(pkt.next_hop))
            del self._unconfirmed[key]
            self._avoid[pkt.next_hop] = now + HOP_AVOID_S
            self.routes.expire(now, dead_neighbors=[pkt.next_hop])
            self._send_over_another(pkt, pkt.ttl)

    def _check_confirmation(self, pkt):
        """Handle a data packet that was sent by this node before. True if it is finished."""
        key = (pkt.src, pkt.mid)
        tried = self._tried.get(key)
        if tried is None or pkt.ttl >= tried[0]: return False
        self._unconfirmed.pop(key, None)  # the next node forwards it
        if pkt.next_hop != self.node_id or pkt.dst == self.node_id: return False
        self._confirm(pkt)
        self._send_over_another(pkt, pkt.ttl - 1)
        return True

    # ── topology / orientation ──────────────────────────────────────────────

    def send_topology_report(self):
        """Broadcast T payload so all nodes (including controller) see the topology."""
        if not _cfg['report_topo']: return False
        self._topo_seq = (self._topo_seq + 1) & 0xFF
        # Only include directly-heard neighbors (real RSSI from radio, not -999 placeholders)
        neighbors = {nid: val for nid, val in self.neighbors.snapshot().items()
                     if (val[0] if isinstance(val, tuple) else val) > -999}
        payload = self.codec.encode_topology(self.node_id, self._topo_seq, neighbors,
                                             self.neighbors.roles())
        # Topology is already staggered by the scheduler. Do not run it through
        # CAD/LBT because false busy readings can suppress every report silently.
        ok = self.send_data(0, payload, allow_dtn=False, use_lbt=False)
        if ok:
            print("TX T seq={0} nbrs={1}".format(self._topo_seq, len(neighbors)))
        else:
            print("TX_FAIL T seq={0} nbrs={1}".format(self._topo_seq, len(neighbors)))
        return ok

    def send_orientation(self, dst):
        """Send O payload to a newly discovered node with our route table."""
        self._orient_seq = (self._orient_seq + 1) & 0xFF
        routes = {}
        for dest, rt in self.routes.items():
            # Send advertised_hops (total - 1) so receiver's update() adds 1 and gets correct total.
            routes[dest] = max(0, rt["hops"] - 1)
        # Direct neighbors: 0 advertised hops → receiver installs total=1.
        for nid in self.neighbors.snapshot():
            if nid not in routes: routes[nid] = 0
        payload = self.codec.encode_orientation(self.node_id, int(dst),
                                                 self._orient_seq, routes)
        self.send_data(int(dst), payload, allow_dtn=False)

    # ── adaptive mode ───────────────────────────────────────────────────────

    def _mode_name(self):
        return ["BOOT","ACTIVE","NORMAL","QUIET"][self._mode]

    def _set_mode(self, mode):
        if mode == self._mode: return
        old = self._mode_name()
        self._mode = mode
        self._stable_periods = 0
        # _unstable_periods intentionally NOT reset — persists through elevations
        # so that two consecutive instability checks still escalate to ACTIVE.
        h, r, _t = MODE_INTERVALS[mode]
        now = time.monotonic() + random.uniform(0.0, MODE_SPREAD_S)
        self._last_hello = now - h
        self._last_route = now - r + ROUTE_TX_OFFSET_S
        self.routes.rssi_margin_db = _MODE_RSSI_MARGIN.get(mode, ROUTE_RSSI_MARGIN_DB)
        log_event("MODE", "{0}→{1}".format(old, self._mode_name()))
        self.notify("MESH_MODE:{0}".format(mode))

    def set_mode(self, name):
        """A mode chosen by the user, for this node."""
        modes = {"QUIET": MODE_QUIET, "NORMAL": MODE_NORMAL, "ACTIVE": MODE_ACTIVE}
        if name in modes: self._set_mode(modes[name])
        else: print("MODE: bad value ({0})".format(name))

    def set_topology_reports(self, cmd):
        if cmd == "ON":
            _cfg['report_topo'] = True; print("TOPO: reporting ON")
        elif cmd == "OFF":
            _cfg['report_topo'] = False; print("TOPO: reporting OFF")
        elif cmd.startswith("INTERVAL:"):
            try:
                _cfg['topo_interval'] = int(cmd[9:])
                print("TOPO: interval={0}s".format(_cfg['topo_interval']))
            except ValueError:
                print("TOPO: bad interval")

    def _schedule_topology_report(self, now=None, delay_s=None):
        """Ask for a report soon, but not within TOPO_MIN_GAP_S after the last one."""
        if now is None: now = time.monotonic()
        if delay_s is None:
            delay_s = TOPO_TX_OFFSET_S + random.uniform(0.0, 0.75)
        due = max(float(now) + float(delay_s), self._last_topo_sent + TOPO_MIN_GAP_S)
        if self._topo_due is None or due < self._topo_due: self._topo_due = due

    def set_routing_mode(self, mode):
        """Switch routing metric. 1=HOP_FIRST, 2=RSSI_FIRST. Takes effect immediately."""
        mode = int(mode)
        if mode not in _ROUTING_RSSI_PER_HOP:
            print("ROUTING: unknown mode {0}".format(mode))
            return
        self._routing_mode = mode
        self.routes.rssi_per_hop = _ROUTING_RSSI_PER_HOP[mode]
        label = "HOP_FIRST" if mode == 1 else "RSSI_FIRST"
        print("ROUTING: mode={0} ({1}) rssi_per_hop={2}".format(mode, label, self.routes.rssi_per_hop))
        self.notify("MESH_ROUTING_MODE:{0}".format(mode))

    def set_sf(self, sf_or_auto):
        """Public: apply SF change locally, then broadcast to network.
        FROZEN: only SF7 is accepted while base connectivity is being validated.
        """
        print("SF: frozen at SF7 — ignoring {0}".format(sf_or_auto))

    def _apply_sf_change(self, force=False, broadcast=False):
        """Switch radio to current network_sf and announce the change."""
        new_sf = _cfg['network_sf']
        if new_sf == self._current_sf: return
        # Cooldown: no SF change within 30s of the last one (skipped for explicit commands)
        last = getattr(self, '_last_sf_change', 0)
        if not force and time.monotonic() - last < 30.0:
            return
        self._last_sf_change = time.monotonic()
        old_sf = self._current_sf
        self.radio.set_sf(new_sf)
        self._current_sf = new_sf
        log_event("SF_CHG", "{0}→{1}".format(old_sf, new_sf))
        self.notify("MESH_SF:{0}".format(new_sf))
        # Broadcast so other nodes follow immediately — avoids SF desync
        if broadcast:
            self.send_data(0, "SF:{0}".format(new_sf), allow_dtn=False)
            print("TX SF broadcast →SF{0}".format(new_sf))

    def _check_mode_transition(self, now):
        if self._mode == MODE_BOOT:
            if now - self._boot_start >= BOOT_DURATION:
                self._set_mode(MODE_ACTIVE)
            return

        # Isolated — stay in ACTIVE for fast reconnection.
        isolation_s = 30.0 if _cfg['sf_mode'] != "auto" else NEIGHBOR_EXPIRE_S
        if now - self._last_neighbor_seen > isolation_s:
            if self._mode != MODE_ACTIVE:
                self._unstable_periods = 0
                self._set_mode(MODE_ACTIVE)
            return

        cur = self.neighbors.snapshot()
        changed = self.neighbors.changed_since(self._neighbor_snapshot, RSSI_CHANGE_THRESH)
        self._neighbor_snapshot = cur

        if changed:
            self._stable_periods = 0
            self._unstable_periods += 1
            if self._unstable_periods >= UNSTABLE_ESCALATE:
                # Persistent instability — jump straight to ACTIVE.
                self._unstable_periods = 0
                self._set_mode(MODE_ACTIVE)
            elif self._mode > MODE_ACTIVE:
                # First sign of instability — elevate one level toward ACTIVE.
                self._set_mode(self._mode - 1)
        else:
            self._unstable_periods = 0
            self._stable_periods += 1

        # Downgrade when stable long enough.
        if self._mode == MODE_ACTIVE and self._stable_periods >= ACTIVE_STABLE_CHECKS:
            self._set_mode(MODE_NORMAL)
        elif self._mode == MODE_NORMAL and self._stable_periods >= NORMAL_STABLE_CHECKS:
            self._set_mode(MODE_QUIET)

    # ── periodic tick ───────────────────────────────────────────────────────

    def tick(self):
        now = time.monotonic()
        h_int, r_int, t_int = MODE_INTERVALS[self._mode]
        topo_int = _cfg['topo_interval'] if _cfg['topo_interval'] > 0 else t_int

        # Mode transition check — only once per check interval (10s), not every tick
        if now - self._last_mode_check >= 10.0:
            self._last_mode_check = now
            self._check_mode_transition(now)

        # SF re-scan is disabled while the network is frozen to SF7.
        # Keep the auto-SF code path behind sf_mode == "auto" for future work.
        if SF_AUTO_ENABLED and _cfg['sf_mode'] == "auto":
            if (now - self._last_neighbor_seen > NEIGHBOR_EXPIRE_S
                    and now >= self._reconnect_scan_at):
                self._reconnect_scan()
                self._reconnect_scan_at = now + 60.0

        if now - self._last_mgmt_tx >= MGMT_TX_GAP_S:
            # Topology is event-driven: send on neighbour change, or max interval fallback.
            # This eliminates redundant T: packets that carry the same RSSI/SNR every cycle.
            topo_changed = self.neighbors.changed_since(self._last_topo_snapshot, TOPO_CHANGE_RSSI_DB)
            topo_overdue = (now - self._last_topo_sent) >= topo_int
            topo_cooldown_ok = (now - self._last_topo_sent) >= TOPO_MIN_GAP_S
            topo_asked = self._topo_due is not None and now >= self._topo_due
            if topo_asked or (topo_changed and topo_overdue and topo_cooldown_ok):
                self._last_mgmt_tx = now
                self._topo_due = None
                if self.send_topology_report():
                    self._last_topo_snapshot = self.neighbors.snapshot()
                    self._last_topo_sent = now
            elif now - self._last_hello >= h_int:
                self._last_hello = now - h_int * random.uniform(0.0, BEACON_JITTER)
                self._last_mgmt_tx = now
                self.send_hello(role=self.role)
            elif now - self._last_route >= r_int:
                self._last_route = now - r_int * random.uniform(0.0, BEACON_JITTER)
                self._last_mgmt_tx = now
                self.send_route_ad()
            elif topo_overdue and topo_cooldown_ok:
                # Max interval fallback — send even if unchanged, then reset timer
                self._last_mgmt_tx = now
                if self.send_topology_report():
                    self._last_topo_snapshot = self.neighbors.snapshot()
                    self._last_topo_sent = now
        if self._unconfirmed or self._avoid:
            self._repeat_unconfirmed(now)
        # Adaptive SF — periodic downgrade check
        if SF_AUTO_ENABLED and _cfg['sf_mode'] == "auto" and sf_check_down(self.neighbors._items, now):
            self._apply_sf_change(broadcast=True)
        if now - self._last_expire >= EXPIRE_INTERVAL_S:
            self._last_expire = now
            dead_nb = self.neighbors.expire(now)
            dead_rt = self.routes.expire(now, dead_neighbors=dead_nb)
            dead_topo = self.topo_tracker.expire(now)
            if dead_nb: print("expired nb: {0}".format(dead_nb))
            if dead_rt: print("expired rt: {0}".format(dead_rt))
            if dead_nb:
                self._set_mode(MODE_ACTIVE)
                self._last_mgmt_tx = now
                self.send_topology_report()
            for nid in dead_topo:
                self.notify("MESH_NODE_REMOVE:{0}".format(nid))
            if dead_topo: print("expired topo: {0}".format(dead_topo))
        for pkt in self.dtn.pop_ready(self.routes, now):
            enc = self.codec.encode_data(pkt.src, pkt.dst, pkt.next_hop,
                                         pkt.mid, pkt.ttl, pkt.payload)
            print("DTN→ N{0}→N{1} mid={2}".format(pkt.src, pkt.dst, pkt.mid))
            if not self.radio.send(enc, use_lbt=True):
                self.dtn.enqueue(pkt, now)

    # ── radio poll ──────────────────────────────────────────────────────────

    def poll_radio(self):
        raw = self.radio.poll()
        if raw is None: return
        if HOP_CONFIRM and bytes(raw[:2]) == b"A:":
            try: self._unconfirmed.pop(tuple(int(v) for v in bytes(raw[2:]).split(b":")), None)
            except ValueError: pass
            return
        try: pkt = self.codec.decode(raw)
        except Exception as e: print("decode err: {0}".format(e)); return
        if isinstance(pkt, HelloPacket):    self._on_hello(pkt)
        elif isinstance(pkt, RouteAdPacket): self._on_route(pkt)
        elif isinstance(pkt, DataPacket):    self._on_data(pkt)

    def _on_hello(self, pkt):
        if pkt.src == self.node_id: return
        rssi = self.radio.rssi(); snr = self.radio.snr()
        self._last_neighbor_seen = time.monotonic()
        now = time.monotonic()
        prev = self.neighbors.get(pkt.src)
        is_new = prev is None
        topology_changed = (
            is_new or
            (prev.get("role", "?") != pkt.role if prev else False) or
            (abs(int(rssi) - int(prev.get("rssi", rssi))) > RSSI_CHANGE_THRESH if prev else False)
        )
        # A controller that does not list this node has started again or cannot hear it.
        forgotten = ((pkt.role == "C" or pkt.src == CONTROLLER_ID)
                     and self.node_id not in pkt.neighbors)
        should_orient = is_new or (forgotten and self._mode == MODE_QUIET)
        self.neighbors.update(pkt.src, rssi=rssi, snr=snr, role=pkt.role, now_s=now)
        self._avoid.pop(pkt.src, None)  # it is there again
        # Direct neighbor = 1 hop away; install route immediately so WELCOME can reach them
        self.routes.update(pkt.src, pkt.src, 0, link_rssi=rssi, now_s=now)
        self.notify("MESH_NB:{0}|{1}|{2:.1f}|{3}".format(pkt.src, rssi, snr, pkt.role))
        log_event("RX_H", "N{0}|{1}|rssi={2} snr={3:.0f}".format(pkt.src, pkt.role, rssi, snr))
        if topology_changed:
            self._schedule_topology_report(now, delay_s=TOPO_TX_OFFSET_S + random.uniform(0.0, 1.0))
        if should_orient:
            if not is_new:
                self._set_mode(MODE_ACTIVE)
            self.send_data(pkt.src, "WELCOME:{0}".format(self.role), allow_dtn=False)
            print("TX WELCOME to N{0}".format(pkt.src))
            # Tell the new node the current routing mode.
            self.send_data(pkt.src, "CMD:ROUTING:{0}".format(self._routing_mode), allow_dtn=False)
            # Orient the new node about our known network.
            self.send_orientation(pkt.src)
            # Report topology shortly after WELCOME/O instead of in the same burst.
            self._schedule_topology_report(now, delay_s=TOPO_TX_OFFSET_S + random.uniform(0.0, 1.0))
        # Adaptive SF check — escalate immediately if needed
        if SF_AUTO_ENABLED and _cfg['sf_mode'] == "auto" and sf_check_up(self.neighbors._items):
            self._apply_sf_change(broadcast=True)
        # Piggyback topology: hello carries sender's neighbour RSSI list.
        # Feed into topology tracker — same data as a T: packet, zero extra airtime.
        if pkt.neighbors:
            added, _ = self.topo_tracker.feed(
                TopologyPacket(pkt.src, 0, pkt.neighbors, {pkt.src: pkt.role}), now, repeats=False)
            for nid in added:
                self.notify("MESH_NODE_ADD:{0}".format(nid))
            for nid, val in sorted(pkt.neighbors.items()):
                r, s = val if isinstance(val, tuple) else (int(val), 0.0)
                print("TOPO_EDGE:N{0}-N{1}|RSSI:{2}|SNR:{3:.1f}".format(
                    pkt.src, nid, int(r), s))
            # Notify compact topology update for dashboard
            edges = self.topo_tracker.edges()
            if edges:
                compact = ";".join(
                    "{0},{1},{2},{3:.0f}".format(a, b, int(r), s)
                    for a, b, r, s in edges)
                topo_line = "MESH_TOPO:" + compact
                if len(topo_line) <= BLE_NOTIFY_MAX_LEN:
                    self.notify(topo_line)
                else:
                    for a, b, r, s in edges:
                        self.notify("MESH_LINK:{0},{1},{2},{3:.0f}".format(
                            a, b, int(r), s))

    def _on_route(self, pkt):
        if pkt.orig == self.node_id or self.route_cache.seen((pkt.orig, pkt.mid)):
            return
        self.route_cache.mark((pkt.orig, pkt.mid))
        rssi = self.radio.rssi(); snr = self.radio.snr()
        self._last_neighbor_seen = time.monotonic()
        self.neighbors.update(pkt.fwd, rssi=rssi, snr=snr, now_s=time.monotonic())
        self._avoid.pop(pkt.fwd, None)
        improved = self.routes.update(pkt.orig, pkt.fwd, pkt.hops,
                                      link_rssi=rssi, now_s=time.monotonic())
        route = self.routes.get(pkt.orig) or {}
        print("RX R N{0}←N{1} hops={2} mid={3} →nh=N{4} total={5} {6}".format(
            pkt.orig, pkt.fwd, pkt.hops, pkt.mid,
            route.get("next_hop", "?"), route.get("hops", "?"),
            "[NEW]" if improved else "[known]"))
        if improved:
            self.dtn.wake(pkt.orig, time.monotonic())
            self.notify("MESH_ROUTE:{0}|{1}|{2}".format(
                pkt.orig, route["next_hop"], route["hops"]))
        if pkt.hops + 1 < ROUTE_TTL:
            time.sleep(random.uniform(ROUTE_JITTER_MIN_S, ROUTE_JITTER_MAX_S))
            self.radio.send(
                self.codec.encode_route_ad(pkt.orig, self.node_id, pkt.mid, pkt.hops + 1),
                use_lbt=True)

    def _on_data(self, pkt):
        if HOP_CONFIRM and self._check_confirmation(pkt): return
        if pkt.src == self.node_id: return
        is_broadcast = pkt.dst == 0 or pkt.next_hop == 0
        is_for_me = pkt.dst == self.node_id or pkt.next_hop == self.node_id
        # Passive route learning removed: pkt.next_hop is the forward direction toward
        # pkt.dst, not the return path toward pkt.src. Installing it as next_hop for
        # pkt.src produces incorrect routes. Orientation packets (O:) handle fast
        # convergence for new nodes without this ambiguity.
        if not is_broadcast and not is_for_me: return
        if HOP_CONFIRM and pkt.next_hop == self.node_id and not pkt.payload.startswith(
                _NOT_CONFIRMED) and (
                pkt.dst == self.node_id or (pkt.src, pkt.mid) in self._tried):
            self._confirm(pkt)
        key = _packet_key(pkt.src, pkt.mid, pkt.payload)
        if self.data_cache.seen(key): return
        self.data_cache.mark(key)
        rssi = self.radio.rssi(); snr = self.radio.snr()
        if pkt.next_hop and pkt.next_hop != pkt.dst and pkt.next_hop != 0:
            nh_str = "→N{0}→".format(pkt.next_hop)
        else:
            nh_str = "→"
        print("RX D N{0}{1}N{2} mid={3} ttl={4} rssi={5} snr={6:.1f} '{7}'".format(
            pkt.src, nh_str, pkt.dst, pkt.mid, pkt.ttl, rssi, snr, pkt.payload))
        if pkt.dst == 0 or pkt.dst == self.node_id:
            # Directly-received unicast: ensure the sender is a neighbour so
            # the endpoint can reply without a pre-existing route table entry.
            if pkt.dst == self.node_id and pkt.ttl == TTL_DEFAULT:
                if not self.neighbors.has(pkt.src):
                    self.neighbors.update(pkt.src, rssi=rssi, snr=snr, now_s=time.monotonic())
            payload_str = str(pkt.payload)
            if payload_str.startswith("WELCOME:"):
                role = payload_str[8:]
                # Only update neighbor table if already a direct neighbor (has real RSSI).
                # WELCOME arrives via routed unicast — its RSSI is the last-hop link, not src.
                if self.neighbors.has(pkt.src):
                    self.neighbors.update(pkt.src, role=role, now_s=time.monotonic())
                self.notify("MESH_NB:{0}|{1}|{2:.1f}|{3}".format(pkt.src, rssi, snr, role))
                print("RX WELCOME from N{0} role={1}".format(pkt.src, role))
            elif payload_str.startswith("TOPO:"):
                self.set_topology_reports(payload_str[5:])
            elif payload_str.startswith("SF:"):
                # FROZEN: SF7-only, ignore all SF commands
                print("SF: frozen — dropping over-the-air SF command")
                return
            elif payload_str.startswith("MODE:"):
                self.set_mode(payload_str[5:])
            elif payload_str.startswith("CMD:ROUTING:"):
                try:
                    self.set_routing_mode(int(payload_str[12:]))
                except ValueError:
                    print("ROUTING: bad payload")
            elif payload_str.startswith("T:"):
                try:
                    tp = self.codec._decode_topology(payload_str)
                    added, _ = self.topo_tracker.feed(tp, time.monotonic())
                    for nid in added:
                        self.notify("MESH_NODE_ADD:{0}".format(nid))
                    for nid, role in tp.roles.items():
                        self.notify("MESH_ROLE:{0}|{1}".format(nid, role))
                    edges = self.topo_tracker.edges()
                    # Compressed format: integer RSSI (sign kept), integer SNR.
                    # Fits BLE_NOTIFY_MAX_LEN (100 bytes) for up to ~5 nodes.
                    # Falls back to per-edge MESH_LINK: notifications when longer.
                    if edges:
                        compact = ";".join(
                            "{0},{1},{2},{3:.0f}".format(a, b, int(r), s)
                            for a, b, r, s in edges)
                        topo_line = "MESH_TOPO:" + compact
                        if len(topo_line) <= BLE_NOTIFY_MAX_LEN:
                            self.notify(topo_line)
                        else:
                            for a, b, r, s in edges:
                                self.notify("MESH_LINK:{0},{1},{2},{3:.0f}".format(
                                    a, b, int(r), s))
                    else:
                        self.notify("MESH_TOPO:none")
                    for a, b, r, s in edges:
                        print("TOPO_EDGE:N{0}-N{1}|RSSI:{2}|SNR:{3:.1f}".format(a, b, r, s))
                    print("RX T from N{0} seq={1} nbrs={2}".format(
                        tp.src, tp.seq, len(tp.neighbors)))
                except Exception as e:
                    print("topo decode err: {0}".format(e))
            elif payload_str.startswith("O:"):
                try:
                    op = self.codec._decode_orientation(payload_str)
                    if op.dst == self.node_id:
                        for dest, hops in op.routes.items():
                            self.routes.update(dest, op.src, hops,
                                               link_rssi=rssi, now_s=time.monotonic())
                        print("RX O from N{0} routes={1}".format(op.src, len(op.routes)))
                except Exception as e:
                    print("orient decode err: {0}".format(e))
            elif payload_str.startswith("RERR:"):
                try:
                    broken_dst = int(payload_str[5:])
                    self.notify("MESH_ERR:RERR:{0}".format(broken_dst))
                    self._set_mode(MODE_ACTIVE)
                    print("RX RERR from N{0} broken dst=N{1}".format(pkt.src, broken_dst))
                except ValueError:
                    print("RERR: bad payload")
            # Drop broadcast actuator commands on non-endpoint nodes.
            # Protocol commands (MODE:, CMD:ROUTING:, T:, O:, etc.) are exempt
            # so they can be relayed further into the mesh.
            if pkt.dst == 0 and _is_control_payload(pkt.payload):
                if not str(pkt.payload).startswith(_RELAY_ALLOWED_BROADCAST):
                    if self.endpoint is None:
                        self.notify("MESH_DROP:BROADCAST_CONTROL:{0}:{1}".format(pkt.src, pkt.mid))
                        return
                # Endpoint present, or protocol command — deliver below
            self.notify("MESH_RX:{0}|{1}|{2}|{3}|{4}|{5:.1f}|{6}".format(
                pkt.src, pkt.dst, pkt.mid, pkt.ttl, rssi, snr, pkt.payload))
            if self.endpoint is not None: self.endpoint.on_data(pkt, self)
        if pkt.dst == self.node_id or pkt.ttl <= 1: return
        if pkt.next_hop == 0:
            # Topology reports always forward. SF commands are frozen and dropped above.
            payload_str = str(pkt.payload)
            if not payload_str.startswith("T:"):
                if random.random() > _relay_probability(rssi): return
            time.sleep(random.uniform(RELAY_JITTER_MIN_S, RELAY_JITTER_MAX_S))
            self.radio.send(self.codec.encode_data(
                pkt.src, pkt.dst, 0, pkt.mid, pkt.ttl - 1, pkt.payload), use_lbt=True)
            return
        if pkt.next_hop != self.node_id: return
        next_hop = self._next_hop_for(pkt.dst)
        if next_hop is None:
            if not _is_control_payload(pkt.payload):
                pkt.ttl -= 1; self.dtn.enqueue(pkt, time.monotonic())
                print("DTN relay queue dst=N{0} mid={1}".format(pkt.dst, pkt.mid))
            else:
                print("DROP relay no route dst=N{0} mid={1} control".format(pkt.dst, pkt.mid))
            # RERR: flood a route-error back toward the originator; kick beaconing up.
            self._set_mode(MODE_ACTIVE)
            rerr_mid = (self.msg_id + 1) & 0xFF; self.msg_id = rerr_mid
            self.radio.send(self.codec.encode_data(
                self.node_id, pkt.src, 0, rerr_mid,
                min(pkt.ttl, 3), "RERR:{0}".format(pkt.dst)), use_lbt=False)
            print("TX RERR dst=N{0} back to N{1}".format(pkt.dst, pkt.src))
            return
        time.sleep(random.uniform(RELAY_JITTER_MIN_S, RELAY_JITTER_MAX_S))
        ok = self.radio.send(self.codec.encode_data(
            pkt.src, pkt.dst, next_hop, pkt.mid, pkt.ttl - 1, pkt.payload), use_lbt=True)
        self._await_confirmation(DataPacket(
            pkt.src, pkt.dst, next_hop, pkt.mid, pkt.ttl - 1, pkt.payload))
        if ok:
            print("FWD D N{0}→N{1}→N{2} mid={3} ttl={4}".format(
                pkt.src, next_hop, pkt.dst, pkt.mid, pkt.ttl - 1))
        else:
            print("FWD_FAIL D N{0}→N{1}→N{2} mid={3}".format(
                pkt.src, next_hop, pkt.dst, pkt.mid))

def _relay_probability(rssi):
    if rssi > -60: return 0.40
    if rssi > -75: return 0.65
    if rssi > -90: return 0.85
    return 0.97

def _route_score(hops, rssi, rssi_per_hop=ROUTE_RSSI_PER_HOP):
    """Composite route metric. Lower score = better route.
    rssi_per_hop controls mode: 200=HOP_FIRST, 20=RSSI_FIRST (default).
    """
    if rssi is None or int(rssi) <= -999:
        return int(hops) * int(rssi_per_hop) + 100
    rssi_clamped = max(-130, min(-30, int(rssi)))
    penalty = WEAK_LINK_PENALTY if LINK_MARGIN and rssi_clamped < WEAK_LINK_DBM else 0
    return int(hops) * int(rssi_per_hop) - rssi_clamped + penalty

def _packet_key(src, mid, payload):
    """Recognises a repeated packet. The number alone is not enough: after a restart a node uses it again."""
    return (src, mid, hash(str(payload)))

def _is_control_payload(payload):
    return str(payload).startswith(CONTROL_PREFIXES)

# ── Event log writer (writes mesh_log.csv on CIRCUITPY if LOG_TO_FILE=True) ──

def log_event(event_type, details):
    """Write a structured event line. If LOG_TO_FILE, also append to mesh_log.csv."""
    ts = time.monotonic()
    line = "[{0:7.1f}] {1} {2}".format(ts, event_type, details)
    print(line)
    if not LOG_TO_FILE: return
    try:
        fn = "mesh_log.csv"
        _cfg['log_lines'] = _cfg.get('log_lines', 0) + 1
        if _cfg['log_lines'] >= LOG_FILE_MAX_LINES:
            _cfg['log_lines'] = 0
            try:
                import os
                for i in range(5, 0, -1):
                    old = "mesh_log.{0}.csv".format(i) if i > 1 else "mesh_log.old.csv"
                    newer = "mesh_log.{0}.csv".format(i + 1) if i < 5 else "mesh_log.csv"
                    try: os.rename(old, newer)
                    except Exception: pass
            except Exception: pass
        with open(fn, "a") as f:
            f.write("{0:.1f},{1},{2}\n".format(ts, event_type, details.replace(",", ";")))
    except Exception:
        pass  # silently ignore write errors (disk full, etc.)

# ── Adaptive SF checks ──────────────────────────────────────────────────────

def sf_check_up(neighbor_table):
    """Escalate network_sf if any direct link is persistently degraded.
    Requires SF_UP_CONSECUTIVE consecutive readings below threshold before acting."""
    if _cfg['network_sf'] >= 12: return False
    sf = _cfg['network_sf']
    snr_hold = SF_HOLD.get(sf, -99)
    rssi_hold = SF_RSSI_HOLD.get(sf, -130)
    degraded = False
    for nb in neighbor_table.values():
        if nb.get("snr", 0) < snr_hold or nb.get("rssi", 0) < rssi_hold:
            degraded = True
            break
    if degraded:
        _cfg['sf_bad_count'] = _cfg.get('sf_bad_count', 0) + 1
        if _cfg['sf_bad_count'] >= SF_UP_CONSECUTIVE:
            _cfg['network_sf'] += 1
            _cfg['sf_good_since'] = None
            _cfg['sf_bad_count'] = 0
            return True
    else:
        _cfg['sf_bad_count'] = 0
    return False

def sf_check_down(neighbor_table, now_s):
    """De-escalate network_sf after sustained good links. Returns True if changed."""
    if _cfg['network_sf'] <= 7 or not neighbor_table: return False
    down = SF_DOWN.get(_cfg['network_sf'], 99)
    all_good = all(nb.get("snr", -99) > down for nb in neighbor_table.values())
    if not all_good:
        _cfg['sf_good_since'] = None
        return False
    if _cfg['sf_good_since'] is None:
        _cfg['sf_good_since'] = now_s
        return False
    if now_s - _cfg['sf_good_since'] >= SF_DOWN_HOLD_S:
        _cfg['network_sf'] -= 1
        _cfg['sf_good_since'] = None
        return True
    return False

# ═══════════════════════════════════════════════════════════════════════════════
# TOPOLOGY TRACKER — aggregates T reports into a full network graph
# ═══════════════════════════════════════════════════════════════════════════════

class TopologyTracker:
    def __init__(self, cache_size=60, expire_s=180.0):
        self.cache_size = int(cache_size)
        self.expire_s = float(expire_s)
        self._graph = {}        # {node_id: {neighbor_id: rssi}}
        self._seen = {}         # {(src, seq): True} dedup
        self._known = set()     # set of all known node IDs
        self.roles = {}         # {node_id: role}, also of nodes several hops away
        self._last_seen = {}    # {node_id: timestamp} for expiry

    def feed(self, pkt, now_s, repeats=True):
        """Process a TopologyPacket, return (added_nodes, removed_nodes).
        `repeats`: other nodes repeat this packet, so it can arrive several times."""
        if repeats:
            if (pkt.src, pkt.seq) in self._seen:
                return [], []
            self._seen[(pkt.src, pkt.seq)] = True
            if len(self._seen) > self.cache_size:
                self._seen.pop(next(iter(self._seen)))
        self.roles.update(pkt.roles)

        added = []
        old_neighbors = set(self._graph.get(pkt.src, {}).keys())
        new_neighbors = set(pkt.neighbors.keys())

        # Store (rssi, snr) per neighbor; normalize legacy int-only values
        norm = {}
        for nid, val in pkt.neighbors.items():
            if isinstance(val, tuple):
                norm[nid] = val
            else:
                norm[nid] = (int(val), 0.0)
        self._graph[pkt.src] = norm
        self._last_seen[pkt.src] = float(now_s)

        for nid in new_neighbors:
            self._last_seen[nid] = float(now_s)
            if nid not in self._known:
                self._known.add(nid); added.append(nid)

        return added, []  # removed handled by expire()

    def expire(self, now_s):
        """Remove stale nodes, return list of removed node IDs."""
        removed = []
        for nid in list(self._last_seen.keys()):
            if float(now_s) - self._last_seen[nid] > self.expire_s:
                del self._last_seen[nid]
                self._graph.pop(nid, None)
                if nid in self._known:
                    self._known.discard(nid); removed.append(nid)
                # Clean dangling references
                for src in list(self._graph.keys()):
                    if nid in self._graph.get(src, {}):
                        del self._graph[src][nid]
        return removed

    def edges(self):
        """Return deduplicated edge list: [(a, b, rssi, snr), ...]."""
        result = []
        seen = set()
        for src, neighbors in self._graph.items():
            for nbr, val in neighbors.items():
                key = (min(src, nbr), max(src, nbr))
                if key not in seen:
                    seen.add(key)
                    if isinstance(val, tuple):
                        rssi, snr = val
                    else:
                        rssi, snr = int(val), 0.0
                    result.append((key[0], key[1], rssi, snr))
        return result

    def next_hop(self, src, dst, direct_neighbors, avoid=(), min_rssi=-999):
        """Return first hop from src to dst using fresh topology edges.
        Neighbours in `avoid` are not used as the first hop, links below `min_rssi` not at all."""
        src = int(src); dst = int(dst)
        if src == dst: return None
        graph = {}
        def add_edge(a, b):
            a = int(a); b = int(b)
            graph.setdefault(a, set()).add(b)
            graph.setdefault(b, set()).add(a)
        for a, b, rssi, _s in self.edges():
            if rssi >= min_rssi: add_edge(a, b)
        for nid in direct_neighbors:
            add_edge(src, nid)
        if src not in graph or dst not in graph:
            return None
        queue = [(src, None)]
        seen = set([src])
        while queue:
            node, first_hop = queue.pop(0)
            for nbr in sorted(graph.get(node, [])):
                if nbr in seen: continue
                if node == src and nbr in avoid: continue
                hop = nbr if node == src else first_hop
                if nbr == dst:
                    return hop
                seen.add(nbr)
                queue.append((nbr, hop))
        return None

    def known_nodes(self):
        return sorted(self._known)

# ═══════════════════════════════════════════════════════════════════════════════
# ENDPOINTS (from software/endpoints/)
# ═══════════════════════════════════════════════════════════════════════════════

class BaseEndpoint:
    def tick(self, mesh): pass
    def on_data(self, packet, mesh): pass
    def on_local_command(self, command, mesh): return False

class ControllerEndpoint(BaseEndpoint):
    def on_data(self, packet, mesh):
        print("DELIVER C N{0}→N{1} '{2}'".format(packet.src, packet.dst, packet.payload))
        if str(packet.payload).startswith("PARROT:"):
            mesh.send_data(packet.src, "PONG:{0}:{1}".format(
                mesh.node_id, str(packet.payload)[7:]), allow_dtn=False)

class GadgetEndpoint(BaseEndpoint):
    def __init__(self, capabilities=None):
        self.capabilities = capabilities or {}
        self.debug_enabled = False
        self.debug_target = int(ENDPOINT_DEBUG_TARGET_NODE)
        self._last_debug_s = time.monotonic()
        self._debug_seq = 0
        self._recent_ctrl = {}
        self._pending_ctrl = {}

    def on_data(self, packet, mesh):
        if packet.dst != mesh.node_id: return
        payload = str(packet.payload)
        print("DELIVER E N{0}→N{1} '{2}'".format(packet.src, packet.dst, payload))
        if payload == "PING":
            mesh.send_data(packet.src, "ACK:PING:{0}".format(mesh.node_id), allow_dtn=False)
        elif payload == "CAPS?":
            caps = ",".join(sorted(self.capabilities.keys())) or "none"
            mesh.send_data(packet.src, "CAPS:{0}:{1}".format(mesh.node_id, caps), allow_dtn=False)
        elif payload.startswith("SERVO:"):
            self._handle_servo(packet, mesh, payload)
        elif payload.startswith("ENDPOINT:DEBUG"):
            self._handle_debug_command(payload, packet.src, mesh)
        elif payload.startswith("SIM:ACK:"):
            self._handle_sim_ack(payload[8:], mesh, ok=True)
        elif payload.startswith("SIM:ERR:"):
            self._handle_sim_ack(payload[8:], mesh, ok=False)
        elif payload.startswith("CTRL:"):
            self._handle_tagged_control(packet, mesh, payload)
        elif self._is_control_payload(payload):
            self._handle_control(packet, mesh, payload)
        elif payload.startswith("CMD:") or payload.startswith("ENDPOINT:"):
            mesh.send_data(packet.src, "ERROR:ENDPOINT:UNSUPPORTED", allow_dtn=False)

    def tick(self, mesh):
        if not self.debug_enabled: return
        now = time.monotonic()
        if now - self._last_debug_s < ENDPOINT_DEBUG_INTERVAL_S: return
        self._last_debug_s = now
        self._debug_seq = self._debug_seq + 1
        mesh.send_data(self.debug_target, "DEBUG:PING:{0}".format(self._debug_seq), allow_dtn=False)

    def on_local_command(self, command, mesh):
        text = str(command).strip()
        if not text: return False
        if text.startswith("SERVO:"):
            self._handle_servo_local(mesh, text)
            return True
        if text.startswith("DEBUG"):
            if ":" in text:
                text = "ENDPOINT:" + text
            else:
                rest = text[5:].strip()
                if rest:
                    text = "ENDPOINT:DEBUG:" + rest.replace(" ", ":")
                else:
                    text = "ENDPOINT:DEBUG:ON"
            self._handle_debug_command(text, mesh.node_id, mesh)
            return True
        if text.startswith("SIM:ACK:"):
            self._handle_sim_ack(text[8:], mesh, ok=True)
            return True
        if text.startswith("SIM:ERR:"):
            self._handle_sim_ack(text[8:], mesh, ok=False)
            return True
        if self._is_control_payload(text):
            self._emit_control_command(text)
            print("ACK:CTRL:{0}".format(text))
            return True
        return False

    def _is_control_payload(self, payload):
        text = str(payload or "").strip().upper()
        if not text:
            return False
        return any(text.startswith(prefix) for prefix in CONTROL_PREFIXES)

    def _emit_control_command(self, payload):
        text = str(payload).strip()
        if text:
            print(text)

    def _handle_control(self, packet, mesh, payload):
        self._emit_control_command(payload)
        mesh.send_data(packet.src, "ACK:CTRL:{0}".format(payload), allow_dtn=False)

    def _handle_tagged_control(self, packet, mesh, payload):
        parts = str(payload).split(":", 2)
        if len(parts) != 3 or not parts[1] or not parts[2]:
            mesh.send_data(packet.src, "ERROR:CTRL:{0}".format(payload), allow_dtn=False)
            return
        ctrl_id = parts[1]
        inner = parts[2]
        self._expire_recent_ctrl()
        seen = self._recent_ctrl.get(ctrl_id)
        if seen == inner:
            mesh.send_data(packet.src, "ACK:CTRL:{0}".format(payload), allow_dtn=False)
            return
        pending = self._pending_ctrl.get(ctrl_id)
        if pending and pending.get("cmd") == inner:
            return
        self._pending_ctrl[ctrl_id] = {
            "src": int(packet.src),
            "wrapped": str(payload),
            "cmd": inner,
            "seen": time.monotonic(),
        }
        sim_cmd = "SIM:CMD:{0}:{1}".format(ctrl_id, inner)
        print(sim_cmd)
        # Send SIM:CMD back over mesh so controller forwards it to BLE dashboard.
        # This is required when the dashboard is connected via BLE (not serial to robot).
        mesh.send_data(int(packet.src), sim_cmd, allow_dtn=False)

    def _expire_recent_ctrl(self):
        while len(self._recent_ctrl) > 32:
            first = next(iter(self._recent_ctrl))
            del self._recent_ctrl[first]
        now = time.monotonic()
        for ctrl_id, item in list(self._pending_ctrl.items()):
            if now - item.get("seen", now) > 30.0:
                del self._pending_ctrl[ctrl_id]

    def _handle_sim_ack(self, ctrl_id, mesh, ok):
        ctrl_id = str(ctrl_id or "").strip()
        if not ctrl_id:
            return
        pending = self._pending_ctrl.pop(ctrl_id, None)
        if not pending:
            print("SIM:ACK dropout ctrl_id={} (no pending entry)".format(ctrl_id))
            return
        wrapped = pending["wrapped"]
        cmd = pending["cmd"]
        if ok:
            self._recent_ctrl[ctrl_id] = cmd
            mesh.send_data(pending["src"], "ACK:CTRL:{0}".format(wrapped), allow_dtn=False)
        else:
            mesh.send_data(pending["src"], "ERROR:CTRL:{0}".format(wrapped), allow_dtn=False)

    def _handle_servo_local(self, mesh, payload):
        servo = self.capabilities.get("servo")
        if servo is None: print("no servo capability"); return
        parts = payload[6:].split(":")
        try:
            angle = servo.move_angle(float(parts[-1]),
                                     min_angle=ENDPOINT_SERVO_MIN_ANGLE,
                                     max_angle=ENDPOINT_SERVO_MAX_ANGLE)
            print("servo angle={0:.1f}".format(angle))
        except Exception as e:
            print("servo err: {0}".format(e))

    def _handle_servo(self, packet, mesh, payload):
        servo = self.capabilities.get("servo")
        if servo is None:
            mesh.send_data(packet.src, "ERROR:SERVO:NO_CAPABILITY", allow_dtn=False)
            return
        parts = payload[6:].split(":")
        try:
            angle = servo.move_angle(float(parts[-1]),
                                     min_angle=ENDPOINT_SERVO_MIN_ANGLE,
                                     max_angle=ENDPOINT_SERVO_MAX_ANGLE)
        except Exception:
            mesh.send_data(packet.src, "ERROR:SERVO:BAD_ANGLE", allow_dtn=False)
            return
        print("endpoint servo angle={0:.1f}".format(angle))
        mesh.send_data(packet.src, "ACK:SERVO:{0:.1f}".format(angle), allow_dtn=False)

    def _handle_debug_command(self, payload, reply_dst, mesh):
        parts = payload.split(":")
        if len(parts) < 3: self._reply(reply_dst, "ERROR:DEBUG:BAD_FORMAT", mesh); return
        action = parts[2]
        if action == "ON":
            if len(parts) > 3:
                try: self.debug_target = int(parts[3])
                except ValueError: self._reply(reply_dst, "ERROR:DEBUG:BAD_TARGET", mesh); return
            self.debug_enabled = True
            self._last_debug_s = time.monotonic() - ENDPOINT_DEBUG_INTERVAL_S
            self._reply(reply_dst, "ACK:DEBUG:ON:{0}".format(self.debug_target), mesh)
        elif action == "OFF":
            self.debug_enabled = False
            self._reply(reply_dst, "ACK:DEBUG:OFF", mesh)
        elif action == "STATUS":
            self._reply(reply_dst, "DEBUG:{0}:{1}".format(
                "ON" if self.debug_enabled else "OFF", self.debug_target), mesh)
        else:
            self._reply(reply_dst, "ERROR:DEBUG:BAD_ACTION", mesh)

    def _reply(self, reply_dst, payload, mesh):
        if int(reply_dst) == int(mesh.node_id): print(payload); return
        mesh.send_data(reply_dst, payload, allow_dtn=False)

class RelayEndpoint(BaseEndpoint):
    def on_data(self, packet, mesh):
        print("DELIVER R N{0}→N{1} '{2}'".format(packet.src, packet.dst, packet.payload))

# ═══════════════════════════════════════════════════════════════════════════════
# ACTUATORS (from hardware/actuators.py)
# ═══════════════════════════════════════════════════════════════════════════════

class PwmServoActuator:
    def __init__(self, pin_name="D7", min_us=500, max_us=2500, frequency=50):
        import board
        import pwmio
        self.pin_name = str(pin_name)
        self.min_us = int(min_us); self.max_us = int(max_us)
        self.frequency = int(frequency)
        pin = getattr(board, self.pin_name)
        self._period_us = 1000000 // self.frequency
        self._pwm = pwmio.PWMOut(pin, frequency=self.frequency, duty_cycle=0)
        self.angle = None

    def move_angle(self, angle, min_angle=0, max_angle=180):
        angle = max(float(min_angle), min(float(max_angle), float(angle)))
        pulse_us = self.min_us + (angle / 180.0) * (self.max_us - self.min_us)
        self._pwm.duty_cycle = int(pulse_us / self._period_us * 65535)
        self.angle = angle
        return angle

    def deinit(self): self._pwm.deinit()

# ═══════════════════════════════════════════════════════════════════════════════
# HARDWARE PLATFORM (from hardware/base.py)
# ═══════════════════════════════════════════════════════════════════════════════

class LoraKeys:
    SCK="sck"; MISO="miso"; MOSI="mosi"; RST="rst"
    NSS="nss"; BUSY="busy"; DIO1="dio1"; RF_SW="rf_sw"

class HardwarePlatform:
    def __init__(self, group_id, node_id, freq_base=900.0, freq_step=1.0):
        self.group_id = int(group_id); self.node_id = node_id
        self.freq_base = float(freq_base); self.freq_step = float(freq_step)
        self.lora = None; self.spi = None; self.led = None
        self.rf_switch = None; self._serial_input_buffer = ""
        self._pins = {}; self.ble = None; self.advertisement = None

    def getIdentifier(self):
        return "G{0}N{1}".format(self.group_id, self.node_id)

    @property
    def frequency_mhz(self):
        return self.freq_base + (self.group_id - 1) * self.freq_step

    @property
    def board_name(self):
        raise NotImplementedError

    @property
    def ble_name(self):
        return self.getIdentifier()

    def setup_pins(self):
        raise NotImplementedError

    def setup_leds(self): return False

    def setup_lora(self, bw=125.0, sf=7, cr=5, useRegulatorLDO=True,
                   tcxoVoltage=1.8, power=22, rf_sw_tx_high=True, debug=False):
        import busio
        import digitalio
        from sx1262 import SX1262
        if not self._pins:
            print("No pins set up!"); return False
        self.rf_switch = digitalio.DigitalInOut(self._pins[LoraKeys.RF_SW])
        self.rf_switch.direction = digitalio.Direction.OUTPUT
        self.rf_switch.value = False
        self.spi = busio.SPI(self._pins[LoraKeys.SCK],
                             self._pins[LoraKeys.MOSI],
                             self._pins[LoraKeys.MISO])
        try:
            self.lora = SX1262(self.spi,
                self._pins[LoraKeys.SCK], self._pins[LoraKeys.MOSI],
                self._pins[LoraKeys.MISO], self._pins[LoraKeys.NSS],
                self._pins[LoraKeys.DIO1], self._pins[LoraKeys.RST],
                self._pins[LoraKeys.BUSY], rf_sw=self.rf_switch,
                rf_sw_tx_high=rf_sw_tx_high)
        except TypeError:
            self.lora = SX1262(self.spi,
                self._pins[LoraKeys.SCK], self._pins[LoraKeys.MOSI],
                self._pins[LoraKeys.MISO], self._pins[LoraKeys.NSS],
                self._pins[LoraKeys.DIO1], self._pins[LoraKeys.RST],
                self._pins[LoraKeys.BUSY])
        self.lora.begin(freq=self.frequency_mhz, bw=bw, sf=sf, cr=cr,
                        useRegulatorLDO=useRegulatorLDO, tcxoVoltage=tcxoVoltage,
                        power=power, debug=debug)
        if hasattr(self.lora, "recv_start"): self.lora.recv_start()
        print("lora ok  {0} MHz  SF{1}".format(self.frequency_mhz, sf))
        return True

    def build_endpoint_capabilities(self, runtime_config=None):
        capabilities = {}
        actuator = ENDPOINT_ACTUATOR
        if actuator == "pwm_servo" and ENDPOINT_ENABLE_PWM_SERVO:
            try:
                capabilities["servo"] = PwmServoActuator(
                    pin_name=ENDPOINT_SERVO_PIN,
                    min_us=ENDPOINT_SERVO_MIN_US,
                    max_us=ENDPOINT_SERVO_MAX_US)
            except Exception as e:
                print("endpoint servo unavailable: {0}".format(e))
        return capabilities

    def set_radio_tx_mode(self):
        if self.rf_switch is not None: self.rf_switch.value = True

    def set_radio_rx_mode(self):
        if self.rf_switch is not None: self.rf_switch.value = False

    def read_serial_line(self):
        try:
            import supervisor
            available = int(getattr(supervisor.runtime, "serial_bytes_available", 0))
            if available <= 0: return None
            chunk = sys.stdin.read(available)
            if not chunk: return None
            self._serial_input_buffer += str(chunk)
            if "\n" not in self._serial_input_buffer and "\r" not in self._serial_input_buffer:
                return None
            line = self._serial_input_buffer.replace("\r", "").replace("\n", "").strip()
            self._serial_input_buffer = ""
            return line if line else None
        except Exception: return None

    def blink(self, times=1, on_s=0.05, off_s=0.05): return False

# ═══════════════════════════════════════════════════════════════════════════════
# ESP32-S3 HARDWARE (from hardware/esp32_sx1262.py)
# ═══════════════════════════════════════════════════════════════════════════════

class ESP32SX1262Hardware(HardwarePlatform):
    def __init__(self, group_id, node_id, freq_base=900.0, freq_step=1.0):
        super().__init__(group_id, node_id, freq_base=freq_base, freq_step=freq_step)

    @property
    def board_name(self): return "esp32_sx1262"

    def setup_pins(self):
        import board
        import microcontroller
        self._pins = {
            LoraKeys.SCK:  board.D8,  LoraKeys.MISO: board.D9,
            LoraKeys.MOSI: board.D10, LoraKeys.RST:  board.D1,
            LoraKeys.NSS:  microcontroller.pin.GPIO41,
            LoraKeys.BUSY: microcontroller.pin.GPIO40,
            LoraKeys.DIO1: microcontroller.pin.GPIO39,
            LoraKeys.RF_SW: microcontroller.pin.GPIO38,
        }
        return True

# ═══════════════════════════════════════════════════════════════════════════════
# NRF52840 HARDWARE (from hardware/nrf52840_sx1262.py)
# ═══════════════════════════════════════════════════════════════════════════════

class NRF52840SX1262Hardware(HardwarePlatform):
    def __init__(self, group_id, node_id, freq_base=900.0, freq_step=1.0):
        super().__init__(group_id, node_id, freq_base=freq_base, freq_step=freq_step)

    @property
    def board_name(self): return "nrf52840_sx1262"

    def setup_pins(self):
        import board
        self._pins = {
            LoraKeys.SCK:  board.D8,  LoraKeys.MISO: board.D9,
            LoraKeys.MOSI: board.D10, LoraKeys.NSS:  board.D4,
            LoraKeys.RST:  board.D2,  LoraKeys.BUSY: board.D3,
            LoraKeys.DIO1: board.D1,  LoraKeys.RF_SW: board.D5,
        }
        return True

    def setup_leds(self):
        try:
            import board
            import digitalio
            led_pin = getattr(board, "LED_BLUE", None) or getattr(board, "LED", None)
            if led_pin is None:
                return False
            self.led = digitalio.DigitalInOut(led_pin)
            self.led.direction = digitalio.Direction.OUTPUT
            self.led.value = True
            return True
        except Exception as e:
            print("led unavailable: {0}".format(e))
            self.led = None
            return False

    def blink(self, times=1, on_s=0.05, off_s=0.05):
        if self.led is None: return False
        for _ in range(int(times)):
            self.led.value = False; time.sleep(float(on_s))
            self.led.value = True;  time.sleep(float(off_s))
        return True

# ═══════════════════════════════════════════════════════════════════════════════
# BLE GATEWAY (from software/gateway/ble_gateway.py)
# ═══════════════════════════════════════════════════════════════════════════════

class BleGateway:
    def __init__(self, group_id, node_id):
        self.group_id = int(group_id); self.node_id = int(node_id)
        self.ble = None; self.service = None; self.advertisement = None
        self.ok = False
        self._init_ble()

    def _init_ble(self):
        try:
            import adafruit_ble
            from adafruit_ble.advertising.standard import ProvideServicesAdvertisement
            from adafruit_ble.characteristics import Characteristic
            from adafruit_ble.services import Service
            from adafruit_ble.uuid import VendorUUID
            gid_hex = "{0:02x}".format(self.group_id)

            class MeshService(Service):
                uuid = VendorUUID("13172b58-{0}40-4150-b42d-22f30b0a0499".format(gid_hex))
                cmd_rx = Characteristic(
                    uuid=VendorUUID("13172b58-{0}41-4150-b42d-22f30b0a0499".format(gid_hex)),
                    properties=(Characteristic.WRITE | Characteristic.WRITE_NO_RESPONSE),
                    max_length=BLE_NOTIFY_MAX_LEN)
                data_tx = Characteristic(
                    uuid=VendorUUID("13172b58-{0}42-4150-b42d-22f30b0a0499".format(gid_hex)),
                    properties=(Characteristic.READ | Characteristic.NOTIFY),
                    max_length=BLE_NOTIFY_MAX_LEN)

            self.ble = adafruit_ble.BLERadio()
            self.ble.name = "{0}{1}".format(BLE_NAME_PREFIX, self.group_id)
            self.service = MeshService()
            self.advertisement = ProvideServicesAdvertisement(self.service)
            self.ok = True
        except Exception as e:
            print("ble unavailable: {0}".format(e))
            self.ok = False

    @property
    def connected(self):
        return bool(self.ok and self.ble.connected)

    def start(self):
        if self.ok and not self._is_advertising():
            self.ble.start_advertising(self.advertisement)

    def stop(self):
        if self.ok and self._is_advertising():
            self.ble.stop_advertising()

    def _is_advertising(self):
        adv = getattr(self.ble, "advertising", False)
        if callable(adv):
            try: return bool(adv())
            except Exception: return False
        return bool(adv)

    def notify(self, msg):
        if not self.connected: return
        try:
            self.service.data_tx = str(msg).encode("utf-8")[:BLE_NOTIFY_MAX_LEN]
        except Exception: pass

    def read_command(self):
        if not self.connected: return None
        try:
            value = self.service.cmd_rx
            if value and len(value) > 0:
                self.service.cmd_rx = b""
                return value.decode("utf-8", "ignore").strip().replace("\x00", "")
        except Exception as e:
            print("ble cmd err: {0}".format(e))
        return None
