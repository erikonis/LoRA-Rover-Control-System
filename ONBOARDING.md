# LoRa Rover Control Network — Agent Onboarding

Status: active
Last updated: 2026-05-05
Scope: project orientation for AI agents

## What This Project Is

A LoRa mesh control network using Semtech SX1262 radios (ESP32-S3 and nRF52840 boards). Fixed-SF7 H/R/D protocol with distance-vector routing, controller-relay-endpoint topology, BLE + serial dashboard, and DTN store-carry-forward queue.

The repo lives at `academic/study-material/semester-04/iot/06-code/lora-rover-control-network/`. The companion friend repo is `MeshNetwork/` (branch `cleanup-sf7`).

## Deployed Files (What Actually Runs)

Three files are flashed to CIRCUITPY:

| File | Role |
|------|------|
| `toDevice/sx1262.py` | Custom SX1262 CircuitPython driver (CAD, LBT, async RX, RSSI/SNR) |
| `toDevice/mesh_core.py` | Single-file runtime — hardware, protocol, network, endpoints, actuators, BLE gateway, topology tracker (~1400 lines) |
| `toDevice/code.py` | Board entrypoint — imports mesh_core, builds hardware, runs main loop |

The dashboard flashes these with node-specific config patched in (GROUP_ID, NODE_ID, ROLE, BOARD_PROFILE, etc.).

The files under `toDevice/software/` and `toDevice/hardware/` are the modular source — `mesh_core.py` is the inlined deployment version. Keep them in sync.

## Architecture

```
Controller (C) ─── BLE ─── Dashboard (browser)
     │
     ├── Hello broadcast (H:src:role:sf)
     ├── Route advertisement (R:orig:fwd:mid:hops)
     ├── Data packet (D:src:dst:next_hop:mid:ttl:payload)
     │   ├── T: topology report (neighbor list with RSSI+SNR)
     │   ├── O: orientation (full route table to new neighbor)
     │   ├── WELCOME: role announcement
     │   ├── SF: SF change command (currently frozen)
     │   └── SERVO:, CAPS?, PING, CMD:, ENDPOINT:DEBUG etc.
     │
     ├── Route table (distance-vector, 90s expiry, 4dB RSSI margin)
     ├── Neighbor table (120s expiry, RSSI+SNR+role)
     ├── DTN queue (30s TTL, 3s retry, control payloads excluded)
     ├── Topology tracker (aggregates T: reports into full network graph)
     └── Adaptive mode (BOOT→ACTIVE→NORMAL→QUIET, currently frozen)
```

Node roles: **C** (controller, BLE gateway), **R** (relay, forward-only), **E** (endpoint/gadget, servo actuator).

## What Was Done (All Fixes Applied)

### SF Management (now FROZEN at SF7)
- SF was inconsistent because the controller broadcast SF commands but never applied them locally (`code.py` only called `send_data`, not `_apply_sf_change`).
- Self-broadcast dedup prevented the controller from receiving its own SF command.
- 30s cooldown silently dropped explicit SF changes with no retry.
- **Fix**: Added `mesh.set_sf()` public method that applies locally + broadcasts. Added `force` param to skip cooldown.
- **Current state**: SF frozen at 7. `_cfg['sf_mode'] = "7"`. `set_sf()` is a no-op. Over-the-air SF commands ignored. Adaptive thresholds adjusted to Semtech demodulation floors but inactive. To re-enable: change `sf_mode` back to `"auto"`.

### SX1262 Radio Recovery
- After TX timeout, `send()` threw before cleanup — radio stuck in TX mode with BUSY high. All subsequent TX failed.
- **Fix**: Restructured `send()` to always attempt cleanup. Added `_force_standby()` (graceful standby → hardware reset + full `begin()` re-init). Increased `_wait_busy` timeout to 200ms. RadioAdapter adds 10ms settling delay after errors.

### Node Reconnection
- `scan_for_network()` ran only at boot. No periodic re-scan. If network SF changed while node was disconnected, node was permanently orphaned.
- Isolation detection used `not self.neighbors._items` — dict still had entries for 120s until `expire()` purged them. Re-scan never triggered.
- Isolated nodes drifted into QUIET mode (hello every 30s), slowing reconnection.
- **Fix**: Isolation check uses `_last_neighbor_seen` age directly. Locked mode: 30s isolation detection, 30s re-scan interval, only checks locked SF. Auto mode: 120s/60s, full SF sweep. Isolated nodes forced to ACTIVE mode.

### SNR Display
- Topology protocol (`T:` packets) only encoded RSSI, not SNR. Extended to 4-field format: `nid,rssi,snr`.
- **Critical bug**: `meshD3Update()` route link builder omitted the `snr` field entirely — only physical/topology links carried SNR. Direct neighbor links never showed SNR labels.
- Route link updates (`_serialMeshRoute`) unconditionally overwrote link data with `snr: null`, wiping SNR set by neighbor processing.
- Serial RX D log line didn't include SNR.
- **Fix**: Route link builder now includes `snr` with node SNR fallback. Route updates preserve existing SNR. Serial RX D includes `snr=X.X`. Topology protocol extended with SNR.
- **Hop count**: Serial regex only matched `[NEW]` route lines, not `[known]` refreshes. Hop counts never updated after first discovery. Fixed to match both.

