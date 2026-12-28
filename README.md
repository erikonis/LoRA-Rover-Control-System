# LoRa Rover Control System

[![Tests](https://github.com/erikonis/LoRA-Rover-Control-System/actions/workflows/tests.yml/badge.svg)](https://github.com/erikonis/LoRA-Rover-Control-System/actions/workflows/tests.yml)

A multi-hop LoRa mesh network for wireless command and telemetry. A browser dashboard connects over BLE to a gateway node, which relays commands across a network of LoRa radios. The endpoint node forwards commands to a browser-based rover simulator for visualization and testing.

[Project page](https://erikonis.github.io/projects/lora-mesh/) with recorded runs of the simulated network.

![Mesh tab of the dashboard with a controller, four relays, an endpoint and a message log](docs/dashboard.webp)

*The dashboard with the network of its [demo](https://erikonis.github.io/LoRA-Rover-Control-System/dashboard/#demo), which runs the firmware of six nodes in the browser.*

```
Browser ── BLE ── nRF52840 (gateway) ── LoRa ── ESP32 relay ── ESP32 endpoint ── Serial ── RobotSim
```

All firmware runs CircuitPython. No servers, no cloud, no installation beyond flashing a few files. Physical actuators are not required, because the rover is simulated in the browser.

---

## Hardware you need

| Qty | Part | Role |
|-----|------|------|
| 1 | Seeed XIAO nRF52840 Sense + Wio-SX1262 LoRa kit | Gateway / controller |
| 1 to N | Seeed XIAO ESP32-S3 + Wio-SX1262 LoRa kit | Relay nodes |
| 1 | Seeed XIAO ESP32-S3 + Wio-SX1262 LoRa kit | Endpoint |

The nRF handles BLE. An ESP32-S3 can also serve as controller over USB serial. All boards share the same LoRa parameters: 912.0 MHz, SF7, 125 kHz BW, 22 dBm TX.

### Radio frequency

> **Check the rules of your country before you switch on a board.** The default of 912 MHz is not
> in any band that the European recommendation for short range devices lists.

The frequency is 900 MHz plus one MHz for each group number above 1, so the default `GROUP_ID` of 13 gives 912 MHz.
Another group number also changes the frequency.

For short range devices in Europe, [ERC Recommendation 70-03](https://docdb.cept.org/download/4635) (edition of
February 2025, annex 1) lists 863 to 870 MHz. In most parts of this band a device may send with 25 mW for 0.1 or 1 % of
the time, unless it listens before it sends and changes its frequency. The firmware sends with 22 dBm, which is about
160 mW, and has no limit on its share of the time. For use in Europe, `FREQ_BASE_MHZ` and `LORA_TX_POWER` in
`toDevice/mesh_core.py` must be changed and such a limit must be added. This was not tested. National rules can differ
from the recommendation.

---

## Quick start

### 1. Open the dashboard

Serve the repository and open the dashboard in Chrome or Edge:

```bash
python -m http.server 8000
# then open http://localhost:8000/dashboard/
```

A double click on `dashboard/index.html` also works, except for flashing: the browser does not let a local file read the
firmware. Safari and Firefox support neither Web Bluetooth nor the access to the drive of a board.

**No boards at hand?** Click **Try it without boards**. Six simulated nodes then run the firmware in the page, and the
rover can be driven over several hops, with every message drawn on its way ([details](docs/dashboard.md#demo-without-boards)).

### 2. Flash your nodes

1. Plug in a board over USB. It mounts as `CIRCUITPY`.
2. In the **Connect** tab, set `GROUP_ID` (same on all nodes, it also sets the [frequency](#radio-frequency)).
3. Set `NODE_ID` (unique per board, starting from 1).
4. Pick the board type and role:
   - nRF52840 with role `C` (controller/gateway)
   - ESP32 relay with role `R`
   - ESP32 endpoint with role `E`
5. Click **Flash** and select the `CIRCUITPY` drive when prompted.
6. The board reboots automatically.

Without a key, everyone within range can send commands. To protect the network, put a file `settings.toml` with the
line `MESH_KEY = "at least 16 characters"` on the drive of every board. See
[Protection with a key](docs/protocol.md#protection-with-a-key-optional).

Repeat for each board. Controller is always node 1. Relays and endpoints get IDs 2, 3, 4, etc.

### 3. Connect and send commands

1. Power on all boards.
2. In the **Connect** tab, click **Connect** and pair with the nRF52840.
3. Switch to the **Mesh** tab. Nodes appear as they discover each other (10 to 30 s).
4. Open the **RobotSim** (`RobotSim/index.html`), connect to the endpoint over Web Serial.
5. Pick a destination node in the mesh tab and send a command:
   - `CAPS?`: ask the endpoint what it supports
   - `PING`: round-trip echo test
   - `MOVE:100` or `H:90`: rover movement (the waypoint planner of the control tab sends these)

The rover simulation renders each command visually, so you can verify end-to-end delivery without physical hardware.

---

## Repo layout

```
toDevice/
  sx1262.py        Custom SX1262 CircuitPython driver
  mesh_core.py     Full mesh runtime (flashed to every board)
  code.py          Board entrypoint (imports mesh_core, runs main loop)
  software/        Earlier modular version, not flashed to the boards (see below)
    protocol/      Packet encoding (H/R/D/T/O)
    network/       Routing, forwarding, DTN, neighbor/route tables
    endpoints/     Role behavior (controller, relay, endpoint)
    gateway/       BLE GATT server for browser communication
  hardware/        Board pin definitions and radio setup

dashboard/         Browser control panel (connect, mesh view, serial, rover) and its demo
RobotSim/          Browser rover simulator (receives commands via Web Serial)
simulation/        Runs the firmware of up to 25 nodes on a computer, with results
tests/             Tests of the firmware without boards

docs/
  dashboard.md     Dashboard reference
  robotsim.md      RobotSim reference
  protocol.md      Packet format and routing protocol
```

The boards run `mesh_core.py`. Its sections name the modules in `software/` from which they were taken, but it was
developed further by hand. Adaptive beacon intervals, the tracking of the topology, and the confirmation of each hop
exist only in `mesh_core.py`. No script builds one from the other.

---

## Tests

The tests need Python 3 on a computer and no boards.

```bash
pip install pytest greenlet
python -m pytest tests
```

They cover the packet format, the routing, the queue for lost routes, the confirmation of each hop, the protection with
a key, and the recovery of the radio driver after a failed transmission. `tests/test_simulation.py` runs the firmware of nine nodes in the
[simulator](simulation/README.md). `tests/test_stability.py` checks there that nodes stay visible, and that messages arrive
after a link breaks or a node starts again.

`tests/test_dashboard.py` opens the dashboard in a browser and connects it to four simulated nodes, over replaced
Bluetooth and USB ports. It needs `pip install playwright` and `playwright install chromium`, and is skipped without
them. GitHub Actions runs all tests after every push.

---

## Node serial commands

When connected via USB serial (or the dashboard **Serial** tab):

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
