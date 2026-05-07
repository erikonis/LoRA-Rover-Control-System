# Protocol and Routing

All communication between nodes uses plain ASCII over LoRa. There are three packet types.

---

## Radio parameters

All nodes use the same settings. Mixing parameters breaks everything.

| Parameter | Value |
|-----------|-------|
| Frequency | 912.0 MHz |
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
H:<src>
```

Broadcast once every 10 seconds. Not forwarded — one hop only.

Purpose: announce yourself to direct neighbors. Every node that hears a HELLO adds the sender to its neighbor table with the measured RSSI and SNR.

Example:
```
H:2
```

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

---

## Routing algorithm

Routing is distance-vector (Bellman-Ford). Fewer hops wins. When hop counts tie, the route with better link RSSI wins by a margin of 4 dBm — so a slightly longer path with a much stronger signal won't displace a shorter one unless the RSSI difference is meaningful.

The route table stores: destination → (next_hop, hop_count, link_rssi, last_seen).

Routes expire after 90 seconds with no update. Neighbors expire after 120 seconds with no HELLO. There's no explicit route-error packet, so a dead node takes up to 90 seconds to disappear from the table.

---

## Forwarding

### Unicast

When `dst ≠ 0` and `next_hop ≠ 0`, only the node matching `next_hop` forwards the packet. It looks up its own route table to find the next hop toward `dst`, substitutes that as the new `next_hop`, and re-transmits.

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

The queue holds up to 16 packets. Each packet is retried every 3 seconds. If a route to the destination is installed (from a fresh ROUTE_AD), queued packets for that destination are flushed immediately without waiting for the next retry. Packets older than 600 seconds are dropped.

Control-loop payloads (servo commands, motion commands) are not queued — sending a stale servo command after a 10-minute delay would be dangerous. Only informational and diagnostic traffic goes into the DTN queue.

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
MESH_NB:<node>|<rssi>|<snr>                      one neighbor entry
MESH_ERR:LORA_FAIL                               radio error
MESH_ERR:NO_ROUTE:<dst>                          no route to destination
```

BLE MTU is 100 bytes. Payloads over ~90 bytes will be truncated silently.

---

## Timing summary

| Event | Interval |
|-------|----------|
| HELLO broadcast | Every 10 s |
| ROUTE_AD broadcast | Every 30 s |
| Neighbor table expiry | 120 s since last HELLO |
| Route table expiry | 90 s since last ROUTE_AD |
| DTN retry interval | 3 s |
| DTN max hold time | 600 s |
| Flood relay jitter | 50–200 ms random |

---

## Known limitations

- No delivery acknowledgement. Use `PARROT` or `PING` for round-trip testing.
- Message IDs are 8-bit and wrap at 255. The deduplication cache (60 entries) limits false-positive drops in dense networks.
- Dead nodes take up to 90 seconds to leave the route table. There's no route-error packet.
- Mesh diameter is capped at 5 relay hops (`ROUTE_TTL` in `mesh_core.py`). Change it if you need more.
- Single channel, no frequency hopping.
