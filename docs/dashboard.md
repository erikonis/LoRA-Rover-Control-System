# Dashboard

The dashboard is a browser app at `dashboard/index.html`. No server, no npm, no build step. Open it in Chrome or Edge.

It has four tabs: **Connect**, **Mesh**, **Serial**, and **Rover**.

---

## Opening it

Serve the repository locally:

```bash
python -m http.server 8000
```

Then open `http://localhost:8000/dashboard/` in Chrome or Edge. Safari and Firefox support neither Web Bluetooth nor the File System Access API used for flashing.

With a double click on `dashboard/index.html`, everything works except flashing: the browser does not let a local file read the firmware.

---

## Demo without boards

**Try it without boards** on the Connect tab starts six simulated nodes in the page. They run the unchanged files of
`toDevice/` in Python for the browser, on the simulated radio channel of `simulation/`, in real time. For the dashboard,
the controller N1 looks like a board that is connected over Bluetooth. The endpoint N6 is several hops away.

- Select N6 on the Rover tab and drive. Every command passes over the relays, and every answer comes back.
- On the Mesh tab, a test message goes to the rover every five seconds, and you can follow it and the answer from node to
  node.
- **Switch off N4** (or N2) takes a relay away. The next message fails at this relay and takes another way. The same
  button switches the relay on again.

The address `dashboard/#demo` starts it at once. The demo needs a recent browser (tested with Chrome 159 and Firefox 162),
a web server (not a double click on the file), and an internet connection for [Pyodide](https://pyodide.org) (about 6 MB,
loaded only when the demo starts).

---

## Connect tab

This is where you pair with the nRF52840 gateway and flash firmware to your boards.

### Pairing over BLE

1. Power on the nRF52840.
2. Set the GROUP_ID, click **Connect** and select `MESH_G<group>` from the list.
3. The status dot turns green when connected, yellow when reconnecting.

The dashboard auto-reconnects if the connection drops, with exponential backoff (1 → 2 → 5 → 10 → 15 s).

### Flashing firmware

Before flashing, set:

- **GROUP_ID** — same number on every node in your network (1 to 30)
- **NODE_ID** — unique per board, starting from 1
- **Board type** — nRF52840 or ESP32-S3
- **Role** — C (controller), R (relay), or E (endpoint)

Then:

1. Plug in a board over USB. It mounts as `CIRCUITPY`.
2. Click **Install on nRF52840** or **Install on ESP32-S3**. The button follows the board type.
3. When prompted, select the `CIRCUITPY` drive.
4. The board reboots and starts running.

The dashboard writes three files to the drive:

- `code.py`
- `mesh_core.py` (patched with your GROUP_ID, NODE_ID, role, and board profile)
- `sx1262.mpy` (`sx1262.py`, compiled to save memory)

It remembers the drive handle so you don't have to pick it again next time. If the handle goes stale (e.g. you unplugged and replugged), the dashboard will ask you to re-select. You can also click the **✕** next to the drive name to forget it manually.

The dashboard does not check whether an ID is already used. Two nodes with the same ID break the routing.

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

- Shape and color show the role: blue diamond for the controller, green triangle for a relay, red square for an endpoint.
  A grey circle is a node whose role is not known, which happens only with boards that run older firmware.
- The text below a node names the role and the count of hops on the shortest way over the live links.
- Link color shows signal quality, the reserve before spreading factor 7 cannot be read any more: green from 12 dB,
  yellow from 6 dB, red below. The number is the signal strength in dBm.
- Dashed links are no longer reported and fade out within 30 seconds.
- A node counts as silent when nothing of it was heard for 100 seconds, neither by the gateway nor by another node. It is
  then drawn as a dashed outline, with the time since the last sign of it, and stays on the map for ten minutes. The limit
  is the same in every beacon mode, because each node chooses its own mode and the slowest one sends every 30 seconds.

The view shows all nodes until you move it. **Show all nodes** brings this back.

Drag a node to pin it. Double-click to unpin.

### Sending commands

Pick a destination in the sidebar (or choose "All nodes") and type your command. Hit Enter or click Send.

Useful commands to try:

```
CAPS?            ask the endpoint what it supports
PING             round-trip test
SERVO:90         move servo to 90 degrees (endpoint only)
SERVO:0
SERVO:180
```

`NEIGHBORS` and `ROUTES` work only for the board that is connected over USB, on the Serial tab. Other nodes do not answer them.

The buttons **Quiet**, **Normal** and **Active** set the beacon mode of all nodes. A node still changes its mode by itself afterwards ([protocol](protocol.md)).

### Messages on their way

A dot carries each message from node to node: blue for a message of the controller, orange for an answer, purple for a
message to all nodes. A red cross marks a transmission that the next node did not receive. The list in the corner names the
way of the last messages. A ring around a node is a beacon. The dots are much slower than the messages, which need
about 0.1 s for a hop.

In the demo, the way is the one that the packet took in the simulated radio channel. With boards the gateway only knows the
first hop of what it sends, so the dashboard draws the shortest known way and calls it the likely one.

---

## Rover tab

Select the endpoint first. The gateway knows the role only of nodes that it hears itself. Nodes further away are listed
with "role not known yet", until they answer a first command.

Waypoint planner for robot control. Grid map with compass rose showing current bearing. Click anywhere to add a waypoint. Drag a waypoint to move it. The tab sends the commands `H:` (heading), `V:` (speed) and `MOVE:` (distance) to the selected endpoint node, waits for ACK before advancing, and reverts the simulated rover position if a route fails. The full command-ACK-advance loop is visible under **Commands**.

---

## Serial tab

Direct USB serial connection to any board, useful for debugging.

### Connecting

1. Plug in a board.
2. Click **Connect over USB** on the Serial tab and select the serial port.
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

One board can be connected at a time. Each node that sends a message gets its own conversation pane, and there is one for broadcasts.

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

When debug mode is on, the endpoint sends `DEBUG:PING:<number>` to the target every 10 seconds. Watch for it in the mesh log or serial pane.
