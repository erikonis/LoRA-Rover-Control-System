# LoRa Distance-Vector Mesh Network

**COMP 4531 — IoT and Smart Sensing | HKUST**

**Group Number:** [GROUP NUMBER]

| Name | Student ID |
|------|-----------|
| Enzo CURCI | [removed] |
| Erikas KADISA | [removed] |

---

## 1. Problem Definition

Most wireless protocols pick one of two things: range or infrastructure. Wi-Fi and Bluetooth give you a responsive link, but the range caps out around 50-100 metres and you need an access point. LoRa stretches that to hundreds of metres at milliwatt power levels, but out of the box it's point-to-point. If you want to send a command to something you can't directly reach, you're stuck.

The specific scenario we cared about: a human operator in one room wants to send a servo command to a robot node in another room, separated by walls and other equipment that block direct radio contact. The operator has a laptop. The operator should not need to install anything, configure anything, or understand RF at all.

This project builds a self-healing multi-hop LoRa mesh network that solves exactly that problem:

- Intermediate nodes relay packets automatically. Source and destination don't need line-of-sight to each other.
- The network discovers its own topology and builds routing tables without any manual configuration.
- If a node goes offline and a packet arrives with no route, the network holds the packet and delivers it as soon as connectivity returns.
- The entire control interface is a browser page that opens from a local file. No server, no app, no Python environment needed.

The concrete demonstration: the operator clicks a waypoint in a browser map. A `SERVO:90` command travels over two LoRa hops to a robot node, the servo rotates to 90 degrees, and the robot sends back `ACK:SERVO:90.0` to confirm. End to end, under a second on a two-hop path at SF7.

The same infrastructure carries arbitrary text messages, telemetry, and diagnostic traffic, so it functions as a general command-and-telemetry backbone for any node with a LoRa radio.

---

## 2. System Design

### 2.1 Hardware

Three board types cover three roles in the network.

| Role | Board | Radio module | Extra hardware |
|------|-------|-------------|----------------|
| Controller / BLE gateway | Seeed XIAO nRF52840 Sense | Wio-SX1262 | None |
| LoRa relay | Seeed XIAO ESP32-S3 | Wio-SX1262 | None |
| Endpoint / robot | Seeed XIAO ESP32-S3 | Wio-SX1262 | MG90S servo |

The nRF52840 handles BLE. It's the only board in the kit that has a BLE radio usable from CircuitPython, so it sits at the boundary between the browser and the LoRa mesh. All ESP32-S3 nodes are pure LoRa participants. One of them has a servo attached and acts as the robot.

All nodes share the same radio parameters:

| Parameter | Value | Why |
|-----------|-------|-----|
| Frequency | 912.0 MHz | ISM band; group 13 offset from 900 MHz base |
| Bandwidth | 125 kHz | Balanced range vs. data rate |
| Spreading Factor | SF7 | 7-8 ms airtime per packet; keeps latency reasonable |
| Coding Rate | 4/5 | Minimal redundancy for maximum throughput |
| TX power | 22 dBm | SX1262 maximum |
| TTL default | 6 | Six relay hops before drop |

SF7 gives a usable sensitivity around -123 dBm and an airtime of roughly 7-8 ms per packet. That's fast enough to run the main loop at 100+ Hz without the radio becoming a bottleneck.

**Pin assignments:**

| Signal | ESP32-S3 | nRF52840 |
|--------|----------|----------|
| SCK | D8 | D8 |
| MISO | D9 | D9 |
| MOSI | D10 | D10 |
| RST | D1 | D2 |
| NSS | GPIO41 | D4 |
| BUSY | GPIO40 | D3 |
| DIO1 | GPIO39 | D1 |
| RF_SW | GPIO38 | D5 |
| Servo PWM | D7 (endpoint only) | - |

### 2.2 System Architecture

The full system spans browser, BLE, and LoRa:

```mermaid
graph TD
    Browser["Browser Dashboard\n(file:// in Chrome)"]
    nRF["nRF52840\nController Node (C)"]
    R1["ESP32-S3\nRelay Node (R)"]
    R2["ESP32-S3\nRelay Node (R)"]
    E["ESP32-S3\nEndpoint Node (E)\n+ MG90S Servo"]

    Browser <-->|"Web BLE\nGATT (cmd_rx / data_tx)"| nRF
    nRF <-->|"LoRa 912 MHz\nSF7 / 125 kHz"| R1
    R1 <-->|LoRa| R2
    R2 <-->|LoRa| E
    nRF <-->|LoRa| R2
```

The browser talks to the nRF52840 over Web Bluetooth. The nRF52840 is both a BLE GATT server and a full LoRa mesh node. Relay nodes have no BLE at all; they only care about LoRa. The endpoint node runs the same mesh stack as a relay but adds a servo driver.

### 2.3 Firmware Architecture

The firmware uses a layered design. Each layer has one job:

```mermaid
graph TD
    EP["software/endpoints/\nRole behavior: controller, relay, endpoint"]
    NW["software/network/\nMeshNetwork, RouteTable, NeighborTable,\nDedupCache, DtnQueue, RadioAdapter,\nTopologyTracker"]
    PR["software/protocol/\nPacketCodec — encode/decode H, R, D, T, O"]
    HW["hardware/\nBoard pins, SX1262 init, BLE helpers,\nRF switch, serial input"]
    GW["software/gateway/\nBleGateway — GATT server for controller"]

    EP --> NW
    GW --> NW
    NW --> PR
    NW --> HW
    PR --> HW
```

