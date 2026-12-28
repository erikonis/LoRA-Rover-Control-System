# SPDX-License-Identifier: MIT
"""The network of the demo: six nodes that run the firmware of toDevice/ in the browser."""

from gateway import Gateway

# Node 6 is three hops from the controller, and there is a second way around each relay.
POSITIONS = {1: (0, 0), 2: (700, 380), 3: (720, -360), 4: (1450, 420), 5: (1480, -330), 6: (2150, 40)}
ROLES = {1: "C", 2: "R", 3: "R", 4: "R", 5: "R", 6: "E"}
START_S = 40  # simulated at once, so that the nodes already know each other


class Demo(Gateway):
    def __init__(self):
        super().__init__(POSITIONS, ROLES, seed=8)
        for node in self.sim.nodes.values():
            node.firmware.HOP_CONFIRM = True
        self.moves = []

    def start(self):
        events = self.run(START_S)
        self.announce()
        return events + self.run(1)

    def step(self, seconds):
        events = self.run(seconds)
        # The place of the robot: confirm each command that the endpoint passes on to it.
        endpoint, lines = self.sim.nodes[6], self.output[6]
        for line in lines:
            if line.startswith("SIM:CMD:"):
                number = line.split(":")[2]
                endpoint.call(lambda mesh, n=number: mesh.endpoint.on_local_command("SIM:ACK:" + n, mesh))
        lines.clear()
        return events

    def switch_off(self, node):
        self.sim.nodes[node].switch_off()
