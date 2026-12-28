# SPDX-License-Identifier: MIT
"""A simulated network whose controller is connected to the dashboard.

The controller has the command functions of toDevice/code.py, so it answers like the board. Used by
tests/test_dashboard.py and by the demo of the dashboard.
"""

import ast
import os

from network import FIRMWARE, Simulation


class Gateway:
    """`events` collects what the controller sends to the dashboard, as [port, text] with the port ble or usb."""

    def __init__(self, positions, roles, seed):
        self.events, self.output = [], {n: [] for n in roles}
        self.sim = Simulation(positions, roles, seed=seed, boot_spread_s=1, on_output=self._on_output)
        for node in self.sim.nodes.values():
            self.whole_dbm(node)
        self.controller = next(node for node in self.sim.nodes.values() if node.role == "C")
        firmware = self.controller.firmware
        with open(os.path.join(FIRMWARE, "code.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name != "main"]
        self.code = {name: getattr(firmware, name) for name in
                     ("CONTROL_PREFIXES", "FREQ_BASE_MHZ", "FREQ_STEP_MHZ", "GROUP_ID")}
        self.code.update(ROLE="C", BOARD_PROFILE="nrf52840_sx1262", ALLOW_EXTERNAL_COMMANDS=True,
                         NODE_ID=self.controller.id, print=self.controller.output)
        exec(compile(tree, "code.py", "exec"), self.code)
        self.sim.run_until(3)
        self._limit = firmware.BLE_NOTIFY_MAX_LEN
        self.controller.mesh.event_sink = self

    @staticmethod
    def whole_dbm(node):
        """Report the signal strength as the chip does."""
        radio = node.radio
        radio.getRSSI = lambda: int(radio._last_rssi)

    def notify(self, message):
        """Called by the firmware for each Bluetooth notification."""
        self.events.append(["ble", str(message).encode()[:self._limit].decode("utf-8", "ignore")])

    def _on_output(self, node, text):
        self.output[node].append(text)
        if node == self.controller.id:
            self.events.append(["usb", text])

    def announce(self):
        """What the board sends when Bluetooth connects."""
        self.controller.call(self.code["announce_node"])

    def receive(self, port, text):
        """A text from the dashboard, with one or more commands."""
        for line in filter(None, text.replace("\0", "").split("\n")):
            if port == "ble":
                self.controller.call(lambda mesh, c=line: self.code["handle_command"](c, mesh))
            else:
                self.controller.call(lambda mesh, c=line: self.code["handle_local_command"](c, mesh, None))

    def run(self, seconds):
        """Let time pass, and return the events of this time."""
        self.sim.run_until(self.sim.now + seconds)
        events, self.events = self.events, []
        return events