At deploy time, all layers collapse into a single `mesh_core.py` file on CIRCUITPY. CircuitPython cannot import from subdirectories on the flash drive, so the clean layer separation exists only during development and gets bundled before flashing. The dashboard handles this bundling step automatically.

**Node roles:**

| Role code | Who | What it does |
|-----------|-----|-------------|
| C | nRF52840 controller | Accepts external BLE/serial commands; originates mesh traffic |
| R | ESP32-S3 relay | Forwards packets; never originates application traffic |
| E | ESP32-S3 endpoint | Same as relay, plus capability handlers (servo, CAPS?, debug) |
| observer | Any node | Receives and logs mesh state; does not forward or originate |

Only the controller accepts commands from outside the mesh. Relay and endpoint nodes participate in protocol management (HELLO, ROUTE_AD, topology) but don't process application commands unless addressed directly as an endpoint.

### 2.4 Protocol

Five packet types travel over LoRa, all ASCII UTF-8:

```
H:<src>:<role>:<sf>
R:<orig>:<fwd>:<mid>:<hops>
D:<src>:<dst>:<next_hop>:<mid>:<ttl>:<payload>
T:<src>:<seq>:<n1,rssi1,snr1>;<n2,rssi2,snr2>;...    [inside D payload]
O:<src>:<dst>:<seq>:<dest1,hops1>;<dest2,hops2>;...   [inside D payload]
```

WELCOME and ACK messages also travel as D payload strings.

**HELLO** goes out every 10 seconds and never gets relayed past one hop. It tells direct neighbors you exist, what role you are, and what SF you're on. Neighbor entries expire after 120 seconds of silence.

**ROUTE_AD** floods every 30 seconds, propagating up to five relay hops with 20-120 ms random jitter per hop to reduce collision probability. Each receiving node runs Bellman-Ford on arrival and re-broadcasts with incremented hop count if TTL allows. Route entries expire after 90 seconds.

**DATA** is the workhorse packet. It carries both application payloads and the T:/O: sub-protocols. Forwarding mode depends on the destination field:

- Unicast (dst != 0, next_hop != 0): only the node whose ID matches next_hop relays the packet. It looks up its own route table to find the next step toward dst.
- Flood (dst == 0 or next_hop == 0): every node that receives the packet decides independently whether to relay based on a probability that depends on received RSSI.

**Topology reports (T:)** travel as D payloads addressed to broadcast. Each node sends a snapshot of its current neighbor table (node ID, RSSI, SNR per neighbor). The controller aggregates incoming T: reports into a full graph of the network, including links it cannot directly observe. This is what makes the dashboard topology view show the full mesh, not just what the gateway can hear.

**Orientation (O:)** travels as a unicast D payload. When a node sees a new neighbor via HELLO, it sends that neighbor its full route table immediately. A freshly booted node that can hear one peer gets the entire known topology in a single exchange, which cuts convergence from 30 seconds down to a few seconds in practice.

**WELCOME** is a short string payload sent alongside O:. It carries the sender's role code so role information propagates through the network even before a node's own HELLO reaches the controller.

The packet flow for a two-hop command looks like this:

```mermaid
sequenceDiagram
    participant B as Browser
    participant C as Controller (N1)
    participant R as Relay (N2)
    participant E as Endpoint (N3)

    B->>C: BLE WRITE cmd_rx "SEND_NODE:3:SERVO:90"
    C->>R: LoRa D:1:3:2:mid:6:SERVO:90
    R->>E: LoRa D:1:3:3:mid:5:SERVO:90
    E-->>R: LoRa D:3:1:2:mid:6:ACK:SERVO:90.0
    R-->>C: LoRa D:3:1:1:mid:5:ACK:SERVO:90.0
    C-->>B: BLE NOTIFY data_tx "MESH_RX:3|1|mid|5|rssi|snr|ACK:SERVO:90.0"
```

### 2.5 Routing

Routing uses Bellman-Ford with two tiebreakers:

```mermaid
flowchart TD
    A["ROUTE_AD received\norig=N_o, fwd=N_f, hops=h, rssi=r"] --> B{{"route to N_o\nalready known?"}}
    B -- No --> C["Install route\nnext_hop=N_f, total=h+1, rssi=r"]
    B -- Yes --> D{{"new total hops\n< existing hops?"}}
    D -- Yes --> C
    D -- No --> E{{"same hops AND\nrssi >= existing + 4 dB?"}}
    E -- Yes --> C
    E -- No --> F["Check if same next_hop\n→ refresh timestamp only"]
    C --> G["Wake DTN queue\nfor N_o"]
    C --> H["Notify dashboard\nMESH_ROUTE:..."]
    F --> I["Discard update"]
```

The 4 dB RSSI margin on equal-hop routes prevents flapping. Without it, a node at -71 dBm and another at -69 dBm would cause the route to flip back and forth every 30 seconds whenever their route ads arrived in slightly different order.

