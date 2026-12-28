# SPDX-License-Identifier: MIT
"""Measures delivery, delay, use of the channel and recovery. Writes results/*.json.

    python experiments.py size       networks of 5 to 25 nodes, four ways to deliver
    python experiments.py failure    a relay on the path is switched off
    python experiments.py key        cost of the protection with a key (NETWORK_KEY)
"""

import json
import os
import statistics
import sys
from multiprocessing import Pool

from network import Simulation, random_positions

RESULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
CONTROLLER = 1
MAX_HOPS = 5  # limit of the route advertisements
SETTLE_S = 300  # time to find the routes before the first message
MESSAGE_GAP_S = 5
PROCESSES = 3

SIZES = (5, 10, 15, 20, 25)
NETWORKS = 10
ROUTED = ("signal", "hops", "confirmed", "reliable", "calm")
METHODS = ROUTED + ("flood", "plain flood")
PROTECTED = "confirmed, key"
KEY_SIZES = (5, 10, 15)


def usable_network(count, number):
    """The `number`-th random network in which every node is within five reliable hops."""
    attempt, found = 0, -1
    while True:
        seed = f"{count}-{attempt}"
        positions = random_positions(count, seed)
        roles = {n: "C" if n == CONTROLLER else "R" for n in positions}
        sim = Simulation(positions, roles, seed)
        hops = sim.hops_from(CONTROLLER)
        if len(hops) == count and max(hops.values()) <= MAX_HOPS:
            found += 1
            if found == number:
                return sim, hops
        attempt += 1


def configure(sim, method):
    """Select how messages are delivered.

    signal, hops   the two routing modes, without confirmation. Up to commit ecf8566 this was the submitted firmware.
    confirmed      signal, and every hop is confirmed (HOP_CONFIRM)
    reliable       confirmed, and weak links are avoided (LINK_MARGIN)
    calm           reliable, and an unstable network keeps the beacon intervals of a normal one
    flood          only the broadcast of the firmware, without hello packets and routes
    plain flood    the same, but every node repeats every packet once
    confirmed, key confirmed, and every packet carries a counter and a tag
    """
    protected = method == PROTECTED
    for node in sim.nodes.values():
        node.firmware.ROUTING_MODE = {"hops": 1}.get(method, 2)
        node.firmware.HOP_CONFIRM = protected or method in ("confirmed", "reliable", "calm")
        node.firmware.NETWORK_KEY = "key of the simulation" if protected else None
        node.firmware.LINK_MARGIN = method in ("reliable", "calm")
        if method == "calm":
            calm_beacons(node.firmware)
        node.beacons = is_routed(method)
        if method == "plain flood":
            node.firmware._relay_probability = lambda rssi: 1.0


def is_routed(method):
    return method in ROUTED or method == PROTECTED


def calm_beacons(firmware):
    intervals = firmware.MODE_INTERVALS
    intervals[firmware.MODE_ACTIVE] = intervals[firmware.MODE_NORMAL]


def send(mesh, destination, text, method):
    if is_routed(method):
        mesh.send_data(destination, text, allow_dtn=False)
        return
    mesh.msg_id = (mesh.msg_id + 1) & 0xFF
    mesh.data_cache.mark((mesh.node_id, mesh.msg_id))
    mesh.radio.send(mesh.codec.encode_data(mesh.node_id, destination, 0, mesh.msg_id, 6, text),
                    use_lbt=True)


def size_run(task):
    count, number, method = task
    sim, hops = usable_network(count, number)
    configure(sim, method)
    arrived, use = {}, {"H": 0.0, "R": 0.0, "management": 0.0, "message": 0.0}

    def on_delivery(node, packet):
        if packet.payload.startswith("S:"):
            arrived.setdefault(packet.payload, sim.now)

    def on_transmission(packet):
        kind = chr(packet.data[0])
        if kind == "A":
            kind = "message"
        elif kind == "D":
            kind = "message" if packet.data.split(b":", 6)[6].startswith(b"S:") else "management"
        use[kind] += packet.end - packet.start

    sim.on_delivery = on_delivery
    sim.run_until(SETTLE_S)
    sim.on_transmission = on_transmission
    destinations = [n for n in sim.nodes if n != CONTROLLER] * 2
    messages = []
    start = sim.now
    for i, destination in enumerate(destinations):
        text, sent = f"S:{i}", sim.now
        sim.nodes[CONTROLLER].call(lambda mesh: send(mesh, destination, text, method))
        sim.run_until(sent + MESSAGE_GAP_S)
        messages.append({"hops": hops[destination], "sent": sent, "text": text})
    sim.run_until(sim.now + 10)
    return {
        "nodes": count, "network": number, "method": method,
        "airtime": {k: v / (sim.now - start) for k, v in use.items()},
        "messages": [[m["hops"], round(arrived[m["text"]] - m["sent"], 3)
                      if m["text"] in arrived else None] for m in messages],
    }


