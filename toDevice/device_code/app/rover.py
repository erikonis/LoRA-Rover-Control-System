# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Erikas Kadiša

from app.base import BaseApp
from config import MAX_MOTOR_PWM, TURN_SCALE_DEN, TURN_SCALE_NUM, WATCHDOG_STOP_MS
from drivers.motor_driver import MotorDriver
from protocol.packets import PACKET_TYPE_TO_ID, decode_packet, decode_typed_payload
from support.status_led import StatusLed
from support.timebase import ticks_ms


class RoverApp(BaseApp):
    """Rover application with command validation and safety watchdog."""

    def __init__(self, radio, logger, motor_driver=None):
        super().__init__(radio, logger)
        self.motor = motor_driver or MotorDriver()
        self.default_speed = 120
        self.speed = self.default_speed
        self.last_valid_cmd_ms = 0
        self.last_seq_by_src = {}
        self._link_established = False
        self._status_led = StatusLed(logger=logger, blink_interval_ms=250)

    def setup(self, runtime):
        super().setup(runtime)
        self.last_valid_cmd_ms = int(ticks_ms())
        self.motor.stop()
        self._status_led.initialize()

    def _clamp(self, value, limit=MAX_MOTOR_PWM):
        value = int(value)
        limit = int(limit)
        if value > limit:
            return limit
        if value < -limit:
            return -limit
        return value

    def _apply_motion(self, left, right):
        left = self._clamp(left)
        right = self._clamp(right)
        self.motor.set_motion(left, right)

    def _apply_command(self, command, args):
        command = command.upper()

        if command == "HEARTBEAT":
            return True

        if command == "STOP":
            self.motor.stop()
            return True

        if command == "SET_SPEED":
            if not args:
                return False
            try:
                self.speed = self._clamp(int(args[0]), limit=MAX_MOTOR_PWM)
            except ValueError:
                return False
            return True

        if command == "FORWARD":
            self._apply_motion(self.speed, self.speed)
            return True

        if command == "BACKWARD":
            self._apply_motion(-self.speed, -self.speed)
            return True

        turn_mag = int((abs(self.speed) * TURN_SCALE_NUM) / max(1, TURN_SCALE_DEN))
        if command == "TURN_LEFT":
            self._apply_motion(-turn_mag, turn_mag)
            return True
        if command == "TURN_RIGHT":
            self._apply_motion(turn_mag, -turn_mag)
            return True

        return False

    def _parse_command_payload(self, payload_bytes):
        try:
            raw = payload_bytes.decode("utf-8").strip()
        except Exception:
            return None, None
        if not raw:
            return None, None
        parts = raw.split()
        return parts[0], parts[1:]

    def _accept_sequence(self, src, seq):
        last = self.last_seq_by_src.get(int(src))
        if last is not None and int(seq) <= int(last):
            return False
        self.last_seq_by_src[int(src)] = int(seq)
        return True

    def on_packet(self, packet):
        # Expected packet input for rover app is a raw encoded packet bytes object.
        try:
            header, payload = decode_packet(packet)
        except Exception:
            self.logger.warn("Rover dropped invalid packet")
            return

        if header.dst not in (0, int(self.runtime.node_id)):
            return
        if header.type != PACKET_TYPE_TO_ID["DATA"]:
            return
        if not self._accept_sequence(header.src, header.seq):
            self.logger.warn("Rover ignored stale/duplicate seq src=%s seq=%s", header.src, header.seq)
            return

        payload_fields = decode_typed_payload("DATA", payload)
        command, args = self._parse_command_payload(payload_fields.get("data", b""))
        if not command:
            return

        if self._apply_command(command, args):
            self.last_valid_cmd_ms = int(ticks_ms())
            if not self._link_established:
                self._link_established = True
                self.logger.info("Rover link established with src=%s", header.src)
        else:
            self.logger.warn("Rover rejected command: %s", command)

    def tick(self):
        now = int(ticks_ms())
        if self.last_valid_cmd_ms and (now - int(self.last_valid_cmd_ms)) > WATCHDOG_STOP_MS:
            if not self.motor.stopped:
                self.motor.stop()
                self.logger.warn("Rover watchdog stop engaged")
        self._status_led.tick(now_ms=now, connected=self._link_established)