Passive route learning adds a second information source: when a node overhears a unicast DATA packet it isn't supposed to forward, it can still infer that the packet's source is reachable through the packet's next_hop field with roughly (TTL_DEFAULT - ttl + 1) hops. This fills in routing information faster than waiting for ROUTE_AD cycles.

### 2.6 Adaptive Beaconing

The network adjusts how often it sends HELLO and ROUTE_AD based on how stable the topology looks:

| Mode | HELLO | ROUTE_AD | Topology report | Entered when |
|------|-------|----------|-----------------|-------------|
| BOOT | 5 s | 5 s | 120 s max | First 60 s of operation |
| ACTIVE | 10 s | 10 s | 120 s max | Topology change detected |
| NORMAL | 10 s | 30 s | 300 s max | 4 consecutive stable checks |
| QUIET | 30 s | 60 s | 600 s max | Further stable periods |

The mode check runs every 10 seconds. "Stable" means the neighbor set hasn't changed and no RSSI value has shifted more than 6 dB. Any change kicks the mode back to ACTIVE. A node that loses all its neighbors also goes to ACTIVE regardless.

Topology reports are event-driven within these intervals. A report goes out immediately when the neighbor set changes, with a small random delay to avoid all nodes broadcasting at the same moment. If nothing changes, the report still goes out at the maximum interval as a fallback.

### 2.7 DTN Store-and-Forward

When a unicast packet arrives and there's no route to the destination, the network has two choices: drop the packet or hold it and try again later. For most traffic, holding it is the right call.

| Parameter | Value |
|-----------|-------|
| Queue capacity | 16 packets (FIFO eviction) |
| Max hold time | 30 seconds |
| Retry interval | 3 seconds |
| Route-triggered wake | Immediate, on new route install |

When a new route appears, queued packets for that destination get their `next_try` timestamp set to now. So delivery happens on the very next tick, not after another full retry interval.

**Safety policy for control payloads.** Servo commands, motion commands, and endpoint instructions are not queued. If there's no route when a control command arrives, it's dropped:

```
CONTROL_PREFIXES = ("SERVO:", "CMD:", "ENDPOINT:", "PING",
                    "FORWARD", "BACKWARD", "FWD:", "BACK:",
                    "LEFT", "RIGHT", "STOP", "HEADING:", "SPEED:",
                    "H:", "V:", "F", "B", "L", "R", "S")
```

A servo command that was sent 30 seconds ago should not execute now just because a route finally appeared. The original intent was time-sensitive and holding it would create unexpected behavior. Only informational messages, text, and telemetry get the DTN treatment.

### 2.8 BLE Interface

The nRF52840 runs a GATT server with a vendor service UUID derived from the group ID:

```
Service: 13172b58-{gid_hex}40-4150-b42d-22f30b0a0499
cmd_rx:  13172b58-{gid_hex}41-4150-b42d-22f30b0a0499  [WRITE, WRITE_NO_RESPONSE]
data_tx: 13172b58-{gid_hex}42-4150-b42d-22f30b0a0499  [READ, NOTIFY]
```

Two separate characteristics keep writes and notifications from colliding. The `cmd_rx` characteristic carries commands from the browser; `data_tx` carries mesh events back. The MTU is capped at 100 bytes, which is a real constraint: any notification longer than that gets silently truncated.

The dashboard sends a null byte to `cmd_rx` every 15 seconds. The firmware strips null bytes before processing, so this does nothing to the mesh, but it keeps the GATT connection alive. Some browser implementations disconnect idle GATT connections after 30-60 seconds without activity.

**Commands the controller accepts:**

| Command | Effect |
|---------|--------|
| `SEND_MESH:<text>` | Broadcast DATA to all nodes |
| `SEND_NODE:<dst>:<text>` | Unicast DATA to node dst |
| `PARROT:<text>` | Mesh broadcast; endpoints reply `PONG:<n>:<text>` |
| `ROUTES` | Controller dumps its route table as MESH_ROUTE notifications |
| `NEIGHBORS` | Controller dumps its neighbor table as MESH_NB notifications |

**Notifications the browser receives:**

| Notification | Content |
|-------------|---------|
| `MESH_INFO:NODE_ID:<n>` | Controller's own ID, sent on BLE connect |
| `MESH_PING:<n>` | Heartbeat every 5 s |
| `MESH_RX:<src>\|<dst>\|<mid>\|<ttl>\|<rssi>\|<snr>\|<payload>` | Received DATA |
| `MESH_TX:<src>\|<dst>\|<nh>\|<mid>\|<ttl>\|<payload>` | Transmitted DATA |
| `MESH_ROUTE:<dest>\|<next_hop>\|<hops>` | Route table entry |
| `MESH_NB:<node>\|<rssi>\|<snr>\|<role>` | Neighbor entry |
| `MESH_TOPOLOGY:<a,b,rssi,snr>;...` | Full edge list from T: aggregation |
| `MESH_NODE_ADD:<id>` | New node seen in topology reports |
| `MESH_NODE_REMOVE:<id>` | Node expired from topology |
| `MESH_DROP:BROADCAST_CONTROL:<src>:<mid>` | Unsafe broadcast dropped |
| `MESH_ERR:NO_ROUTE:<dst>` | No route, packet dropped |
| `MESH_ERR:LORA_FAIL` | Radio TX error |

