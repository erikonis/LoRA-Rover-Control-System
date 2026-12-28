# SPDX-License-Identifier: MIT
"""Measures whether nodes that are switched on stay visible and reachable. Takes about 15 seconds.

    python stability.py [folder of another version of this repository]

With the folder of an older version the same cases run with its firmware, for a comparison.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import network  # noqa: E402
from gateway import Gateway  # noqa: E402

NETWORKS = {
    "desk, 4 nodes": ({1: (0, 0), 2: (3, 0), 3: (0, 4), 4: (4, 4)}, "CRRE"),
    "chain, 4 nodes": ({1: (0, 0), 2: (600, 0), 3: (1200, 60), 4: (1800, 0)}, "CRRE"),
    "demo, 6 nodes": ({1: (0, 0), 2: (700, 380), 3: (720, -360), 4: (1450, 420), 5: (1480, -330), 6: (2150, 40)},
                      "CRRRRE"),
    "weak links, 5 nodes": ({1: (0, 0), 2: (1000, 0), 3: (500, 850), 4: (1500, 850), 5: (2000, 0)}, "CRRRE"),
}
TRIANGLE = {1: (0, 0), 2: (600, 0), 3: (500, 300)}
STRONG, NONE = -100, -140  # dBm
WEAK_DBM = -117  # beacons over weaker links are lost for other reasons
SETTLE_S, END_S, GAP_S = 120, 700, 5


def steady(name, seeds):
    """Beacons and messages in a network in which nothing changes."""
    positions, roles = NETWORKS[name]
    others = [n for n in positions if n != 1]
    lost = beacons = sent = arrived = 0
    silence = 0.0
    for seed in seeds:
        gateway = Gateway(positions, dict(zip(positions, roles)), seed)
        sim, delivered = gateway.sim, set()
        sent_beacons, heard = [], {n: [] for n in others}

        def on_transmission(packet):
            if packet.data[:1] == b"H" and packet.sender != 1:
                sent_beacons.append(packet)

        def on_reception(packet, node):
            if node == 1 and packet.data[:1] == b"H":
                heard[packet.sender].append(packet)

        sim.on_transmission, sim.on_reception = on_transmission, on_reception
        sim.on_delivery = lambda node, packet: delivered.add(packet.payload)
        gateway.run(SETTLE_S - sim.now)
        count = 0
        while sim.now < END_S:
            other, text = others[count % len(others)], f"m{count}"
            source, target = (1, other) if count % 2 else (other, 1)
            sim.nodes[source].call(lambda mesh: mesh.send_data(target, text))
            gateway.run(GAP_S)
            count += 1
        gateway.run(GAP_S)
        sent += count
        arrived += sum(f"m{i}" in delivered for i in range(count))
        for node in others:
            if sim.channel.link_rssi[1][node] < WEAK_DBM:
                continue
            times = [p.start for p in heard[node] if p.start > SETTLE_S]
            silence = max([silence] + [b - a for a, b in zip(times, times[1:])])
            mine = [p for p in sent_beacons if p.sender == node and p.start > SETTLE_S]
            beacons += len(mine)
            lost += sum(p not in heard[node] for p in mine)
    return {"beacons lost": lost / beacons, "longest silence": silence, "delivered": arrived / sent}


def commands(gateway, source, target, count, gap):
    """Send `count` messages and return how many arrived."""
    delivered = set()
    gateway.sim.on_delivery = lambda node, packet: delivered.add(packet.payload)
    for i in range(count):
        text = f"c{i}"
        gateway.sim.nodes[source].call(lambda mesh: mesh.send_data(target, text, allow_dtn=False))
        gateway.run(gap)
    return sum(f"c{i}" in delivered for i in range(count))


def triangle(seed, direct):
    gateway = Gateway(TRIANGLE, {1: "C", 2: "R", 3: "E"}, seed)
    set_link(gateway, 1, 2, STRONG)
    set_link(gateway, 2, 3, STRONG)
    set_link(gateway, 1, 3, direct)
    return gateway


def set_link(gateway, a, b, rssi):
    links = gateway.sim.channel.link_rssi
    links[a][b] = links[b][a] = rssi


def broken_link(seed):
    """The rover drives out of sight of the controller, and a relay hears both. Share of 80 messages."""
    gateway = triangle(seed, STRONG)
    gateway.run(200)
    set_link(gateway, 1, 3, NONE)
    return commands(gateway, 1, 3, 80, 3) / 80


def restart(seed):
    """The endpoint starts again. Share of its next 12 messages that reach the controller over the relay."""
    gateway = triangle(seed, NONE)
    sim = gateway.sim
    gateway.run(100)
    commands(gateway, 3, 1, 12, 3)
    sim.nodes[3].switch_off()
    gateway.run(2)
    node = network.Node(sim, 3, "E", 1, "again", sim.now)
    gateway.whole_dbm(node)
    sim.nodes[3] = sim._by_loop[node._loop] = node
    gateway.run(10)
    return commands(gateway, 3, 1, 12, 3) / 12


def rover_commands(seed, count=20):
    """Share of commands to the rover whose last confirmation reaches the dashboard, with one attempt for each.

    The endpoint reports the command (SIM:CMD), the dashboard answers (SIM:ACK), and the endpoint confirms (ACK:CTRL).
    """
    gateway = Gateway({1: (0, 0), 2: (300, 0), 3: (600, 60), 4: (900, 0)}, {1: "C", 2: "R", 3: "R", 4: "E"}, seed)
    gateway.run(60)
    done = 0
    for i in range(count):
        gateway.receive("ble", f"SEND_NODE:4:CTRL:{i}:FWD:100")
        answered = confirmed = False
        for _ in range(100):
            for port, text in gateway.run(0.1):
                if port == "ble" and not answered and text.endswith(f"|SIM:CMD:{i}:FWD:100"):
                    answered = True
                    gateway.receive("ble", f"SEND_NODE:4:SIM:ACK:{i}")
                confirmed |= port == "ble" and text.endswith(f"|ACK:CTRL:CTRL:{i}:FWD:100")
        done += confirmed
    return done / count


def main():
    if len(sys.argv) > 1:
        import gateway
        network.FIRMWARE = gateway.FIRMWARE = os.path.join(os.path.abspath(sys.argv[1]), "toDevice")
    for name in NETWORKS:
        found = steady(name, range(1, 6))
        print(f"{name:20} beacons lost {found['beacons lost']:4.0%}, longest silence {found['longest silence']:4.0f} s, "
              f"messages delivered {found['delivered']:4.0%}")
    for name, case in (("link breaks", broken_link), ("node starts again", restart),
                       ("rover commands", rover_commands)):
        shares = [case(seed) for seed in range(1, 9)]
        print(f"{name:20} delivered {sum(shares) / 8:4.0%}, worst case {min(shares):4.0%}")


if __name__ == "__main__":
    main()