def failure_run(task):
    """Switch off the first relay of a working route and wait until messages arrive again."""
    count, number, method = task
    sim, hops = usable_network(count, number)
    configure(sim, method)
    arrived, last_relay = {}, {}
    sim.on_delivery = lambda node, packet: arrived.setdefault((node, packet.payload), sim.now)

    def on_transmission(packet):
        parts = packet.data.decode().split(":")
        if parts[0] == "D" and parts[6:7] == ["S"] and packet.sender != CONTROLLER:
            last_relay.setdefault(int(parts[7]), []).append(packet.sender)

    sim.on_transmission = on_transmission
    sim.run_until(SETTLE_S)
    counter = 0

    def message(destination, gap):
        nonlocal counter
        counter += 1
        text = f"S:{counter}"
        sim.nodes[CONTROLLER].call(lambda mesh: send(mesh, destination, text, method))
        sim.run_until(sim.now + gap)
        return (destination, text) in arrived

    # Of the nodes that need a relay, take the first with a route that works.
    for destination in sorted(hops, key=lambda n: (-hops[n], n)):
        if hops[destination] < 2:
            break
        works = [message(destination, 3) for _ in range(5)]
        relays = last_relay.get(counter, [])
        if sum(works) >= 4 and works[-1] and relays:
            relay = relays[0]
            if destination in sim.hops_from(CONTROLLER, without={relay}):
                break
    else:
        return None
    if hops[destination] < 2:
        return None
    sim.nodes[relay].switch_off()
    failed_at = sim.now
    sent = []
    while sim.now < failed_at + 300:
        sent.append((f"S:{counter + 1}", sim.now))
        message(destination, 3)
    sim.run_until(sim.now + 10)
    outcomes = [[round(moment - failed_at, 1),
                 round(arrived[destination, text] - moment, 3)
                 if (destination, text) in arrived else None] for text, moment in sent]
    first = min((moment + delay for moment, delay in outcomes if delay is not None), default=None)
    return {"nodes": count, "network": number, "method": method, "hops": hops[destination],
            "first": first, "outcomes": outcomes}


def run_all(function, tasks, name):
    results = []
    with Pool(PROCESSES) as pool:
        for result in pool.imap_unordered(function, tasks, chunksize=1):
            if result:
                results.append(result)
    results.sort(key=lambda r: (r["method"], r["nodes"], r["network"]))
    with open(os.path.join(RESULTS, name), "w") as file:
        json.dump(results, file, separators=(",", ":"))
    return results


def print_size(results, sizes=SIZES, methods=METHODS):
    print("nodes  method          delivered  median delay   share of time sent, sum over all nodes")
    for count in sizes:
        for method in methods:
            rows = [r for r in results if (r["nodes"], r["method"]) == (count, method)]
            delays = [m[1] for r in rows for m in r["messages"]]
            ok = [d for d in delays if d is not None]
            air = statistics.mean(sum(r["airtime"].values()) for r in rows)
            print(f"{count:5}  {method:14}  {len(ok) / len(delays):8.0%}  "
                  f"{statistics.median(ok) * 1000 if ok else 0:9.0f} ms   {air:.0%}")


def print_failure(results):
    for method in ROUTED:
        # Only networks in which every method had a working route before the failure.
        rows = [r for r in results if r["method"] == method and all(
            any((o["method"], o["network"]) == (m, r["network"]) for o in results)
            for m in ROUTED)]
        times = sorted(r["first"] if r["first"] is not None else 300 for r in rows)
        share = statistics.mean(d is not None for r in rows for _, d in r["outcomes"])
        print(f"{method:10} {len(rows)} networks, {share:.0%} delivered in the 5 minutes after it, first delivery after the failure: median "
              f"{statistics.median(times):.0f} s, from {times[0]:.0f} to {times[-1]:.0f} s")


def main():
    if sys.argv[1] == "size":
        tasks = [(c, n, m) for c in reversed(SIZES) for n in range(NETWORKS) for m in METHODS]
        print_size(run_all(size_run, tasks, "size.json"))
    elif sys.argv[1] == "key":
        methods = ("confirmed", PROTECTED)
        tasks = [(c, n, m) for c in reversed(KEY_SIZES) for n in range(NETWORKS) for m in methods]
        print_size(run_all(size_run, tasks, "key.json"), KEY_SIZES, methods)
    else:
        tasks = [(12, n, m) for n in range(24) for m in ROUTED]
        print_failure(run_all(failure_run, tasks, "failure.json"))


if __name__ == "__main__":
    main()