### Stale / Gone Nodes
- Topology handlers only created new nodes — never updated `lastSeen` on existing ones. Nodes visible only through topology reports went grey after 30s.
- **Fix**: Topology handlers update `lastSeen` on ALL referenced nodes. Gone nodes (>60s unseen) removed from SVG, force simulation, and destination dropdown. Shown as "lost" in node list. Stale nodes (30–60s) keep existing behavior (grey, frozen at ring edge).

### Dashboard
- Replaced CSS `resize` property with proper drag handles for sidebar and log panel (saves to localStorage).
- D3 data key now immune to source/target type changes (numbers vs node objects after simulation).
- SF display updated from serial SF_CHG/SF:locked/SF:mode=auto lines.
- Variable name bugs fixed (`nid`→`nodeId`, nonexistent `meshNetSf`→`sfSelect`).

### Relay Chain Reliability
- Topology reports and SF commands used probabilistic flooding (~85% per hop) — end-to-end delivery degraded exponentially with chain length.
- **Fix**: `T:` and `SF:` payloads always forwarded (bypass `_relay_probability()`).

## What Still Needs Doing

### High Priority
1. **Hardware deployment testing**: Flash all boards with current `mesh_core.py`, verify connectivity at SF7, check SNR labels on dashboard, test multi-hop chains.
2. **Re-enable adaptive SF** (after SF7 is validated): Change `_cfg['sf_mode']` from `"7"` to `"auto"`. The adaptive code is intact — thresholds are set to Semtech floors, 2-consecutive-reading confirmation, coordinated broadcast on change.
3. **TX reliability**: If `SX1262 busy timeout` or `TX timeout` errors reappear, investigate hardware (RF switch, DIO1 pin, antenna). The software recovery is in place but won't fix broken hardware.

### Medium Priority
4. **RSSI history / link quality graphing**: No per-link RSSI/SNR history is tracked. Adding a rolling window would help debug RF issues.
5. **Packet delivery ratio tracking**: No end-to-end ACK mechanism. Control payloads have no delivery guarantee (DTN disabled for control). Add sequence-number-based PDR tracking.
6. **Orientation packet scope**: Orientation sends the FULL route table on every new neighbor discovery. For large networks, this could be large. Consider limiting to N most recent/best routes.

### Low Priority
7. **BLE reconnection backoff**: BLE auto-reconnect backs off 1s→2s→5s→10s→15s (repeats). No jitter. Consider exponential backoff with jitter.
8. **Dashboard flash from serial**: Currently flash requires File System Access API (Chrome). Serial-only flash would help field deployment.
9. **Unit test coverage**: Only `test_software_mesh.py` exists. No tests for SX1262 driver, adaptive SF, or topology tracker.

## Important Considerations

### SF is Frozen
Do NOT re-enable adaptive SF until base SF7 connectivity is validated on hardware. The adaptive thresholds are set to Semtech demodulation floors and require 2 consecutive bad readings — this should be conservative enough, but it hasn't been tested.

### Dual Codebase
`mesh_core.py` is the DEPLOYED version (flat, inlined). `toDevice/software/` and `toDevice/hardware/` are the MODULAR version (import-based). Changes must be made to both, or to `mesh_core.py` and then synced back to the modular files.

### CircuitPython Limitations
- No `asyncio` — everything is synchronous polling.
- Limited RAM — `mesh_core.py` is already ~1400 lines. Avoid large data structures.
- `time.monotonic()` is seconds (float), not milliseconds.
- `sys.stdin.read()` for serial input, `print()` for serial output.

### Radio Quirks
- SX1262 BUSY pin is active-high. Driver polls it before each SPI command.
- `recv_start()` must be called after every TX and after every successful RX to re-enter continuous RX mode.
- CAD (Channel Activity Detection) takes ~2 symbol times: SF7/125kHz ≈ 0.7ms, SF12 ≈ 66ms.
- LBT (Listen-Before-Talk) uses CAD with exponential backoff (20ms base, 40ms jitter, max 5 tries).

### Network Behavior
- Hello interval: 5s (BOOT), 10s (ACTIVE/NORMAL), 30s (QUIET).
- Route ad interval: 5s (BOOT), 10s (ACTIVE), 30s (NORMAL), 120s (QUIET).
- Neighbor expiry: 120s. Route expiry: 90s.
- DTN: 30s TTL, 3s retry, max 16 items. Control payloads excluded from DTN.
- Broadcast forwarding: probabilistic (40%–97% based on RSSI). T: and SF: always forwarded.
- Route TTL: 5 hops max.

### Dashboard
- Open `dashboard/index.html` in Chrome/Edge (needs Web Bluetooth and/or Web Serial).
- Hard-refresh (Ctrl+Shift+R) after any JS/CSS changes.
- Serial-connected: node ID auto-detected from `Node X role=Y` or `TX_H NX|Y|` lines.
- BLE-connected: uses nRF52840 as gateway. Group ID selects BLE UUID and frequency (900 + group_id - 1 MHz).

## Verification Checklist

- [ ] Flash 2+ boards, verify all appear in dashboard node list
- [ ] SNR labels visible on ALL links (direct + inter-node) in D3 graph
- [ ] Send message to specific node — verify delivery via serial log
- [ ] Form a 3+ node chain, verify multi-hop routes appear with correct hop counts
- [ ] Move a node out of range, verify it goes stale (grey at edge) after 30s, gone (removed) after 60s
- [ ] Bring node back in range, verify it reconnects and re-enters graph within ~10s
- [ ] Manual SF=7 selected — verify no SF broadcasts in serial log
