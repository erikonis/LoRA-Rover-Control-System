# COMP4531 LoRa Mesh Network — Project Context

**Course:** COMP4531 IoT and Smart Sensing, HKUST  
**Report due:** 2026-05-11  
**Old codebase:** `../MeshNetwork/` (reference only — this dir is the new version)

---

## What this project is

Multi-hop LoRa mesh network. Browser → BLE → nRF52840 → LoRa → ESP32 relays → ESP32 servo robot. Distance-vector routing. Custom SX1262 driver. Modified browser dashboard.

**Three node roles / firmware versions:**

| Role | Board | File |
|------|-------|------|
| Command transmitter / BLE gateway | nRF52840 Sense + Wio-SX1262 | `code_nrf.py` |
| LoRa relay | ESP32-S3 + Wio-SX1262 | `code_esp32.py` |
| Robot / servo actuator | ESP32-S3 + Wio-SX1262 + MG90S | `code_esp32_servo.py` |

All boards run CircuitPython. `mesh_common.py` and `sx1262.py` are shared across all nodes.

---

## Protocol (distance-vector, 3 packet types)

All ASCII UTF-8 over LoRa.

```
H:<src>                                        HELLO      broadcast, 10 s, 1-hop only
R:<orig>:<fwd>:<mid>:<hops>                    ROUTE_AD   flooded, 30 s, max ROUTE_TTL=5 hops
D:<src>:<dst>:<next_hop>:<mid>:<ttl>:<payload> DATA       unicast or flood
```

**Routing:** Bellman-Ford in `mesh_common.py`. Fewer hops wins; equal hops → better link RSSI wins. Neighbor table expires 120 s. Route table expires 90 s.

**DATA forwarding:**
- Unicast (`dst≠0`, `next_hop≠0`): only matching `next_hop` forwards, looks up own route table.
- Flood (`dst=0` or `next_hop=0`): probabilistic relay — 40% at RSSI>−60 dBm, 65% at >−75, 85% at >−90, 97% below. Random 50–200 ms jitter before relay.

**DTN:** no route → `dtn_enqueue()`. Retries every 3 s. Route-triggered flush: new route install immediately wakes queued packets for that dst. 16-packet queue, 600 s max hold.

---

## Radio parameters (fixed, same all nodes)

| Param | Value |
|-------|-------|
| Frequency | 912.0 MHz |
| BW | 125 kHz |
| SF | 7 (fixed) |
| CR | 4/5 |
| TX power | 22 dBm |
| TTL default | 6 |

---

## Custom SX1262 driver (`sx1262.py`) — written from scratch

Key features over any stock library:
- `recv_start()` / `recv_poll()` — non-blocking async RX (no sleep in main loop)
- `send_lbt()` — Listen-Before-Talk via hardware CAD, exponential backoff
- `cad()` — hardware Channel Activity Detection, ~0.7 ms at SF7/125 kHz
- `getRSSIInst()` — instantaneous channel RSSI without receiving a packet
- TX-done via IRQ polling, not blind sleep
- CRC / header error detection reported in recv tuple
- RF switch toggled internally (no manual toggle in firmware)
- LDRO auto-configured from SF/BW
- Accepts raw microcontroller pins OR DigitalInOut objects

**Constructor:** `SX1262(spi, sck, mosi, miso, nss, dio1, rst, busy, rf_sw=None)`  
**Begin:** `lora.begin(freq, bw, sf, cr, power, tcxoVoltage, useRegulatorLDO, debug)`  
- nRF: `tcxoVoltage=0` (crystal), `useRegulatorLDO=True`  
- ESP32: `tcxoVoltage=1.8` (TCXO), `useRegulatorLDO=True`

---

## Shared library (`mesh_common.py`)

Key exports:
- `SF`, `TTL_DEFAULT`, `ROUTE_TTL`, `NEIGHBOR_EXPIRE`, `ROUTE_EXPIRE`, `HELLO_INTERVAL`, `ROUTE_AD_INTERVAL`, `CACHE_SIZE`
- `encode_hello(src)`, `decode_hello(raw)`
- `encode_route_ad(orig, fwd, mid, hops)`, `decode_route_ad(raw)`
- `encode_data(src, dst, next_hop, mid, ttl, payload)`, `decode_data(raw)`
- `neighbor_update(src, snr, rssi)`, `neighbor_expire()`
- `route_update(orig, fwd, adv_hops, link_rssi=None)` → bool (improved?)
- `route_expire()`, `route_next_hop(dst)`
- `data_seen(src, mid)`, `data_mark(src, mid)`
- `route_seen(orig, mid)`, `route_mark(orig, mid)`
- `dtn_enqueue(src, dst, mid, ttl, payload)`, `dtn_tick(tx_fn)`
- Tables: `neighbor`, `route_table`

