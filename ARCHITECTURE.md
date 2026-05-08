# LoRa Endpoint Control Network Architecture

## Current Direction

This repo uses a layered firmware structure:

- `toDevice/hardware/`: board-specific pins, SX1262 setup, RF switch control, BLE and serial helpers.
- `toDevice/software/protocol/`: fixed-SF7 H/R/D packet codec.
- `toDevice/software/network/`: neighbor discovery, route advertisements, route table management, deduplication, DTN for non-control data, and forwarding.
- `toDevice/software/endpoints/`: role-specific behavior for controller, relay, and generic endpoint nodes.
- `toDevice/software/gateway/`: BLE dashboard bridge for the controller node.
- `dashboard/`: browser UI copied from the friend's `cleanup-sf7` branch and adapted to flash this structured firmware tree.

The application model is controller-relay-endpoint, not a flat "every node is an app sender" mesh.

## Node Roles

- `controller`: the only role that accepts external BLE or serial commands. It originates endpoint and diagnostic traffic.
- `relay`: participates in hello, route advertisement, route learning, and packet forwarding only.
- `endpoint`: addressed gadget endpoint. Current optional capability is PWM servo control through `SERVO:<angle>`.
- `observer`: can receive/observe mesh state without acting as a control endpoint.

All nodes still send protocol-management packets such as `H` and `R`. That is required for routing. The restriction is at the application layer: non-controller nodes do not originate arbitrary user commands.

## Mesh Management

The network uses the fixed-SF7 protocol from the friend's branch:

- `H:<src>:<role>:<sf>` announces a directly reachable neighbor. Extended format piggybacks neighbor RSSI/SNR list.
- `R:<orig>:<fwd>:<mid>:<hops>` advertises routes.
- `D:<src>:<dst>:<next_hop>:<mid>:<ttl>:<payload>` carries data.
- `T:<src>:<seq>:<nid,rssi,snr>;...` inside D payload — neighbor snapshot for topology aggregation.
- `O:<src>:<dst>:<seq>:<dest,hops>;...` inside D payload — route table to new neighbor for fast convergence.

Forwarding is intentionally conservative:

- Unicast packets use the route table when possible. Falls back to TopologyTracker BFS (TOPO_ROUTE) when route table has no entry.
- Route table updates use a composite score (hops × rssi_per_hop − RSSI) with mode-dependent RSSI margin (2/4/6 dB).
- Duplicate data and route advertisements are dropped by `(src, mid)` / `(orig, mid)` dedup caches (60 entries each).
- Broadcast control packets are dropped on non-endpoint nodes. Endpoint commands must be addressed to a specific endpoint.
- DTN is disabled for control payloads (30 s TTL for non-control). Stale movement or servo commands do not execute after route recovery.
- LoRa send defaults to listen-before-talk where the driver supports it. Topology reports (T:) bypass LBT to avoid silent suppression.

## Endpoint Hardware

Endpoint software receives hardware capabilities from `toDevice/hardware/`.

Current capability:

- `servo`: MG90S-style PWM servo through `PwmServoActuator`.
- `servo`: optional Feetech-style bus servo through `BusServoActuator`.

The friend's repo had two incompatible servo approaches:

- `code_esp32_servo.py` used normal PWM on `board.D7`.
- `scservo.py` used UART packets for Feetech/SCServo bus servos on `TX=D7, RX=D6`.

MG90S is normally a PWM servo. The Seeed Bus Servo Driver Board is documented for ST/SC serial bus servos, so it may be the wrong board for MG90S. The firmware supports both modes, but the default is still PWM.

See `toDevice/hardware/ENDPOINT_SERVO_WIRING.md` before changing code. If the servo connector DATA pin is not directly connected to a XIAO `D*` pin, PWM mode cannot drive it.

## SX1262 Driver

`toDevice/sx1262.py` is a custom SX1262 CircuitPython driver written from scratch against the Semtech datasheet. It provides radio operations this firmware depends on:

- SX1262 initialization for both board profiles (nRF52840 crystal, ESP32-S3 TCXO).
- RF switch integration (toggled internally; firmware never touches the switch).
- Fixed SF7 modulation settings with LDRO auto-configuration.
- Async receive helpers: `recv_start()` / `recv_poll()` for non-blocking RX.
- CAD/listen-before-talk support through `send_lbt()` with exponential backoff.
- Instantaneous RSSI via `getRSSIInst()` — read channel without receiving a packet.
- TX-done via IRQ polling (no blind sleep after TX).
- CRC / header error detection reported in recv result tuple.

The containment rule: only `toDevice/hardware/` and `RadioAdapter` should depend on `sx1262.py`. Endpoint and network policy code should not import driver-specific APIs directly.
