# SPDX-License-Identifier: MIT
"""Records the runs behind the demonstration on the website. Writes results/demo.json.

A controller sends a command to an endpoint every three seconds, over seven relays. For each
relay there is a run in which it is switched off, with the submitted firmware and with
the improvements of this follow-up (`calm` in experiments.py). Nothing in the recording is edited.
The stored recording was made with the firmware of commit ecf8566.
"""

import json
import os

from experiments import configure
from network import Simulation

CONTROLLER, ENDPOINT = 1, 9
SCALE = 0.7
POSITIONS = {n: (x * SCALE, y * SCALE) for n, (x, y) in {
    1: (0, 1600), 2: (1300, 900), 3: (1200, 2400), 4: (2500, 400), 5: (2600, 1700),
    6: (2500, 2900), 7: (3900, 900), 8: (3900, 2300), 9: (5200, 1600)}.items()}
ROLES = {n: "R" for n in POSITIONS} | {CONTROLLER: "C", ENDPOINT: "E"}
SETTLE_S, BEFORE, AFTER, GAP_S = 300, 6, 50, 3


def record(relay, improved, seed):
    """Commands as [seconds, hops, delay]; a hop is [from, to, received]."""
    sim = Simulation(POSITIONS, ROLES, seed, shadowing_db=2)
    configure(sim, "calm" if improved else "signal")
    commands, open_hops = [], {}  # {packet: hop}

    def number(packet):
        parts = packet.data.decode().split(":", 6)
        if parts[0] == "D" and parts[1:3] == [str(CONTROLLER), str(ENDPOINT)] \
                and parts[6].startswith("FWD:"):
            return int(parts[6][4:]), int(parts[3])
        return None

    def on_transmission(packet):
        found = number(packet)
        if found:
            hop = [packet.sender, found[1], 0]
            commands[found[0]][1].append(hop)
            open_hops[packet] = hop

    def on_reception(packet, node):
        hop = open_hops.get(packet)
        if hop and hop[1] == node:
            hop[2] = 1

    def on_delivery(node, packet):
        if node == ENDPOINT and packet.payload.startswith("FWD:"):
            command = commands[int(packet.payload[4:])]
            command[2] = round(sim.now - command[0], 2)

    sim.on_transmission, sim.on_reception = on_transmission, on_reception
    sim.on_delivery = on_delivery
    sim.run_until(SETTLE_S)
    for i in range(BEFORE + AFTER):
        if i == BEFORE and relay:
            sim.nodes[relay].switch_off()
        commands.append([sim.now, [], None])
        sim.nodes[CONTROLLER].call(
            lambda mesh: mesh.send_data(ENDPOINT, f"FWD:{i}", allow_dtn=False))
        sim.run_until(sim.now + GAP_S)
    sim.run_until(sim.now + 10)
    start = SETTLE_S + BEFORE * GAP_S
    return [[round(t - start, 1), hops, delay] for t, hops, delay in commands], sim


def main():
    seed = 1
    runs = {}
    for name, improved in (("submitted", False), ("reliable", True)):
        for relay in (0, 2, 3, 4, 5, 6, 7, 8):
            run, sim = record(relay, improved, seed)
            runs[f"{name}/{relay}"] = run
            late = run[BEFORE:]
            first = next((t for t, _, d in late if d is not None), None)
            print(name, "relay", relay, "before", sum(d is not None for _, _, d in run[:BEFORE]),
                  "of", BEFORE, "| after", sum(d is not None for _, _, d in late), "of", AFTER,
                  "first after", first)
    links = [[a, b, round(rssi)] for a, others in sim.channel.link_rssi.items()
             for b, rssi in others.items() if a < b and sim.channel.audible(rssi + 3)]
    data = {"positions": {n: [round(x), round(y)] for n, (x, y) in POSITIONS.items()},
            "links": links, "gap": GAP_S, "runs": runs}
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "demo.json")
    with open(path, "w") as file:
        json.dump(data, file, separators=(",", ":"))
    print(os.path.getsize(path), "bytes,", len(links), "links")


if __name__ == "__main__":
    main()
