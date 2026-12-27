# SPDX-License-Identifier: MIT
"""Runs the unchanged firmware of many nodes in one program, in simulated time.

Every node loads its own copy of toDevice/mesh_core.py and toDevice/sx1262.py. Only the
modules `time` and `random` are replaced, by a simulated clock and a seeded generator. The
firmware waits with time.sleep(), so every node runs in a greenlet that hands over control
while it waits.
"""

import heapq
import importlib.util
import math
import os
import random

from greenlet import getcurrent, greenlet

from radio import Channel, SimulatedRadio, path_loss_db

FIRMWARE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "toDevice")
LOOP_S = 0.05  # pause between two iterations of an idle node; a packet wakes it at once
TX_POWER_DBM = 22


class Clock:
    """Replaces the module `time` in the firmware."""

    def __init__(self, sim):
        self.monotonic = lambda: sim.now
        self.sleep = sim.sleep


def load_firmware(name, sim, node_id, rng, output):
    spec = importlib.util.spec_from_file_location(f"{name}_{node_id}",
                                                  os.path.join(FIRMWARE, f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.time, module.random, module.print = Clock(sim), rng, output
    return module


class Hardware:
    def __init__(self, radio):
        self.lora = radio


class Node:
    """One board: the firmware and the main loop of toDevice/code.py."""

    def __init__(self, sim, node_id, role, controller_id, seed, boot_s):
        self.sim, self.id, self.role = sim, node_id, role
        rng = random.Random(f"{seed}/{node_id}")
        self.radio = SimulatedRadio(sim, node_id)
        self.firmware = load_firmware("mesh_core", sim, node_id, rng, self.output)
        self.firmware.CONTROLLER_ID = controller_id  # written by the flash tool
        # The inherited methods of the driver take their clock from the module of the driver.
        self.radio.send_lbt = self._driver_method("send_lbt", rng)
        self.commands = []
        self.beacons = True
        self.mesh = None
        self._loop = greenlet(self._run, parent=sim.hub)
        self._alarm = 0
        self._idle = False
        sim.at(boot_s, self._loop.switch)

    def _driver_method(self, name, rng):
        driver = load_firmware("sx1262", self.sim, self.id, rng, self.output)
        return getattr(driver.SX1262, name).__get__(self.radio)

    def output(self, *text):
        self.sim.on_output(self.id, " ".join(map(str, text)))

    def _run(self):
        fw = self.firmware
        adapter = fw.RadioAdapter(Hardware(self.radio))
        adapter.start_rx()
        endpoint = {"C": fw.ControllerEndpoint, "E": fw.GadgetEndpoint}.get(
            self.role, fw.RelayEndpoint)()
        deliver = endpoint.on_data

        def on_data(packet, mesh):
            self.sim.on_delivery(self.id, packet)
            deliver(packet, mesh)

        endpoint.on_data = on_data
        self.mesh = mesh = fw.MeshNetwork(self.id, adapter, endpoint=endpoint, role=self.role)
        mesh.scan_for_network()
        while self.radio.on:
            while self.commands:
                self.commands.pop(0)(mesh)
            if self.beacons:
                mesh.tick()
            endpoint.tick(mesh)
            mesh.poll_radio()
            if self.radio._pending is None:
                self._idle = True
                self.sim.sleep(LOOP_S)
                self._idle = False

    def resume_at(self, moment):
        self._alarm += 1
        alarm = self._alarm
        self.sim.at(moment, lambda: self._resume(alarm))

    def _resume(self, alarm):
        if alarm == self._alarm and self.radio.on:
            self._loop.switch()

    def wake(self):
        """A packet arrived. A node that is busy reads it later."""
        if self._idle:
            self.resume_at(self.sim.now)

    def call(self, command):
        """Run `command(mesh)` in the main loop of the node, as a command of the user."""
        self.commands.append(command)
        self.wake()

    def switch_off(self):
        self.radio.on = False


class Simulation:
    """A network of nodes. `positions` maps a node to its coordinates in metres."""

    def __init__(self, positions, roles, seed=0, exponent=3.5, shadowing_db=4.0, boot_spread_s=5.0,
                 on_output=None):
        self.now = 0.0
        self.rng = random.Random(f"{seed}/channel")
        self.hub = getcurrent()
        self._events, self._count = [], 0
        self.positions = positions
        self.channel = Channel(self, link_table(positions, seed, exponent, shadowing_db))
        self.on_output = on_output or (lambda node, text: None)
        self.on_delivery = lambda node, packet: None
        self.on_transmission = lambda packet: None
        self.on_reception = lambda packet, node: None
        controller = next(n for n, role in roles.items() if role == "C")
        boot = random.Random(f"{seed}/boot")
        self.nodes = {n: Node(self, n, roles[n], controller, seed, boot.uniform(0, boot_spread_s))
                      for n in positions}
        self._by_loop = {node._loop: node for node in self.nodes.values()}

    def at(self, moment, action):
        self._count += 1
        heapq.heappush(self._events, (moment, self._count, action))

    def sleep(self, seconds):
        """Called by the firmware of the node that is running."""
        self._by_loop[getcurrent()].resume_at(self.now + max(seconds, 0))
        self.hub.switch()

    def run_until(self, moment):
        while self._events and self._events[0][0] <= moment:
            self.now, _, action = heapq.heappop(self._events)
            action()
        self.now = moment

    def hops_from(self, source, without=()):
        """Fewest hops to every node over links that work without interference."""
        found, frontier = {source: 0}, [source]
        while frontier:
            node = frontier.pop(0)
            for other, rssi in self.channel.link_rssi[node].items():
                # Twice the fading above the limit: such a link rarely loses a packet.
                if (other not in found and other not in without
                        and Channel.audible(rssi - 2 * self.channel.fading_db)):
                    found[other] = found[node] + 1
                    frontier.append(other)
        return found


def link_table(positions, seed, exponent, shadowing_db):
    """Mean signal strength of every link. Both directions are equal."""
    rng = random.Random(f"{seed}/links")
    table = {n: {} for n in positions}
    nodes = sorted(positions)
    for i, a in enumerate(nodes):
        for b in nodes[i + 1:]:
            distance = math.dist(positions[a], positions[b])
            rssi = TX_POWER_DBM - path_loss_db(distance, exponent) + rng.gauss(0, shadowing_db)
            table[a][b] = table[b][a] = rssi
    return table


def random_positions(count, seed, area_per_node_km2=1.5, spacing_m=500):
    """Nodes in a square whose area grows with their number, with a minimum spacing."""
    rng = random.Random(f"{seed}/positions")
    side = math.sqrt(count * area_per_node_km2) * 1000
    placed = []
    while len(placed) < count:
        point = (rng.uniform(0, side), rng.uniform(0, side))
        if all(math.dist(point, other) >= spacing_m for other in placed):
            placed.append(point)
    return {i + 1: point for i, point in enumerate(placed)}
