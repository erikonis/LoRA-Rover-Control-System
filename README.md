# LoRa Rover Control System

A multi-hop LoRa mesh network for wireless command and telemetry. A browser dashboard connects over BLE to a gateway node, which relays commands across a network of LoRa radios. The endpoint node forwards commands to a browser-based rover simulator for visualization and testing.

[Project page](https://erikonis.github.io/projects/lora-mesh/) with recorded runs of the simulated network.

```
Browser ── BLE ── nRF52840 (gateway) ── LoRa ── ESP32 relay ── ESP32 endpoint ── Serial ── RobotSim
```

All firmware runs CircuitPython. No servers, no cloud, no installation beyond flashing a few files. Physical actuators are not required — the rover simulation closes the demo loop.

---

## Hardware you need

| Qty | Part | Role |
|-----|------|------|
| 1 | Seeed XIAO nRF52840 Sense + Wio-SX1262 LoRa kit | Gateway / controller |
| 1–N | Seeed XIAO ESP32-S3 + Wio-SX1262 LoRa kit | Relay nodes |
| 1 | Seeed XIAO ESP32-S3 + Wio-SX1262 LoRa kit | Endpoint |

The nRF handles BLE. An ESP32-S3 can also serve as controller over USB serial. All boards share the same LoRa parameters: 912.0 MHz, SF7, 125 kHz BW, 22 dBm TX.

---

## Quick start

### 1. Open the dashboard

Open `dashboard/index.html` directly in Chrome or Edge. No install needed.

> File System API is required to flash firmware. Safari and Firefox don't support it.

Or serve locally if you hit CORS issues:

```bash
python -m http.server 8000
# then open http://localhost:8000/dashboard/
```

### 2. Flash your nodes

1. Plug in a board over USB. It mounts as `CIRCUITPY`.
2. In the **connect** tab, set `GROUP_ID` (any number, same on all nodes).
3. Set `NODE_ID` (unique per board, starting from 1).
4. Pick the board type and role:
   - nRF52840 → role `C` (controller/gateway)
   - ESP32 relay → role `R`
   - ESP32 endpoint → role `E`
5. Click **Flash** and select the `CIRCUITPY` drive when prompted.
6. The board reboots automatically.

Repeat for each board. Controller is always node 1. Relays and endpoints get IDs 2, 3, 4, etc.

### 3. Connect and send commands

1. Power on all boards.
2. In the **connect** tab, click **Scan** and pair with the nRF52840.
3. Switch to the **mesh** tab. Nodes appear as they discover each other (10–30 s).
4. Open the **RobotSim** (`RobotSim/index.html`), connect to the endpoint over Web Serial.
5. Pick a destination node in the mesh tab and send a command:
   - `CAPS?` — ask the endpoint what it supports
   - `PING` — round-trip echo test
   - `FWD:100` or `HEADING:90` — rover movement (sent via the control tab waypoint planner)

The rover simulation renders each command visually, so you can verify end-to-end delivery without physical hardware.

---

## Repo layout

```
toDevice/
  sx1262.py        Custom SX1262 CircuitPython driver
  mesh_core.py     Full mesh runtime (flashed to every board)
  code.py          Board entrypoint (imports mesh_core, runs main loop)
  software/        Modular source (mesh_core.py is the inlined build)
    protocol/      Packet encoding (H/R/D/T/O)
    network/       Routing, forwarding, DTN, neighbor/route tables
    endpoints/     Role behavior (controller, relay, endpoint)
    gateway/       BLE GATT server for browser communication
  hardware/        Board pin definitions and radio setup

dashboard/         Browser control panel (connect, mesh view, serial, control)
RobotSim/          Browser rover simulator (receives commands via Web Serial)
simulation/        Runs the firmware of up to 25 nodes on a computer, with results
tests/             Tests of the firmware without boards

docs/
  dashboard.md     Dashboard reference
  robotsim.md      RobotSim reference
  protocol.md      Packet format and routing protocol
```

---

## Node serial commands

When connected via USB serial (or the dashboard **serial** tab):

```
INFO             print node ID, role, SF, board
NEIGHBORS        list known neighbors with RSSI and SNR
ROUTES           list current route table
<text>           broadcast to all nodes
TO:<id>:<text>   unicast to a specific node
```

---

## Docs

- [Dashboard](docs/dashboard.md)
- [RobotSim](docs/robotsim.md)
- [Protocol and routing](docs/protocol.md)
- [Simulation of larger networks](simulation/README.md)

---

## Firmware files

Three files go onto each `CIRCUITPY` drive. The dashboard patches in the right config when flashing, so you don't edit them manually.

| File | What it does |
|------|-------------|
| `toDevice/code.py` | Board entrypoint |
| `toDevice/mesh_core.py` | Full mesh runtime |
| `toDevice/sx1262.py` | SX1262 radio driver |
