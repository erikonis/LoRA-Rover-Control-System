# SPDX-License-Identifier: MIT
"""The network of the demo: six nodes that run the firmware of toDevice/ in the browser."""

import json

from gateway import Gateway
from network import Node

# Node 6 is several hops from the controller, and there is a second way around each relay.
POSITIONS = {1: (0, 0), 2: (700, 380), 3: (720, -360), 4: (1450, 420), 5: (1480, -330), 6: (2150, 40)}
ROLES = {1: "C", 2: "R", 3: "R", 4: "R", 5: "R", 6: "E"}
CONTROLLER, ENDPOINT = 1, 6
SEED = 8
START_S = 40  # simulated at once, so that the nodes already know each other
PING_S = 5  # between two test messages, while the user sends nothing
QUIET_S = 4  # a message without a transmission for this long has ended
MANAGEMENT = ("WELCOME:", "O:", "T:", "CMD:ROUTING:", "ACK:CTRL:CMD:ROUTING:", "RERR:")  # packets with which the nodes learn the network


class Trace:
    """The way of every message through the network, seen from outside. The firmware does not know it.

    `finished` gets one dictionary for each message. A hop is [from, to, received, step]. Hops with the same step
    are drawn at the same time.
    """

    def __init__(self, sim, finished, beacon):
        self.sim, self.finished, self.beacon = sim, finished, beacon
        self.open, self.ended, self.packets = {}, {}, {}
        sim.on_transmission, sim.on_reception, sim.on_delivery = self._sent, self._received, self._delivered

    def _sent(self, packet):
        text = packet.data.decode("utf-8", "ignore")
        if text.startswith("H:"):
            self.beacon(packet.sender)
        if not text.startswith("D:"):
            return
        source, target, next_hop, number, _, payload = text[2:].split(":", 5)
        key = (int(source), int(number))
        if payload.startswith(MANAGEMENT) or self.sim.now - self.ended.get(key, -99) < 10:
            return
        message = self.open.setdefault(key, {
            "from": int(source), "to": int(target), "text": payload, "start": self.sim.now, "last": 0, "heard": {},
            "hops": []})
        # The answers of the rover are sent to all nodes, but they are meant for the controller.
        if message["to"] == 0 and key[0] == ENDPOINT:
            message["to"] = CONTROLLER
        message["last"] = packet.end
        self.packets[packet] = key, int(next_hop)
        if int(next_hop):
            pair = [packet.sender, int(next_hop)]
            if pair not in [hop[:2] for hop in message["hops"]]:
                message["hops"].append([*pair, False, len(message["hops"])])

    def _received(self, packet, node):
        key, next_hop = self.packets.get(packet, (None, 0))
        message = self.open.get(key)
        if not message or node == message["from"]:
            return
        for hop in reversed(message["hops"]):
            if hop[0] == packet.sender and node in (hop[1], message["to"]):
                # The destination can also hear a packet that was meant for one more relay.
                hop[1:3] = node, True
                break
        # Sent to all nodes: each of them has it from the neighbour that it heard first.
        if not next_hop:
            message["heard"].setdefault(node, packet.sender)

    def _delivered(self, node, packet):
        key = packet.src, packet.mid
        if key in self.open and node == self.open[key]["to"]:
            self._end(key, delivered=True)

    def check(self):
        """End the messages that did not arrive, or that were for all nodes."""
        for key, message in list(self.open.items()):
            if self.sim.now - message["last"] > QUIET_S:
                self._end(key, delivered=message["to"] == 0)
        for table in (self.packets, self.ended):
            while len(table) > 200:
                del table[next(iter(table))]

    def _end(self, key, delivered):
        message = self.open.pop(key)
        self.ended[key] = self.sim.now
        heard, hops = message.pop("heard"), message["hops"]

        def way(node):
            """From the source to this node."""
            steps = []
            while node in heard and len(steps) < len(heard):
                steps.insert(0, [heard[node], node])
                node = heard[node]
            return steps

        if message["to"]:
            last = message["hops"][-1][3] + 1 if hops else 0
            hops += [[*pair, True, last + i] for i, pair in enumerate(way(message["to"]))]
        else:
            hops += [[heard[node], node, True, len(way(node)) - 1] for node in heard]
        end = self.sim.now if message["to"] else message["last"]
        message.update(delivered=delivered, ms=round((end - message.pop("start")) * 1000))
        del message["last"]
        if hops:
            self.finished(message)


class Demo(Gateway):
    def __init__(self):
        super().__init__(POSITIONS, ROLES, seed=SEED)
        self.trace, self.next_ping = None, 0

    def start(self):
        events = self.run(START_S)
        self.announce()
        events += self.run(1)
        self.trace = Trace(self.sim, lambda message: self.events.append(["trace", json.dumps(message)]),
                           lambda node: self.events.append(["beacon", str(node)]))
        return events

    def receive(self, port, text):
        super().receive(port, text)
        if "CTRL:" in text:  # the user drives
            self.next_ping = self.sim.now + PING_S

    def step(self, seconds):
        events = []
        while seconds > 0:
            events += self._step(min(seconds, 1))
            seconds -= 1
        return events

    def _step(self, seconds):
        if self.sim.now >= self.next_ping:
            self.next_ping = self.sim.now + PING_S
            self.controller.call(lambda mesh: mesh.send_data(ENDPOINT, "PING", allow_dtn=False))
        events = self.run(seconds)
        self.trace.check()
        # The place of the robot: confirm each command that the endpoint passes on to it.
        endpoint, lines = self.sim.nodes[ENDPOINT], self.output[ENDPOINT]
        for line in lines:
            if line.startswith("SIM:CMD:"):
                number = line.split(":")[2]
                endpoint.call(lambda mesh, n=number: mesh.endpoint.on_local_command("SIM:ACK:" + n, mesh))
        lines.clear()
        return events

    def switch(self, number, on):
        """Switch a node off, or start it again as after a reset."""
        if not on:
            self.sim.nodes[number].switch_off()
            return
        node = Node(self.sim, number, ROLES[number], CONTROLLER, f"{SEED}/{self.sim.now}", self.sim.now)
        self.whole_dbm(node)
        self.sim.nodes[number] = self.sim._by_loop[node._loop] = node
