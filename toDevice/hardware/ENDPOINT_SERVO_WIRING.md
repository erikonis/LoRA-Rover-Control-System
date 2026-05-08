# Endpoint Configuration

The endpoint node receives addressed commands from the mesh and acts on them. By default, it forwards commands to the RobotSim browser simulator over Web Serial — no physical hardware needed.

## RobotSim (default)

1. Flash the endpoint ESP32-S3 with role `E`.
2. Open `RobotSim/index.html` in Chrome.
3. Connect to the endpoint over Web Serial.
4. Send commands via the dashboard mesh tab or control tab.
5. The simulator renders rover movement in real time.

The endpoint exposes these capabilities:

```
CAPS?              →  CAPS:<node_id>:SERVO,PING,DEBUG
SERVO:<angle>      →  ACK:SERVO:<angle>       (forwarded to RobotSim)
PING               →  ACK:PING:<node_id>
ENDPOINT:DEBUG:ON  →  ACK:DEBUG:ON            (periodic pings)
```

## Physical servo (optional)

The firmware also supports a physical PWM servo on pin D7 via `PwmServoActuator` in `hardware/actuators.py`. Set `ENDPOINT_ACTUATOR = "pwm_servo"` in mesh_core.py to enable. Commands use the same `SERVO:<angle>` format. A bus servo mode (`bus_servo`) exists for Feetech/SCServo serial servos but is untested on hardware.
