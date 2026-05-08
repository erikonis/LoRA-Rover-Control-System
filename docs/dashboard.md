# Dashboard

The dashboard is a browser app at `dashboard/index.html`. No server, no npm, no build step. Open it in Chrome or Edge.

It has four tabs: **connect**, **mesh**, **serial**, and **control**.

---

## Opening it

Double-click `dashboard/index.html`, or serve it locally:

```bash
python -m http.server 8000
```

Then open `http://localhost:8000/dashboard/`. Chrome and Edge work. Safari and Firefox don't support the File System Access API used for flashing.

---

## Connect tab

This is where you pair with the nRF52840 gateway and flash firmware to your boards.

### Pairing over BLE

1. Power on the nRF52840.
2. Click **Scan** and select your device from the list.
3. The status dot turns green when connected, yellow when reconnecting.

The dashboard auto-reconnects if the connection drops, with exponential backoff (1 → 2 → 5 → 10 → 15 s).

### Flashing firmware

Before flashing, set:

- **GROUP_ID** — same number on every node in your network (1–255)
- **NODE_ID** — unique per board, starting from 1
- **Board type** — nRF52840 or ESP32-S3
- **Role** — C (controller), R (relay), or E (endpoint)

Then:

1. Plug in a board over USB. It mounts as `CIRCUITPY`.
2. Click **Flash nRF** or **Flash ESP32** depending on which board is plugged in.
3. When prompted, select the `CIRCUITPY` drive.
4. The board reboots and starts running.

The dashboard writes three files to the drive:

- `code.py`
- `mesh_core.py` (patched with your GROUP_ID, NODE_ID, role, and board profile)
- `sx1262.py`

It remembers the drive handle so you don't have to pick it again next time. If the handle goes stale (e.g. you unplugged and replugged), the dashboard will ask you to re-select. You can also click the **✕** next to the drive name to forget it manually.

The dashboard won't let you flash two nodes with the same ID — duplicate IDs break routing.

### Recommended setup

| Board | NODE_ID | Role |
|-------|---------|------|
| nRF52840 | 1 | C |
| ESP32-S3 relay | 2 | R |
| ESP32-S3 + servo | 3 | E |

---

## Mesh tab

Live topology view. Nodes appear as they discover each other, which takes 10–30 seconds after power-on.

### Reading the graph

- **Gateway** (nRF52840) is pinned at the center.
- Other nodes orbit by hop count.
- Link color shows signal quality:
  - Green: RSSI better than −70 dBm
  - Orange: −70 to −90 dBm
  - Red: below −90 dBm
- Solid links are active. Dashed links are stale and fade out over 30 seconds.
- A node with no active links turns grey and parks outside the rings, then disappears after 2.5 minutes.

Drag a node to pin it. Double-click to unpin.

### Sending commands

Pick a destination in the sidebar (or choose "broadcast") and type your command. Hit Enter or click Send.

Useful commands to try:

```
CAPS?            ask the endpoint what it supports
PING             round-trip test
SERVO:90         move servo to 90 degrees (endpoint only)
SERVO:0
SERVO:180
```

You can also use `NEIGHBORS` and `ROUTES` to query any node's routing state over the mesh.

### Animated packets

Small particles animate along links when packets move through the mesh. This is visual only — it doesn't represent exact packet paths, just activity.

---

## Control tab

Waypoint planner for robot control. Grid map with compass rose showing current bearing. Click anywhere to add a waypoint. Drag to reorder the queue. The tab sends `FWD:` and `HEADING:` commands to the selected endpoint node, waits for ACK before advancing, and reverts the simulated rover position if a route fails. The full command-ACK-advance loop is visible in the control log.

---

## Serial tab

Direct USB serial connection to any board, useful for debugging.

### Connecting

1. Plug in a board.
2. Click **Connect** in the serial tab and select the serial port.
3. The tab shows raw firmware output.

### Sending commands

Type in the input box and press Enter:

```
<text>           broadcast to all nodes
TO:<id>:<text>   unicast to node <id>
INFO             print node info
NEIGHBORS        list neighbors
ROUTES           list routes
```

When you have multiple boards connected, each gets its own conversation pane. There's also a broadcast pane that shows traffic from all of them.

### What healthy firmware output looks like

Right after boot:

```
=== mesh boot ===
mesh imports ok
lora ok  912.0 MHz  SF7
Node 2 role=E board=esp32_sx1262 freq=912.0MHz SF7
MESH_INFO:NODE_ID:2|SF:7|ROLE:E|BOARD:esp32_sx1262|GID:13|FREQ:912.0
TX_H N2|E|SF7
TX R mid=1
```

If you see `Node ...` lines, the firmware is running. If you don't see any `RX H` lines after 30 seconds, the LoRa link isn't working — check antennas, GROUP_ID match, and SX1262 wiring.

Don't send any input while CircuitPython is showing `Press any key to enter the REPL`. That window sends you to the Python REPL instead of running `code.py`. Wait for `Node ...` or `TX_H ...` first.

---

## Endpoint debug mode

You can turn on a periodic debug ping from an endpoint node:

Over mesh (from the mesh tab):

```
ENDPOINT:DEBUG:ON        enable, ping every 10 s to controller
ENDPOINT:DEBUG:ON:1      enable, target node 1
ENDPOINT:DEBUG:STATUS    check if debug is on
ENDPOINT:DEBUG:OFF       disable
```

Over serial (direct USB to the endpoint):

```
DEBUG:ON
DEBUG:ON:1
DEBUG:STATUS
DEBUG:OFF
```

When debug mode is on, the endpoint sends `P<timestamp>` to the target every 10 seconds. Watch for it in the mesh log or serial pane.