### 2.9 Dashboard

The dashboard is a browser application that runs from a local HTML file, no server required. Four tabs:

```
┌──────────┬──────────┬──────────┬──────────┐
│  connect │   mesh   │  serial  │  control │
└──────────┴──────────┴──────────┴──────────┘
```

**connect tab:** BLE pair dialog, animated status dot (grey=disconnected, green=connected, yellow=reconnecting), automatic reconnect with exponential backoff (1 s, 2 s, 5 s, 10 s, 15 s). Firmware flash panel reads the group ID and node ID, picks the right CIRCUITPY drive using the File System Access API, and writes `mesh_core.py` plus `sx1262.py` directly to the device. Drive handles persist in IndexedDB across browser sessions.

**mesh tab:** D3 v7 force-directed topology graph. The gateway node is pinned at the center. Other nodes orbit based on hop count. Node colors reflect role: blue for controller, green for relay, red for endpoint. Link color and force-simulation link distance both use a combined RSSI + SNR quality score, not just RSSI alone. Stale nodes fade from solid to dashed at 12 seconds and disappear at 2.5 minutes. Links fade out at 30 seconds. Animated particles travel along links on TX/RX events. The sidebar lists all known nodes with RSSI, hop count, role, and last-seen age.

The topology comes from two parallel sources. Direct BLE notifications (MESH_NB, MESH_ROUTE) show the links the controller can see directly. T: topology reports from every mesh node, aggregated by `TopologyTracker`, add the links between relay nodes that the controller cannot hear directly. Both feed the same D3 graph.

**serial tab:** Web Serial connection to any ESP32 relay. Per-node conversation panes update as serial lines arrive. The raw log captures everything. Lines matching the mesh notification format feed into the topology graph in parallel with BLE, so the map stays live even when BLE disconnects.

**control tab:** Waypoint planner for the robot node. Grid map with compass rose showing current bearing. Click anywhere to add a waypoint. Drag to reorder the queue. The tab sends `FWD:` and `HEADING:` commands to the selected endpoint node, waits for an ACK before advancing, and reverts the simulated rover position if a route fails. The full command-ACK-advance loop is visible in the control log.

---

## 3. Engineering Execution

### 3.1 Custom SX1262 Driver

The `sx1262.py` driver was written from scratch against the Semtech SX1262 datasheet. No existing CircuitPython SX1262 library supported all the hardware features the mesh needed.

| Feature | What it does | Why it matters |
|---------|-------------|----------------|
| `recv_start()` / `recv_poll()` | Non-blocking async RX | Main loop runs at full speed; no blocking `recv(timeout=...)` calls |
| `send_lbt()` | Listen-Before-Talk via hardware CAD | Checks for channel activity before transmitting; backs off with exponential delay |
| `cad()` | Hardware Channel Activity Detection | ~0.7 ms per check at SF7/125 kHz; used by LBT and boot SF scan |
| TX-done IRQ poll | Poll IRQ register instead of fixed sleep | Returns as soon as TX completes; no wasted time on short packets |
| `getRSSIInst()` | Instantaneous channel RSSI | Read ambient noise floor without receiving a packet |
| CRC / header error detection | Monitor HEADER_ERR and CRC_ERR in IRQ mask | Silent corruption caught at the driver level |
| RF switch management | `_tx_mode()` / `_rx_mode()` called inside `send()` and `recv_start()` | Firmware never touches the switch; impossible to forget |
| LDRO auto-configuration | Compute Low Data Rate Optimization from SF and BW | Transparent to all callers; correct behavior without manual flag |
| TCXO / crystal support | `tcxoVoltage` parameter | nRF52840 uses 0 V (crystal); ESP32-S3 uses 1.8 V (TCXO) |

The non-blocking RX is the most important feature for mesh performance. A standard blocking `recv(timeout_ms=100)` call would freeze the main loop for 100 ms per iteration, making 10 Hz the ceiling for the event loop. With `recv_poll()`, the loop runs as fast as the radio can service interrupts, which gives 300+ Hz event loop speeds and sub-millisecond RX latency after a packet lands.

The driver is isolated behind the hardware layer and `RadioAdapter`. Protocol and endpoint code never import `sx1262.py` directly, which means it can be replaced or updated without touching any other layer.

### 3.2 Layered Firmware

The firmware separates concerns into five layers:

**`hardware/`** — two concrete classes (`ESP32SX1262Hardware`, `NRF52840SX1262Hardware`) that inherit from `HardwarePlatform`. Each knows its own pin layout, TCXO voltage, and LED wiring. `setup_lora()` is shared: it initializes SPI, instantiates `SX1262`, calls `begin()`, and starts async RX. The `RadioAdapter` class in `software/network/` sits between the network layer and the raw radio object, handling TX errors and RX recovery so the network layer never calls radio methods directly.

**`software/protocol/`** — `PacketCodec` with encode and decode for H, R, D, T, and O. All packet classes use `__slots__` to minimize memory allocation. Decode is exception-safe: a malformed packet logs an error and returns None rather than crashing the loop.