---

## BLE interface (nRF52840 only)

Service UUID: `13172b58-{GID_HEX}40-4150-b42d-22f30b0a0499`  
`GID_HEX` = GROUP_ID as two hex digits (group 13 → `0d`)

| Char | UUID suffix | Dir | Use |
|------|-------------|-----|-----|
| `cmd_rx` | `…41…` | Central→Node | WRITE / WRITE_NO_RESPONSE |
| `data_tx` | `…42…` | Node→Central | READ / NOTIFY |

**Commands (browser → nRF):**  
`SEND_MESH:<text>`, `SEND_NODE:<dst>:<text>`, `PARROT:<text>`, `ROUTES`, `NEIGHBORS`

**Notifications (nRF → browser):**  
`MESH_INFO:NODE_ID:<n>`, `MESH_PING:<n>`, `MESH_RX:<src>|<dst>|<mid>|<ttl>|<rssi>|<snr>|<payload>`, `MESH_TX:<src>|<dst>|<nh>|<mid>|<ttl>|<payload>`, `MESH_ROUTE:<dest>|<next_hop>|<hops>`, `MESH_NB:<node>|<rssi>|<snr>`, `MESH_ERR:LORA_FAIL`, `MESH_ERR:NO_ROUTE:<dst>`

---

## Dashboard (COMP4531_Dash-main/)

Browser app, no server — open as `file://` in Chrome. Three tabs:

**connect:** BLE pair, status dot (grey/green/yellow), auto-reconnect (exponential backoff 1→2→5→10→15 s), firmware flash via File System Access API (writes `code.py` + `mesh_common.py` + `sx1262.py` to CIRCUITPY). Drive handles persist in IndexedDB. ESP32 variant selector: standard relay vs servo robot.

**mesh:** D3 v7 force-directed live topology. Gateway pinned center, relays orbit by hop count. RSSI-coloured links (green >−70, orange >−90, red below). Animated packet particles. Node list sidebar with RSSI/hop/last-seen. Broadcast or unicast send to any node. Topology fed from BLE notifications AND parsed Web Serial output simultaneously.

**serial:** Web Serial to any ESP32. Per-node conversation panes + broadcast pane. Raw log. Send: `<text>` → broadcast, `TO:<dst>:<text>` → unicast (serial interface on firmware).

---

## Serial interface (both boards)

```
<text>          → broadcast DATA
TO:<dst>:<text> → unicast DATA to node dst
```

---

## Servo robot (`code_esp32_servo.py`)

MG90S servo on board.D7, 50 Hz PWM, 500–2500 µs, 0–180°.  
Deliver handler: `SERVO:<angle>` → `_servo_angle()`. `SERVO:<pin>:<angle>` also accepted (pin field ignored currently).

---

## Pin assignments

**ESP32-S3 + Wio-SX1262:**
```
SCK=D8, MISO=D9, MOSI=D10, RST=D1
NSS=GPIO41, BUSY=GPIO40, DIO1=GPIO39, RF_SW=GPIO38
```

**nRF52840 + Wio-SX1262:**
```
SPI: D8(SCK), D10(MOSI), D9(MISO)
NSS=D4, DIO1=D1, RST=D2, BUSY=D3, RF_SW=D5
LED_BLUE (active-low)
```

---

## Report / presentation

- Draft report: `../MeshNetwork/REPORT_DRAFT.md`
- Presentation outline: `../MeshNetwork/PRESENTATION_OUTLINE.md`
- Marking: Problem Definition 20%, System Design 20%, Engineering Execution 50%, Innovation 10%
- Max 8 pages PDF. Individual contributions mandatory at end.
- Submit as PDF by 2026-05-11.

---

## Known limitations (from old version, may still apply)

- No delivery ACK — use PARROT/PONG for round-trip test
- 8-bit `mid` wraps at 256 — dedup cache (60 entries) bounds false-positive window
- Routes linger up to 90 s after node failure (no explicit route-error packet)
- BLE MTU 100 bytes — payloads > ~90 bytes silently truncated
- Single frequency 912 MHz — no channel hopping
- Mesh diameter capped at 5 relay hops (change `ROUTE_TTL` in `mesh_common.py`)
