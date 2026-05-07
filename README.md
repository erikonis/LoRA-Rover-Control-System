# LoRa Mesh Network

A multi-hop LoRa mesh network for wireless control of remote nodes. A browser dashboard connects over BLE to a gateway node, which relays commands across a network of LoRa radios. The endpoint node drives a servo.

```
Browser ── BLE ── nRF52840 (gateway) ── LoRa ── ESP32 relays ── ESP32 + servo
```

All firmware runs CircuitPython. No servers, no cloud, no installation beyond flashing a few files.

---

## Hardware you need

| Qty | Part | Role |
|-----|------|------|
| 1 | Seeed XIAO nRF52840 Sense + Wio-SX1262 LoRa kit | Gateway / controller |
| 1–N | Seeed XIAO ESP32-S3 + Wio-SX1262 LoRa kit | Relay nodes |
| 1 | Seeed XIAO ESP32-S3 + Wio-SX1262 + MG90S servo | Endpoint (servo robot) |

The nRF handles BLE. All boards share the same LoRa parameters: 912.0 MHz, SF7, 125 kHz BW, 22 dBm TX.

---

## Quick start

### 1. Open the dashboard

No install needed. Just open `dashboard/index.html` directly in Chrome or Edge.

> File System API is required to flash firmware. Safari and Firefox don't support it.

Or serve it locally if you hit CORS issues:

```bash
python -m http.server 8000
# then open http://localhost:8000/dashboard/
```

### 2. Flash your nodes

1. Plug in a board over USB. It should mount as `CIRCUITPY`.
2. In the **connect** tab, set your `GROUP_ID` (any number, same on all nodes).
3. Set `NODE_ID` (unique per board, starting from 1).
4. Pick the board type and role:
   - nRF52840 → role `C` (controller/gateway)
   - ESP32 relay → role `R`
   - ESP32 + servo → role `E` (endpoint)
5. Click **Flash** and select the `CIRCUITPY` drive when prompted.
6. The board reboots automatically.

Repeat for each board. The controller is always node 1. Relays and endpoints get IDs 2, 3, 4, etc.

### 3. Connect and send commands

1. Power on all boards.
2. In the dashboard **connect** tab, click **Scan** and pair with your nRF52840.
3. Switch to the **mesh** tab. Nodes appear as they discover each other (takes 10–30 s).
4. Pick a destination node and type a command. Send `CAPS?` first to confirm the endpoint is alive.
5. To move the servo: send `SERVO:90` to the endpoint node (angle in degrees, 0–180).

---

## Repo layout

```
toDevice/
  sx1262.py        Custom SX1262 CircuitPython driver
  mesh_core.py     Full mesh runtime (flashed to every board)
  code.py          Board entrypoint (imports mesh_core, runs main loop)
  software/        Modular source (mesh_core.py is the inlined build)
  hardware/        Board pin definitions

dashboard/         Browser control panel (connect, mesh view, serial)
RobotSim/          Offline rover simulator (no hardware needed)

docs/
  dashboard.md     Dashboard reference
  robotsim.md      RobotSim reference
  protocol.md      Packet format and routing protocol

recycle/           Old code and experiments, kept for reference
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

---

## Firmware files

Three files go onto each `CIRCUITPY` drive. The dashboard patches in the right config when flashing, so you don't edit them manually.

| File | What it does |
|------|-------------|
| `toDevice/code.py` | Board entrypoint |
| `toDevice/mesh_core.py` | Full mesh runtime |
| `toDevice/sx1262.py` | SX1262 radio driver |
