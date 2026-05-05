# Presentation Outline — LoRa Distance-Vector Mesh Network

**COMP 4531 | HKUST | Group [GROUP NUMBER]**

~14 slides. Suggested flow below.

---

## Slide 1 — Title

**LoRa Mesh Network with Distance-Vector Routing**
COMP 4531 | Group [GROUP NUMBER]
[Member names]

Visual: system diagram

```
Browser → BLE → nRF52840 (C) → LoRa → ESP32 (R) → LoRa → ESP32 (E) + servo
```

---

## Slide 2 — Problem

Three choices for wireless control of a remote actuator:

| Option | Range | Infrastructure needed | Works through walls? |
|--------|-------|----------------------|---------------------|
| Bluetooth / Wi-Fi | 50-100 m | Access point required | Poorly |
| Point-to-point LoRa | 500+ m | None | Yes |
| **This project** | **500+ m per hop** | **None** | **Yes, via relay** |

Point-to-point LoRa fails when source and destination can't hear each other directly.

**Answer:** a self-organizing mesh that routes around obstacles and holds packets when links fail.

**Demo:** browser sends `SERVO:90` → two LoRa hops → servo rotates → `ACK:SERVO:90.0` returns in under 1 second.

---

## Slide 3 — Hardware

| Board | Role code | What it does |
|-------|-----------|-------------|
| Seeed XIAO nRF52840 Sense + SX1262 | C | BLE gateway, controller; the only node BLE-capable |
| Seeed XIAO ESP32-S3 + SX1262 | R | Pure LoRa relay; forwards packets |
| Seeed XIAO ESP32-S3 + SX1262 + MG90S | E | Endpoint; runs servo |

All nodes: same firmware (`mesh_core.py`), same radio settings.

Radio: **912 MHz · SF7 · 125 kHz BW · 22 dBm · 7-8 ms airtime**

Photo of boards here.

---

## Slide 4 — Firmware Architecture

```
┌────────────────────────────────────┐
│  endpoints/  role behavior         │
│  C: accept commands  R: forward    │
│  E: servo, CAPS?, ACK             │
├────────────────────────────────────┤
│  network/  MeshNetwork             │
│  RouteTable  NeighborTable         │
│  DtnQueue  TopologyTracker         │
├────────────────────────────────────┤
│  protocol/  PacketCodec            │
│  H · R · D · T · O               │
├────────────────────────────────────┤
│  hardware/  board pins + SX1262    │
│  ESP32SX1262Hardware               │
│  NRF52840SX1262Hardware            │
└────────────────────────────────────┘
           |
    bundled at flash time into
           |
       mesh_core.py
    (CircuitPython can't import
     from subdirectories)
```

Role is one config value. Every node runs the same file.

---

## Slide 5 — Protocol: 5 Packet Types

```
H:<src>:<role>:<sf>                           HELLO — 1 hop, every 10 s
R:<orig>:<fwd>:<mid>:<hops>                   ROUTE_AD — flood, every 30 s
D:<src>:<dst>:<nh>:<mid>:<ttl>:<payload>      DATA — unicast or flood

Inside D payload:
T:<src>:<seq>:<n,rssi,snr>;...                Topology report
O:<src>:<dst>:<seq>:<dest,hops>;...           Orientation (route table share)
```

**Key behaviors:**
- HELLO carries role + SF, populates neighbor table, expires 120 s
- ROUTE_AD floods with 20-120 ms random jitter, Bellman-Ford on receive, 4 dB RSSI tiebreaker
- T: reports aggregated by controller into full network graph
- O: sent immediately to new neighbors, cuts convergence from 30 s to < 5 s
- WELCOME string propagates roles throughout mesh

---

## Slide 6 — Routing Detail

Bellman-Ford update rule:

```
new route wins if:
  total_hops < current_hops
  OR
  total_hops == current_hops AND new_rssi >= current_rssi + 4 dB
```

**4 dB margin** prevents routes from flipping back and forth when two paths are nearly equal.

Additional mechanisms:

| Feature | How |
|---------|-----|
| Passive route learning | Overheard unicast packets update routing state |
| Orientation (O:) | New node gets full route table in one exchange |
| Topology-assisted routing | Controller routes via BFS on aggregated topology graph |
| Route expiry | 90 s after last ROUTE_AD heard; dead neighbor triggers immediate expiry |

---

## Slide 7 — Adaptive Beaconing

Network adapts beacon rate to avoid wasting air-time in stable conditions:

| Mode | HELLO | ROUTE_AD | Topo report | Entered when |
|------|-------|----------|-------------|-------------|
| BOOT | 5 s | 5 s | 120 s | First 60 s |
| ACTIVE | 10 s | 10 s | 120 s | Change detected |
| NORMAL | 10 s | 30 s | 300 s | 4 stable checks |
| QUIET | 30 s | 60 s | 600 s | Further stable |

Topology reports are **event-driven**: fire immediately on neighbor change or RSSI shift > 6 dB. Max interval is a fallback, not the default.

Quiet mode cuts air-time by ~5x vs boot mode. Any neighbor change immediately returns to ACTIVE.

---

## Slide 8 — DTN and Safety Policy

**Store-and-forward:**
- 16-packet queue, 30 s hold, 3 s retry
- New route triggers immediate flush (not waiting for next retry)

**But not for control payloads:**

```python
CONTROL_PREFIXES = ("SERVO:", "CMD:", "ENDPOINT:",
                    "FWD:", "BACK:", "HEADING:", ...)
```

Control commands are **dropped** when there's no route. They are never queued.

Why this matters: a servo command held for 30 seconds and then executed when the robot has moved is dangerous. The operator's intent was immediate. Holding it and delivering it late is worse than dropping it.