**`software/network/`** — `NeighborTable`, `RouteTable`, `DedupCache`, `DtnQueue`, `MeshNetwork`, `TopologyTracker`. This is the core. `MeshNetwork.tick()` handles the periodic duties (HELLO, ROUTE_AD, topology reports, expiry, DTN retry). `MeshNetwork.poll_radio()` handles incoming packets. The two functions are called in alternation from the main loop.

**`software/endpoints/`** — `BaseEndpoint`, `ControllerEndpoint`, `GadgetEndpoint`, `RelayEndpoint`. The endpoint gets injected into `MeshNetwork` at startup. When a DATA packet is delivered to this node, `MeshNetwork._on_data()` calls `endpoint.on_data(packet, mesh)`. The endpoint handles the payload and can call back into `mesh.send_data()` for replies.

**`software/gateway/`** — `BleGateway` wraps `adafruit_ble` and the GATT service/characteristic setup. The controller's `event_sink.notify(msg)` path routes through `BleGateway.notify()`, which encodes and writes to `data_tx`. Commands arrive via `BleGateway.read_command()` in the main loop.

The flat `mesh_core.py` file is a verbatim concatenation of all layers in dependency order, with import statements removed and replaced by direct class references. The dashboard's firmware flash panel writes this file to CIRCUITPY.

### 3.3 Routing Implementation

The `RouteTable` update logic implements Bellman-Ford:

```python
def update(self, dest, next_hop, advertised_hops, link_rssi=None, now_s=0.0):
    total_hops = int(advertised_hops) + 1
    rssi = int(link_rssi) if link_rssi is not None else -999
    cur = self._items.get(dest)
    improved = False
    if cur is None:
        improved = True
    elif total_hops < cur["hops"] - self.switch_margin:
        improved = True
    elif total_hops == cur["hops"] and rssi >= cur["link_rssi"] + self.rssi_margin_db:
        improved = True
    if improved:
        self._items[dest] = {"next_hop": next_hop, "hops": total_hops,
                             "link_rssi": rssi, "seen": float(now_s)}
        return True
    if cur is not None and cur["next_hop"] == next_hop:
        cur["seen"] = float(now_s)
        cur["link_rssi"] = rssi
    return False
```

When a route improves (returns True), `MeshNetwork._on_route()` calls `self.dtn.wake(pkt.orig, now)`, which sets the `next_try` timestamp to now for all queued packets to that destination. They'll be flushed on the very next `tick()` call.

The `TopologyTracker` extends routing beyond what the controller can directly hear. It maintains a graph of `{node_id: {neighbor_id: (rssi, snr)}}` built from T: topology reports. When `MeshNetwork._next_hop_for(dst)` finds no entry in the route table and the destination isn't a direct neighbor, it falls back to BFS on `TopologyTracker.edges()` to find a first hop. This is topology-assisted routing: the controller can send packets to nodes it's never heard from directly, as long as the topology graph has a path.

### 3.4 Node Firmware

All three node types run the same `mesh_core.py` with different `ROLE` constants.

**Controller (ROLE="C", nRF52840):**

The main loop runs `mesh.tick()` and `mesh.poll_radio()` on each iteration, plus `ble_gateway.read_command()` to pick up BLE input. Commands parse into mesh calls:

| BLE command | Mesh action |
|-------------|-------------|
| `SEND_MESH:<text>` | `mesh.send_data(0, text)` — flood |
| `SEND_NODE:<dst>:<text>` | `mesh.send_data(dst, text)` — unicast |
| `PARROT:<text>` | Broadcast; endpoints echo back PONG |
| `ROUTES` | Dump route table as MESH_ROUTE notifications |
| `NEIGHBORS` | Dump neighbor table as MESH_NB notifications |

Mesh events flow back the other direction: `MeshNetwork.notify(msg)` calls `BleGateway.notify(msg)`, which writes to the `data_tx` characteristic. The browser receives it as a GATT notification within a few milliseconds.

**Relay (ROLE="R", ESP32-S3):**

No BLE, no endpoint handler. The loop runs `mesh.tick()` and `mesh.poll_radio()` at full speed. On a received broadcast DATA packet, the relay decides whether to re-broadcast based on received RSSI:

| RSSI range | Relay probability | Rationale |
|-----------|------------------|-----------|
| > -60 dBm | 40% | Strong signal: many nodes heard it, redundant relay |
| -60 to -75 dBm | 65% | Medium signal |
| -75 to -90 dBm | 85% | Weak signal: relay more aggressively |
| < -90 dBm | 97% | Very weak: critical to relay |

Topology reports (T: payload) always forward regardless of this probability, since missing one would stale the controller's topology view.

**Endpoint (ROLE="E", ESP32-S3 + MG90S):**

Runs the `GadgetEndpoint` handler, which processes addressed DATA packets:

| Payload | Response | Action |
|---------|----------|--------|
| `SERVO:<angle>` | `ACK:SERVO:<angle>` | PWM servo to angle |
| `PING` | `ACK:PING:<node_id>` | Round-trip test |
| `CAPS?` | `CAPS:<node_id>:<cap_list>` | Report capabilities |
| `ENDPOINT:DEBUG:ON` | `ACK:DEBUG:ON:<target>` | Start periodic telemetry pings |
| `ENDPOINT:DEBUG:OFF` | `ACK:DEBUG:OFF` | Stop telemetry |
| Unsupported `CMD:` or `ENDPOINT:` | `ERROR:ENDPOINT:UNSUPPORTED` | Explicit error |

