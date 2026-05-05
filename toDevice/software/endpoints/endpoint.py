# SPDX-License-Identifier: MIT

import time

from software import config
from software.endpoints.base import BaseEndpoint

CONTROL_PREFIXES = (
    "CTRL:",
    "ROV:",
    "F", "B", "L", "R", "S", "+", "-",
    "FORWARD", "BACKWARD", "LEFT", "RIGHT", "STOP",
    "H:", "V:", "HEADING:", "SPEED:", "FWD:", "BACK:", "MOVE:", "REV:",
)


class GadgetEndpoint(BaseEndpoint):
    """Generic addressed endpoint.

    The endpoint owns software policy.
    Hardware capabilities are injected from the hardware layer.
    """

    def __init__(self, capabilities=None):
        self.capabilities = capabilities or {}
        self.debug_enabled = False
        self.debug_target = int(config.ENDPOINT_DEBUG_TARGET_NODE)
        self._last_debug_s = time.monotonic()
        self._debug_seq = 0
        self._recent_ctrl = {}
        self._pending_ctrl = {}

    def on_data(self, packet, mesh):
        if packet.dst != mesh.node_id:
            return
        payload = str(packet.payload)
        print("DELIVER endpoint src={0} dst={1}: '{2}'".format(packet.src, packet.dst, payload))

        if payload == "PING":
            mesh.send_data(packet.src, "ACK:PING:{0}".format(mesh.node_id), allow_dtn=False)
            return
        if payload == "CAPS?":
            caps = ",".join(sorted(self.capabilities.keys())) or "none"
            mesh.send_data(packet.src, "CAPS:{0}:{1}".format(mesh.node_id, caps), allow_dtn=False)
            return
        if payload.startswith("SERVO:"):
            self._handle_servo(packet, mesh, payload)
            return
        if payload.startswith("ENDPOINT:DEBUG"):
            self._handle_debug_command(payload, packet.src, mesh)
            return
        if payload.startswith("CTRL:"):
            self._handle_tagged_control(packet, mesh, payload)
            return
        if self._is_control_payload(payload):
            self._handle_control(packet, mesh, payload)
            return
        if payload.startswith("CMD:") or payload.startswith("ENDPOINT:"):
            mesh.send_data(packet.src, "ERROR:ENDPOINT:UNSUPPORTED", allow_dtn=False)

    def tick(self, mesh):
        if not self.debug_enabled:
            return
        now = time.monotonic()
        if now - self._last_debug_s < config.ENDPOINT_DEBUG_INTERVAL_S:
            return
        self._last_debug_s = now
        self._debug_seq = self._debug_seq + 1
        mesh.send_data(self.debug_target, "DEBUG:PING:{0}".format(self._debug_seq), allow_dtn=False)

    def on_local_command(self, command, mesh):
        text = str(command).strip()
        if not text:
            return False
        if text.startswith("DEBUG"):
            if ":" in text:
                text = "ENDPOINT:" + text
            else:
                rest = text[5:].strip()
                if rest:
                    text = "ENDPOINT:DEBUG:" + rest.replace(" ", ":")
                else:
                    text = "ENDPOINT:DEBUG:ON"
            self._handle_debug_command(text, mesh.node_id, mesh)
            return True
        if text.startswith("SIM:ACK:"):
            self._handle_sim_ack(text[8:], mesh, ok=True)
            return True
        if text.startswith("SIM:ERR:"):
            self._handle_sim_ack(text[8:], mesh, ok=False)
            return True
        if self._is_control_payload(text):
            self._emit_control_command(text)
            print("ACK:CTRL:{0}".format(text))
            return True
        return False

    def _is_control_payload(self, payload):
        text = str(payload or "").strip().upper()
        if not text:
            return False
        return any(text.startswith(prefix) for prefix in CONTROL_PREFIXES)

    def _emit_control_command(self, payload):
        text = str(payload).strip()
        if text:
            print(text)

    def _handle_control(self, packet, mesh, payload):
        self._emit_control_command(payload)
        mesh.send_data(packet.src, "ACK:CTRL:{0}".format(payload), allow_dtn=False)

    def _handle_tagged_control(self, packet, mesh, payload):
        parts = str(payload).split(":", 2)
        if len(parts) != 3 or not parts[1] or not parts[2]:
            mesh.send_data(packet.src, "ERROR:CTRL:{0}".format(payload), allow_dtn=False)
            return
        ctrl_id = parts[1]
        inner = parts[2]
        now = time.monotonic()
        self._expire_recent_ctrl(now)
        seen = self._recent_ctrl.get(ctrl_id)
        if seen == inner:
            mesh.send_data(0, "ACK:CTRL:{0}".format(payload), allow_dtn=False)
            return
        pending = self._pending_ctrl.get(ctrl_id)
        if pending and pending.get("cmd") == inner:
            return
        self._pending_ctrl[ctrl_id] = {
            "src": int(packet.src),
            "wrapped": str(payload),
            "cmd": inner,
            "seen": now,
        }
        self._emit_control_command("SIM:CMD:{0}:{1}".format(ctrl_id, inner))

    def _expire_recent_ctrl(self, now):
        for ctrl_id, _ in list(self._recent_ctrl.items()):
            # small bounded dedup window enough for retries
            # store timestamp-less by size cap
            if len(self._recent_ctrl) <= 32:
                break
            del self._recent_ctrl[ctrl_id]
        for ctrl_id, item in list(self._pending_ctrl.items()):
            if now - item.get("seen", now) > 30.0:
                del self._pending_ctrl[ctrl_id]

    def _handle_sim_ack(self, ctrl_id, mesh, ok):
        ctrl_id = str(ctrl_id or "").strip()
        if not ctrl_id:
            return
        pending = self._pending_ctrl.pop(ctrl_id, None)
        if not pending:
            print("SIM:ACK dropout ctrl_id={} (no pending entry)".format(ctrl_id))
            return
        wrapped = pending["wrapped"]
        cmd = pending["cmd"]
        if ok:
            self._recent_ctrl[ctrl_id] = cmd
            mesh.send_data(0, "ACK:CTRL:{0}".format(wrapped), allow_dtn=False)
        else:
            mesh.send_data(0, "ERROR:CTRL:{0}".format(wrapped), allow_dtn=False)

    def _handle_servo(self, packet, mesh, payload):
        servo = self.capabilities.get("servo")
        if servo is None:
            mesh.send_data(packet.src, "ERROR:SERVO:NO_CAPABILITY", allow_dtn=False)
            return

        parts = payload[6:].split(":")
        angle_text = parts[-1]
        try:
            angle = servo.move_angle(
                float(angle_text),
                min_angle=config.ENDPOINT_SERVO_MIN_ANGLE,
                max_angle=config.ENDPOINT_SERVO_MAX_ANGLE,
            )
        except Exception:
            mesh.send_data(packet.src, "ERROR:SERVO:BAD_ANGLE", allow_dtn=False)
            return

        print("endpoint servo angle={0:.1f}".format(angle))
        mesh.send_data(packet.src, "ACK:SERVO:{0:.1f}".format(angle), allow_dtn=False)

    def _handle_debug_command(self, payload, reply_dst, mesh):
        parts = payload.split(":")
        if len(parts) < 3:
            self._reply(reply_dst, "ERROR:DEBUG:BAD_FORMAT", mesh)
            return
        action = parts[2]
        if action == "ON":
            if len(parts) > 3:
                try:
                    self.debug_target = int(parts[3])
                except ValueError:
                    self._reply(reply_dst, "ERROR:DEBUG:BAD_TARGET", mesh)
                    return
            self.debug_enabled = True
            self._last_debug_s = time.monotonic() - config.ENDPOINT_DEBUG_INTERVAL_S
            self._reply(reply_dst, "ACK:DEBUG:ON:{0}".format(self.debug_target), mesh)
            return
        if action == "OFF":
            self.debug_enabled = False
            self._reply(reply_dst, "ACK:DEBUG:OFF", mesh)
            return
        if action == "STATUS":
            state = "ON" if self.debug_enabled else "OFF"
            self._reply(reply_dst, "DEBUG:{0}:{1}".format(state, self.debug_target), mesh)
            return
        self._reply(reply_dst, "ERROR:DEBUG:BAD_ACTION", mesh)

    def _reply(self, reply_dst, payload, mesh):
        if int(reply_dst) == int(mesh.node_id):
            print(payload)
            return
        mesh.send_data(reply_dst, payload, allow_dtn=False)