Only informational messages, text, and telemetry go through DTN.

---

## Slide 9 — Custom SX1262 Driver

Written from scratch against the Semtech datasheet. Key capabilities no stock CircuitPython driver has:

| Feature | Benefit |
|---------|---------|
| `recv_start()` + `recv_poll()` | Non-blocking RX: main loop runs at 300+ Hz instead of 10 Hz |
| `send_lbt()` via hardware CAD | Listen-before-talk: checks channel before every TX, backs off on collision |
| `cad()` | Hardware Channel Activity Detection in ~0.7 ms at SF7 |
| TX-done IRQ poll | Returns immediately when TX finishes, no fixed sleep |
| CRC/header error detection | Corruption caught at driver level, not silently passed up |
| RF switch managed internally | Impossible to forget to toggle it |
| LDRO auto-computed | Correct modulation settings without manual flag |

Non-blocking RX is the biggest single contributor to network performance. Blocking receive at 100 ms timeout = 10 Hz loop. Non-blocking = radio-limited throughput.

---

## Slide 10 — Dashboard: Topology View

[Screenshot: mesh tab with 3 nodes, RSSI-colored links, role-colored nodes]

**Node colors:** blue = controller (C), green = relay (R), red = endpoint (E)

**Link color and distance:** both use combined RSSI + SNR quality score:
```
score = (rssi + 120) + (snr + 15)   → 0..125
strong (>80): green, nodes sit close
medium (50-80): yellow
weak (<50): red, nodes pushed far apart
```

**Topology sources:**
1. Direct: MESH_NB / MESH_ROUTE from BLE notifications
2. Full graph: MESH_TOPOLOGY from T: report aggregation across all nodes

**Stale / fade:** links go dashed at 12 s, disappear at 30 s. Nodes disappear at 2.5 min. No abrupt removals.

---

## Slide 11 — Dashboard: Flash + Control

[Screenshot: connect tab with firmware flash panel]

Flash from browser:
1. Enter group ID + node ID + role
2. Pick CIRCUITPY drive (once; handle saved to IndexedDB)
3. Dashboard patches config constants into `mesh_core.py` and writes file

No CLI, no Python environment, no manual copy.

[Screenshot: control tab with grid map and waypoints]

Control tab:
- Grid map, compass bearing, rover trail
- Click to add waypoints, drag to reorder
- Sends `FWD:` / `HEADING:` to selected endpoint
- **Waits for ACK before advancing chain**
- Route fail: reverts simulated position, cancels chain

---

## Slide 12 — Results

| Test | Result |
|------|--------|
| BLE connect → heartbeat | ✓ |
| HELLO → node in mesh tab | ✓ within 10 s |
| Route convergence (cold boot) | ✓ ~30 s |
| Orientation-assisted convergence | ✓ < 5 s for joining node |
| Round-trip parrot, 1 hop | ✓ < 200 ms |
| Multi-hop relay, 3 nodes | ✓ TTL correct, dedup works |
| DTN: text queued, delivered | ✓ < 3 s after route appears |
| DTN safety: SERVO: dropped | ✓ no stale actuation |
| Servo actuation + ACK | ✓ ACK:SERVO:90.0 returned |
| T: topology reports | ✓ all three edges in dashboard |
| Adaptive mode BOOT to QUIET | ✓ beacon rate reduces in serial log |
| Control tab ACK chain | ✓ advances on ACK, reverts on fail |
| Firmware flash from browser | ✓ node boots with correct config |

---

## Slide 13 — Limitations (Honest Assessment)

**CircuitPython ceiling:**
- GC pauses (10-50 ms) silently drop incoming packets
- 200-300 KB heap caps queue and cache sizes
- Flat import model forced monolithic `mesh_core.py` deploy
- No threading: single cooperative loop only

**Protocol gaps:**
- No mesh-level delivery ACK (only endpoint-level)
- Routes linger 90 s after node failure (no RERR packet)
- BLE MTU 100 bytes truncates long topology notifications
- Single frequency 912 MHz, no hopping, no security

**What we were too optimistic about:**

| Feature | Status | Why it didn't ship |
|---------|--------|-------------------|
| Adaptive SF (SF7-SF12) | Code frozen | Lab too small to test transitions; untested code would be dangerous |
| Bus servo | Code written, no hardware path | MG90S is PWM; Seeed Bus Servo Board doesn't connect DATA pin to XIAO GPIO |
| 5-hop network | Only 3 nodes tested | 2-hop max in practice |
| 600 s DTN hold | Cut to 30 s | Stale servo command executing 10 min late is a safety problem |
| Broadcast control | Removed | Any relay-endpoint would execute the command; unsafe |

---

## Slide 14 — Conclusion

**What works:**
- Self-organizing multi-hop LoRa mesh, no manual configuration
- Full topology visible in browser including links the gateway never hears directly
- Servo actuation with ACK from browser, end-to-end under 1 second
- Firmware flashes from the same browser tab that operates the network
- DTN for informational traffic; hard drop for control traffic that must not execute late

**What the project revealed:**
- CircuitPython is good for fast iteration, wrong for production mesh firmware. GC pauses, no threading, flat imports. MicroPython or a C extension would remove the ceiling.
- Distance-vector routing's 90-second expiry window makes failure recovery slow. A link-state protocol (OLSR-style) would converge faster.
- Adaptive SF and bus servo are correct designs that need field testing before enabling. The frozen code is the honest engineering call.

**Next steps:** async radio driver in C extension, protocol-level ACK with retransmission, binary packet encoding, SF7-only → adaptive SF validation, security layer.

---

_Notes: replace screenshots with actual captures before presenting. Fill group number, names, and individual contributions._