The servo driver supports two hardware types:

| Type | Class | Interface | For which servo |
|------|-------|-----------|----------------|
| PWM | `PwmServoActuator` | Single GPIO, 50 Hz, 500-2500 us | MG90S and most hobby servos |
| Bus | `BusServoActuator` | UART (TX=D7, RX=D6), 1 Mbaud | Feetech / SCServo / ST series |

`ENDPOINT_ACTUATOR = "pwm_servo"` selects PWM by default.

### 3.5 Dashboard Implementation

The mesh visualization uses D3 v7 force simulation. Link distance scales with a combined RSSI and SNR quality score:

```
linkScore(rssi, snr):
  rScore = clamp(rssi, -120, -30) + 120   → 0..90
  sScore = clamp(snr, -15, 20) + 15       → 0..35
  return rScore + sScore                   → 0..125

linkDistance(score):
  score > 80  → 40-130 px  (strong link, nodes sit close)
  score > 50  → 130-200 px (medium)
  score ≤ 50  → 200-280 px (weak link, nodes pushed apart)
```

This makes the layout informative: well-connected nodes cluster near the center, marginal links push nodes far apart, giving a spatial sense of link quality at a glance.

Stale and fade logic uses three time constants:

| Threshold | Value | Effect |
|-----------|-------|--------|
| STALE_TIMEOUT_MS | 12 000 ms | Node border turns dashed |
| LINK_FADE_START_MS | 12 000 ms | Link turns dashed |
| LINK_FADE_END_MS | 30 000 ms | Link disappears |
| NODE_FADE_END_MS | 150 000 ms | Node disappears (2.5 min) |

The topology graph maintains two separate data sources: `meshLinks` (built from MESH_NB and MESH_ROUTE BLE notifications) and `meshGraph` (built from MESH_TOPOLOGY edge lists). Both feed the same D3 link selection via `linkByKey`, with the most recent entry winning per edge key.

The firmware flash path reads `mesh_core.py` from a bundled data URL in the HTML file, patches config constants (GROUP_ID, NODE_ID, ROLE, BOARD_PROFILE, CONTROLLER_ID) using regex substitution, and writes the patched bytes to CIRCUITPY via `FileSystemFileHandle.createWritable()`. The user picks the CIRCUITPY drive once; the handle is stored in IndexedDB and reused across sessions.

### 3.6 Verification Results

| Test | Procedure | Result |
|------|-----------|--------|
| BLE connect | Open dashboard, connect, observe status dot | Green dot, MESH_INFO received |
| HELLO propagation | Boot ESP32, watch mesh tab | Node appears within 10 s |
| Route convergence | Two nodes boot cold; time to first valid MESH_ROUTE | ~30 s (first ROUTE_AD cycle) |
| Orientation assist | New node boots while one peer already has routes | Convergence in < 5 s via O: packet |
| Round-trip parrot | Send PARROT from dashboard | PONG returned; latency < 200 ms on 1 hop |
| Multi-hop relay (3 nodes) | N1 sends to N3 through N2 | TTL decrements correctly; duplicates dropped |
| Dedup cache | Send same mid twice | Second copy silently dropped |
| DTN non-control | Send text to offline node; bring node online | Delivered within 3 s of first ROUTE_AD |
| DTN safety (control) | Send SERVO: with no route | Packet dropped; no queuing; confirmed via MESH_ERR:NO_ROUTE |
| Servo actuation | SEND_NODE:3:SERVO:90 | Servo moves; ACK:SERVO:90.0 received |
| Topology reporting | Three-node mesh; observe MESH_TOPOLOGY | All three edges visible in dashboard |
| Adaptive mode | Let network sit stable for 2 minutes | Serial log shows BOOT -> NORMAL -> QUIET |
| RSSI tiebreaker | Equal-hop routes; weak-RSSI route vs strong-RSSI route | Strong RSSI wins; requires 4 dB margin |
| ACK chain (control tab) | Place two waypoints; execute | Advance on ACK; revert on route fail |
| Firmware flash | Flash relay config to ESP32 | Node boots with correct NODE_ID and ROLE |

---

## 4. Innovation and Novelty

| Feature | Why it's different |
|---------|-------------------|
| Custom SX1262 driver | Hardware CAD, LBT, async non-blocking RX. No equivalent CircuitPython LoRa driver has all three. Most use blocking `recv(timeout=...)` which kills loop throughput. |
| Layered firmware architecture | Clean hardware / protocol / network / endpoint separation in development; collapses to a single flat file at flash time to work around CircuitPython's import limitations. |
| Distributed topology aggregation | Each node broadcasts a neighbor snapshot. The controller aggregates a global topology graph including links it has never heard directly. Multi-hop topology visible in dashboard without infrastructure. |
| RSSI-adaptive probabilistic flood | Relay probability is not fixed. It goes up when the received signal is weak (fewer other nodes heard it) and down when strong (many others heard it). Reduces collisions without explicit coordination. |
| DTN safety partition | The DTN queue is disabled for control-class payloads. Stale servo or motion commands don't execute after a long route outage. This distinction is not common in research DTN implementations. |
| Adaptive beaconing modes | Network transitions between four beacon-rate modes based on observed topology stability. Reduces air-time consumption in stable deployments by 3-6x compared to fixed-interval beaconing. |
| Orientation-assisted convergence | When a new node appears, its first neighbor immediately sends it the full route table as an O: packet. Cuts typical convergence time from one ROUTE_AD cycle (30 s) to under 5 s for a node entering an established network. |
| Browser firmware flash | The dashboard patches and writes `mesh_core.py` directly to CIRCUITPY using the File System Access API. No CLI tools, no Python environment, no manual file copy needed. |
| Control tab with ACK-gated chain | The waypoint planner only advances to the next waypoint after receiving a confirmed ACK from the endpoint. On route failure, it reverts the simulated position. The control loop is closed in the browser. |

