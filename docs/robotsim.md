# RobotSim

RobotSim is a standalone browser simulator at `RobotSim/index.html`. It lets you test rover commands without any hardware.

Open it directly in any browser — no server needed, no dependencies.

---

## What it does

RobotSim renders a top-down rover on a grid. You type commands in the input box (the same format used over the real mesh), and the rover responds. It's useful for checking that your command syntax is right before sending over LoRa.

---

## Supported commands

### Simple commands

| Command | Action |
|---------|--------|
| `F` or `FORWARD` | Move forward |
| `B` or `BACKWARD` | Move backward |
| `L` or `TURN_LEFT` | Turn left |
| `R` or `TURN_RIGHT` | Turn right |
| `S` or `STOP` | Stop |
| `+` or `SPEED_UP` | Increase speed |
| `-` or `SPEED_DOWN` | Decrease speed |

### Parameterised commands

| Command | Action |
|---------|--------|
| `H:<degrees>` | Set heading (0–360) |
| `V:<speed>` | Set speed (0.0–1.0) |
| `F:<ms>` | Move forward for N milliseconds |
| `B:<ms>` | Move backward for N milliseconds |
| `MOVE:<dist>` | Move forward N units |
| `REV:<dist>` | Move backward N units |

Examples:

```
H:90
V:0.5
F:500
MOVE:3.0
```

These are the same payloads you'd send as a mesh DATA packet. For example, to drive the rover heading 90 degrees over the actual network, send `H:90` to the endpoint node.

---

## Mesh command format

The real firmware wraps rover commands inside a `CTRL` envelope:

```
CTRL:<seq>:ROV:<command>
```

For example:

```
CTRL:9:ROV:H:13.0
CTRL:10:ROV:F:500
```

RobotSim accepts both the raw command and the full `CTRL:...:ROV:<command>` envelope, so you can paste real mesh log output directly into it.

---

## Notes

- RobotSim has no radio of its own. To receive commands from the network, connect it to an endpoint over USB (Web Serial, Chrome or Edge).
- The grid and rover position reset if you reload the page.
- If a command is unrecognised, the simulator ignores it silently.
