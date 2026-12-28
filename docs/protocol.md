# Protocol and Routing

All communication between nodes uses plain ASCII over LoRa. There are three packet types.

---

## Radio parameters

All nodes use the same settings. Mixing parameters breaks everything.

| Parameter | Value |
|-----------|-------|
| Frequency | 912.0 MHz with the default `GROUP_ID` of 13, see [Radio frequency](../README.md#radio-frequency) |
| Bandwidth | 125 kHz |
| Spreading factor | SF7 |
| Coding rate | 4/5 |
| TX power | 22 dBm |
| Preamble | default |
| CRC | enabled |

At SF7/125 kHz, airtime for a short packet is under 50 ms. That's fast enough for interactive control without saturating the channel.

---

## Packet format

### HELLO (`H`)

```
H:<src>:<role>:<sf>[:nid,rssi,snr;...]
```

Broadcast once every 10 seconds (adaptive: 5 s in BOOT/ACTIVE, 30 s in QUIET). Not forwarded — one hop only.

Each interval is shortened by a random part of up to 30 % (`BEACON_JITTER`), and the node listens before it sends. After a
change of the mode, which many nodes make at once, the first beacon waits up to 3 s (`MODE_SPREAD_S`). Without this, the
nodes sent at the same moments again and again and covered each other's beacons.

Purpose: announce yourself to direct neighbors. Every node that hears a HELLO adds the sender to its neighbor table with the measured RSSI and SNR. The `role` field is the single-letter role code (C=controller, R=relay, E=endpoint). The `sf` field tells neighbors what spreading factor this node is using.

Extended format piggybacks the sender's neighbor RSSI/SNR list after the SF field. This gives every hello receiver a mini topology snapshot at zero extra airtime cost, and feeds the `TopologyTracker`.

Example:
```
H:2:R:7
H:3:C:7:1,-45,12.0;4,-68,5.5
```
The first line: node 2 is a relay at SF7 with no neighbors. The second line: node 3 is the controller at SF7, and it can hear nodes 1 (RSSI −45, SNR 12.0) and 4 (RSSI −68, SNR 5.5).

### ROUTE_AD (`R`)

```
R:<orig>:<fwd>:<mid>:<hops>
```

Flooded across the network, up to 5 hops (`ROUTE_TTL = 5`). Sent every 30 seconds by every node, one advertisement per known route.

Fields:
- `orig` — the node this route leads to
- `fwd` — the node that last forwarded this advertisement (your next hop)
- `mid` — message ID for deduplication (8-bit, wraps at 255)
- `hops` — total hops from `orig` to here

When a node receives a ROUTE_AD, it records a route to `orig` via `fwd`. It then re-broadcasts with its own ID as the new `fwd` and increments `hops` by 1.

Example — node 1 advertising itself, received by node 3 via node 2:
```
R:1:2:42:2
```
Node 3 reads this as "I can reach node 1 in 2 hops, next hop is node 2."

### DATA (`D`)

```
D:<src>:<dst>:<next_hop>:<mid>:<ttl>:<payload>
```

Fields:
- `src` — packet origin
- `dst` — intended recipient (0 = broadcast)
- `next_hop` — which node should forward this (0 = everyone)
- `mid` — message ID (8-bit, for deduplication)
- `ttl` — hops remaining before discard (default 6)
- `payload` — the actual content

Example — unicast from node 1 to node 3, via node 2, TTL 5, carrying a servo command:
```
D:1:3:2:17:5:SERVO:90
```

### TOPOLOGY (`T`) — inside D payload

```
T:<src>:<seq>:<nid1,rssi1,snr1,role1>;<nid2,rssi2,snr2,role2>;...
```

Broadcast as a D packet payload, sent event-driven (on neighbor set change) with a max-interval fallback that depends on the adaptive mode (BOOT 30 s, ACTIVE 60 s, NORMAL 120 s, QUIET 300 s). Each node sends a snapshot of its current neighbor table. The controller aggregates incoming T: reports into a `TopologyTracker` graph of the full network, including links it cannot directly hear.

T: packets always forward (bypass probabilistic relay) and bypass LBT/CAD to avoid silent suppression from false busy readings. Minimum gap between consecutive T: reports is 15 seconds (enforced by `TOPO_MIN_GAP_S`); a report that is due earlier waits.

The role lets the controller know the role of nodes that it does not hear itself. Older firmware ignores it.

Example — node 3 can hear nodes 1 and 4:
```
D:3:0:0:99:6:T:3:5:1,-45,12.0;4,-68,5.5
```

### ORIENTATION (`O`) — inside D payload

```
O:<src>:<dst>:<seq>:<dest1,hops1>;<dest2,hops2>;...
```

Unicast D payload sent when a node detects a new neighbor via HELLO. Contains the sender's full route table (destinations and advertised hop counts). A freshly booted node that hears one peer gets the entire known topology in a single exchange, cutting convergence from ~30 s (one ROUTE_AD cycle) to under 5 s.

Also sent when a node in QUIET mode hears a controller HELLO that does not list this node — this handles controller restarts without waiting for the next periodic topology report.

### WELCOME

Short string payload (`WELCOME:<role>`) sent alongside orientation. Carries the sender's role code so role information propagates through the network even before the sender's own HELLO reaches distant nodes.

---

## Protection with a key (optional)

Without a key, everyone within range can read packets and send commands. A key prevents foreign commands. It is
one line in the file `settings.toml` on the drive of every board, and is the same for all nodes of a network:

```toml
MESH_KEY = "at least 16 characters, chosen at random"
```

Every packet then ends with nine more bytes:

| Bytes | Content |
|---|---|
| 1 | node that transmits the packet, which for a forwarded packet is not its origin |
| 4 | counter of this node, one higher for every packet |
| 4 | start of HMAC-SHA256 over the packet, the node and the counter |

A receiver drops a packet if the tag is wrong, or if the counter is not higher than the last one of the same node.
The check is made before the packet is read, so it covers commands, hello packets and routes alike. The counter
continues after a restart: the board stores in its permanent memory up to which number it has counted, in steps of
4096, so the memory is rarely written.

What a key does not do:

- Packets stay readable. The key protects against foreign commands, not against listening.
- All nodes share one key. Whoever can read the drive of one board can act as any node.
- A receiver forgets the counters of the others when it restarts. Until it hears a node again, it would accept an old
  packet of this node. The same is true for a packet that it missed.
- All boards must have the same setting. A node without a key and a node with one do not understand each other.

The key is off by default. It was tested in the [simulation](../simulation/README.md#cost-of-the-protection), not on
boards.

---

## Routing algorithm

Routing is distance-vector (Bellman-Ford) with a composite route score:

```
score = hops × rssi_per_hop − RSSI_clamped   (lower score wins)
```

`RSSI_clamped` is the RSSI of the link limited to the range from −130 to −30 dBm.

Two modes control `rssi_per_hop`:
- **HOP_FIRST** (mode 1, rssi_per_hop=200): hops dominate the score. A 1-hop advantage outweighs any RSSI difference.
- **RSSI_FIRST** (mode 2, rssi_per_hop=20, default): 20 dB of RSSI advantage offsets 1 extra hop.

A route update installs only if `new_score + rssi_margin < cur_score`. The RSSI margin is mode-dependent: 2 dB in ACTIVE (accepts better routes fast), 4 dB in NORMAL, 6 dB in QUIET (resists flapping). This hysteresis prevents route oscillations on minor RSSI variance.

The route table stores: destination → (next_hop, hop_count, link_rssi, last_seen).

When the route table has no entry for a destination, `_next_hop_for()` falls back to BFS over the `TopologyTracker` graph (TOPO_ROUTE). This allows routing through topology reports even when no ROUTE_AD has been received for the destination.

A route that was not confirmed for 45 seconds (`ROUTE_STALE_S`) gives way to any fresh one. Routes expire after 90 seconds with no update, or immediately when the next_hop neighbor expires. Neighbors expire after 120 seconds with no HELLO. There's no explicit route-error packet, so a dead node takes up to 90 seconds to disappear from the table. RERR packets (flooded on forwarding failure) accelerate this: they notify the originator and kick the forwarder into ACTIVE mode for faster beaconing.

---

## Forwarding

### Unicast

When `dst ≠ 0` and `next_hop ≠ 0`, only the node matching `next_hop` forwards the packet. It looks up its own route table to find the next hop toward `dst`, substitutes that as the new `next_hop`, and re-transmits.

#### Confirmation of each hop

With `HOP_CONFIRM = True` in `mesh_core.py`, which is the default, the sender of a unicast packet waits until it hears the next node forward
it. The last node has nothing to forward and answers with a fourth packet type:

```
A:<src>:<mid>
```

`src` and `mid` are those of the confirmed packet. Without confirmation within 0.7 s the packet is repeated, up to
three times, and then sent over another neighbour. The silent neighbour is not used for 30 s, unless it is heard again
or is the only one. A packet that comes back also goes to another neighbour.

All boards of a network need the same setting: older firmware ignores `A` and does not send it, so a packet to such a
board is repeated without need. This was tested in the [simulation](../simulation/README.md), not on boards.

`LINK_MARGIN = True`, which is off by default, counts a link below −118 dBm as three additional hops.

### Flood

When `dst = 0` or `next_hop = 0`, every node that hears the packet decides independently whether to relay it. The relay probability depends on the RSSI of the incoming signal:

| Incoming RSSI | Relay probability |
|--------------|-------------------|
| Better than −60 dBm | 40% |
| −60 to −75 dBm | 65% |
| −75 to −90 dBm | 85% |
| Worse than −90 dBm | 97% |

A weak signal means you're far from the sender — so you relay more aggressively, since you might be the only node that heard it. A strong signal means there are probably closer nodes that will handle the relay.

Before relaying, each node waits a random jitter of 50–200 ms to reduce collisions.

Deduplication prevents loops: every node tracks recently-seen (src, mid) pairs and drops duplicates. The cache holds 60 entries.

---

## DTN queue (store-and-forward)

If a node needs to send a DATA packet but has no route to the destination, it queues the packet instead of dropping it. This is called DTN (Delay-Tolerant Networking).

The queue holds up to 16 packets. Each packet is retried every 3 seconds. If a route to the destination is installed (from a fresh ROUTE_AD), queued packets for that destination are flushed immediately without waiting for the next retry. Packets older than 30 seconds are dropped.

Control-loop payloads (servo commands, motion commands) are not queued — sending a stale servo command after a route recovery would be dangerous. Only informational and diagnostic traffic goes into the DTN queue.

---

## BLE interface (nRF52840 only)

The gateway node exposes a BLE GATT service for the dashboard.

**Service UUID:** `13172b58-{GID_HEX}40-4150-b42d-22f30b0a0499`

Where `GID_HEX` is the GROUP_ID as two hex digits. Group 13 → `0d`.

| Characteristic | Direction | Purpose |
|---------------|-----------|---------|
| `cmd_rx` (`...41...`) | Browser → node | Write commands |
| `data_tx` (`...42...`) | Node → browser | Read / notify |

### Commands from browser to nRF

```
SEND_MESH:<text>         broadcast text to all mesh nodes
SEND_NODE:<dst>:<text>   unicast to node <dst>
PARROT:<text>            echo test, node replies with same text
ROUTES                   request route table dump
NEIGHBORS                request neighbor table dump
```

### Notifications from nRF to browser

```
MESH_INFO:NODE_ID:<n>                            node info
MESH_PING:<n>                                    ping response
MESH_RX:<src>|<dst>|<mid>|<ttl>|<rssi>|<snr>|<payload>   incoming packet
MESH_TX:<src>|<dst>|<nh>|<mid>|<ttl>|<payload>  outgoing packet
MESH_ROUTE:<dest>|<next_hop>|<hops>              one route entry
MESH_NB:<node>|<rssi>|<snr>|<role>               one neighbor entry
MESH_ROLE:<node>|<role>                          role of a node, also several hops away
MESH_ERR:LORA_FAIL                               radio error
MESH_ERR:NO_ROUTE:<dst>                          no route to destination
```

The board keeps one command until it reads it, and a new one replaces it. The dashboard therefore leaves 0.3 s between two
commands. Other programs that send commands over Bluetooth should do the same.

BLE MTU is 100 bytes. Payloads over ~90 bytes will be truncated silently.

---

## Timing summary

| Event | Interval |
|-------|----------|
| HELLO broadcast | Adaptive: 5 s (BOOT/ACTIVE), 10 s (NORMAL), 30 s (QUIET) |
| ROUTE_AD broadcast | Adaptive: 5 s (BOOT), 10 s (ACTIVE), 30 s (NORMAL), 60 s (QUIET) |
| Topology report (T:) | Event-driven; max fallback 30 s (BOOT), 60 s (ACTIVE), 120 s (NORMAL), 300 s (QUIET) |
| Neighbor table expiry | 120 s since last HELLO |
| Route table expiry | 90 s since last ROUTE_AD, or immediate if next_hop neighbor expires |
| Topology tracker expiry | 90 s since last mention |
| Memory of seen packets | 60 s, at most 60 packets |
| BOOT duration | 30 s, then transitions to ACTIVE |
| Mode check interval | 10 s |
| DTN retry interval | 3 s |
| DTN max hold time | 30 s |
| Flood relay jitter | 50–200 ms random |
| Route ad jitter | 20–120 ms random |
| Management TX gap | 750 ms minimum between periodic H/R/T packets |

---

## Known limitations

- No delivery acknowledgement. Use `PARROT` or `PING` for round-trip testing.
- Message IDs are 8-bit and wrap at 255. The deduplication cache (60 entries) limits false-positive drops in dense networks.
- Dead nodes take up to 90 seconds to leave the route table. There's no route-error packet.
- Mesh diameter is capped at 5 relay hops (`ROUTE_TTL` in `mesh_core.py`). Change it if you need more.
- Single channel, no frequency hopping.
- Route convergence after node failure can take up to 90 s (route expiry) + one ROUTE_AD cycle.
- Adaptive SF code exists but is frozen (`SF_AUTO_ENABLED = False`) pending hardware validation.