---

## 5. Limitations

### 5.1 CircuitPython Constraints

CircuitPython was the right choice for fast prototyping on consumer boards, but it imposes real constraints that shaped every design decision and created a ceiling on what the network could do.

**Single-threaded execution with no preemption.** CircuitPython has no threading, no interrupt-driven application callbacks, and no RTOS scheduler. The entire firmware runs as a single cooperative loop. If anything blocks, nothing else runs. This is why the non-blocking `recv_poll()` driver design was non-negotiable: a 100 ms blocking receive call would mean the main loop ran at 10 Hz, making the network visibly sluggish and causing it to miss packets during transmission.

**Garbage collection pauses.** CircuitPython's garbage collector runs synchronously and can pause execution for 10-50 ms. During a GC pause, the radio sits in RX mode and `recv_poll()` doesn't get called. Short packets arriving during a GC pause will be missed. This is not recoverable except by making the network resilient to dropped packets, which the dedup cache and probabilistic relay already handle. But it means the effective packet loss rate is slightly higher than the radio's raw error rate.

**Limited heap.** The ESP32-S3 exposes roughly 200-300 KB of heap to CircuitPython. `mesh_core.py` is about 45 KB of source text; after parsing and object allocation, the runtime footprint sits around 60-80 KB. The DTN queue, dedup caches, neighbor table, and route table consume the rest. This is why the DTN queue is capped at 16 entries and the dedup cache at 60 entries: larger values cause out-of-memory crashes on the ESP32-S3.

**Flat import model.** CircuitPython cannot import from subdirectories on CIRCUITPY. A file at `/CIRCUITPY/software/network/mesh.py` cannot be loaded with `from software.network.mesh import MeshNetwork`. This is why the layered source tree has to be bundled into `mesh_core.py` before flashing. It's a CI-like bundling step that runs in the browser, but it means the deployed code is a monolith even though the source is modular.

**Slow module load.** CircuitPython parses and compiles Python source at import time. On the nRF52840, importing `adafruit_ble` and the GATT service classes takes 2-4 seconds. Boot time for the controller node is noticeably longer than for relay nodes. This is just a UX annoyance during development, but it means iterating on the BLE gateway code requires patience.

**No float hardware acceleration on some paths.** The ESP32-S3 has an FPU, but CircuitPython's float boxing means many operations still go through the interpreter. The RSSI and SNR arithmetic in the routing code is fast enough, but anything that runs in a tight loop (like the mode transition check) was deliberately written to avoid float math where possible.

### 5.2 Protocol Limitations

**No mesh-level delivery acknowledgment.** The only ACK in the system is at the application layer: the `GadgetEndpoint` sends `ACK:SERVO:<angle>` after actuating the servo. There's no protocol-level confirmation that a relay successfully forwarded a packet or that the packet actually arrived. PARROT/PONG round-trips serve as a manual ping, but there's no automatic retransmission at the mesh layer.

**8-bit message ID.** The `mid` field wraps at 256. With a 60-entry dedup cache, a fast-sending node could theoretically exhaust the cache and see false duplicate drops. In practice, the 10-second HELLO interval and 30-second ROUTE_AD interval mean mid rollover is not a real problem at normal traffic rates.

**Routes linger after node failure.** When a node goes offline, its routes stay valid for up to 90 seconds. There's no explicit route-error packet (like RERR in AODV). The network behaves correctly after expiry, but those 90 seconds will see failed unicast deliveries and DTN queuing for non-control payloads.

**BLE MTU truncation.** The `data_tx` characteristic has a 100-byte payload cap. Any GATT notification longer than 100 bytes gets silently truncated at the nRF52840 side. The topology report (`MESH_TOPOLOGY:`) is the most likely victim: a dense four-node network with full RSSI and SNR values can produce a notification of 120-140 bytes. In testing, we verified that the controller sends the notification; we cannot guarantee the browser receives the tail.

**Single frequency, no hopping.** All nodes operate on 912 MHz. Two mesh networks running in the same space on the same group ID will collide. There's no channel hopping, no FHSS, and no interference avoidance beyond LBT.

**No security.** Packets are plaintext ASCII. Any node with a compatible radio and knowledge of the group ID can inject arbitrary commands into the mesh, including `SERVO:` commands. For a classroom demo this is acceptable; for any real deployment it would need encryption and authentication.

**All-ASCII encoding.** Using text over LoRa is convenient for debugging, but inefficient. A `D:1:3:2:042:6:SERVO:90` packet is 23 bytes. A binary encoding of the same packet would be around 8 bytes, which at SF7 would cut airtime from ~7 ms to ~4 ms. The ASCII format also limits payloads that contain pipe characters or colons.

### 5.3 What We Were Too Optimistic About

**Adaptive spreading factor.** The adaptive SF code is fully written: CAD-based boot scan, SNR-triggered escalation from SF7 to SF12, hysteresis-guarded de-escalation, over-the-air SF broadcast to synchronize the network. It's all in `mesh_core.py`. But it's frozen behind `SF_AUTO_ENABLED = False` and will stay that way. The lab environment was small enough that SF7 reached everything with strong signal. There was no realistic scenario to test SF escalation without engineering a deliberate signal attenuation setup. Shipping untested adaptive SF code and hoping it works correctly in production would have been a mistake. The code is there for the next iteration.

**Bus servo hardware.** The `BusServoActuator` class implements the Feetech / SCServo UART protocol and passes basic logic tests. But we couldn't actually use it. The Seeed Bus Servo Driver Board routes the servo DATA line through its own driver IC rather than connecting it directly to a XIAO GPIO pin, and the MG90S is a PWM servo anyway, not a bus servo. The hardware didn't match the code. PWM servo mode works correctly; bus servo mode exists as a capability with no verified hardware path.

**Five-hop network.** The protocol supports up to five relay hops (ROUTE_TTL = 5, TTL_DEFAULT = 6). In practice, we only had three nodes during most testing, which means the deepest path tested was two hops. Multi-hop routing works correctly at two hops and the TTL logic is correct by inspection, but a five-hop network introduces latency, relay collision probability, and route convergence complexity that we didn't get to stress test.

**DTN hold time.** The original design used a 600-second DTN hold time, matching common DTN research implementations. Then we realized that holding a servo command for up to ten minutes was dangerous. A node that gets isolated, reconnects, and immediately receives a servo command queued 9 minutes ago would behave unexpectedly and potentially dangerously. We cut the hold time to 30 seconds for non-control payloads and removed DTN for control payloads entirely. The 600-second number was borrowed from literature without thinking through the actuation safety implications.

**Route convergence latency.** We assumed 30-second ROUTE_AD intervals would be fine for interactive control because we had the orientation packet (O:) to accelerate convergence for new nodes. In practice, 30 seconds is a long time to wait if a relay node reboots mid-session. The control tab's ACK chain freezes for up to 30 seconds in that scenario. The orientation packet helps when a node boots cold into an established network, but it doesn't help when an existing relay drops out and a route through it becomes invalid. The 90-second route expiry means the network might take 120 seconds total to reroute around a failed node: 90 seconds to expire the bad route plus one ROUTE_AD cycle to find the new path.

**Broadcast control commands.** Early versions of the protocol allowed broadcast DATA packets with control payloads. The reasoning was simplicity: one command reaches all nodes, the right one responds. But broadcast control is unsafe: any relay that also happens to be an endpoint would execute the command, and there's no way to tell which nodes in the network have servo capability before sending. We moved to addressed-only endpoint commands with the `CAPS?` query to discover capabilities first.

---

## 6. Conclusion

The network works. A browser-based operator can send a servo command, watch it propagate across a two-hop LoRa mesh in the live topology visualization, and see the servo actuate with the ACK returning in under a second. The routing self-organizes, the topology visualization stays current, and the firmware flashes from the same browser tab that controls the network. That's the core demo, and it runs reliably.

But the project also exposed where the design ran up against reality.

CircuitPython was the right choice for iteration speed, but it's not the right choice for production mesh firmware. The GC pauses, the flat import model, and the memory ceiling all push the design into corners. A MicroPython port or a C-based CircuitPython module for the radio driver would remove most of these constraints, at the cost of slower development iteration. The tradeoff was correct for a semester project; it would be the wrong choice for anything that needed to scale.

The protocol has obvious gaps: no delivery ACK, no route-error messages, ASCII encoding, and no security. These are solvable problems with known solutions. Mesh protocols like OLSR and BATMAN have worked through all of them. The distance-vector approach we used was simpler to implement and debug on embedded hardware, but its 90-second route expiry window makes it sluggish to react to node failures compared to link-state protocols.

The adaptive SF and bus servo code represent the honest limit of what a four-person semester project can verify. The code is there, the design is correct, and the next team can pick it up from a working base. Shipping those features as working without field-testing them would have been misleading.

What the project demonstrated concretely: a custom LoRa driver with hardware CAD and non-blocking RX is achievable in CircuitPython and makes a real difference to network throughput. Distributed topology aggregation from T: reports gives the controller a full network view without any central infrastructure. The browser-native firmware flash removes the entire "install a development environment" barrier for deploying to new nodes. And closing the control loop with ACK-gated waypoint chains, including local position revert on failure, is a meaningful step toward a real robot control interface over LoRa.

---

## 7. Individual Contributions

_[To be filled by the group — required at the end of the report per submission guidelines.]_

| Member | Contributions |
|--------|--------------|
| [Member 1] | |
| [Member 2] | |
| [Member 3] | |
| [Member 4] | |
