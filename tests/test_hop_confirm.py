# SPDX-License-Identifier: MIT
"""Confirmation of each hop (HOP_CONFIRM) and penalty for weak links (LINK_MARGIN)."""

import os
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "toDevice"))

import mesh_core


class Clock:
    now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Radio:
    def __init__(self):
        self.sent, self.inbox = [], []

    def send(self, data, use_lbt=False):
        self.sent.append(bytes(data))
        return True

    def poll(self, timeout_ms=None):
        return self.inbox.pop(0) if self.inbox else None

    def rssi(self): return -80
    def snr(self): return 8.0


class HopConfirmTests(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(mesh_core, k) for k in ("time", "HOP_CONFIRM", "LINK_MARGIN")}
        self.clock = mesh_core.time = Clock()
        mesh_core.HOP_CONFIRM = True
        self.radio = Radio()
        self.mesh = mesh_core.MeshNetwork(1, self.radio, role="C")
        self.mesh.msg_id = 0  # otherwise a random number
        # Two ways to node 9: over 2, and over 3 with one more hop.
        now = self.clock.now
        self.mesh.neighbors.update(2, rssi=-80, now_s=now)
        self.mesh.neighbors.update(3, rssi=-80, now_s=now)
        self.mesh.routes.update(9, 2, 1, link_rssi=-80, now_s=now)
        for name in ("_last_hello", "_last_route", "_last_topo_sent", "_last_mgmt_tx"):
            setattr(self.mesh, name, now)

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(mesh_core, name, value)

    def run_silent(self, action, *args):
        with redirect_stdout(StringIO()):
            return action(*args)

    def receive(self, data):
        self.radio.inbox.append(data)
        self.run_silent(self.mesh.poll_radio)

    def data_packets(self):
        return [p for p in self.radio.sent if p.startswith(b"D:1:9:")]

    def repeat(self, times):
        for _ in range(times):
            self.clock.now += 1.0
            self.run_silent(self.mesh._repeat_unconfirmed, self.clock.now)

    def test_forwarding_by_the_next_node_confirms_the_hop(self):
        self.run_silent(self.mesh.send_data, 9, "F")
        self.receive(b"D:1:9:9:1:5:F")
        self.repeat(5)
        self.assertEqual(len(self.data_packets()), 1)

    def test_answer_of_the_last_node_confirms_the_hop(self):
        self.run_silent(self.mesh.send_data, 9, "F")
        self.receive(b"A:1:1")
        self.repeat(5)
        self.assertEqual(len(self.data_packets()), 1)

    def test_packet_is_repeated_and_then_sent_over_another_neighbour(self):
        self.run_silent(self.mesh.send_data, 9, "F")
        self.mesh.topo_tracker.feed(mesh_core.TopologyPacket(3, 1, {9: (-80, 5.0)}), self.clock.now)
        self.repeat(3)
        hops = [p.split(b":")[3] for p in self.data_packets()]
        self.assertEqual(hops, [b"2", b"2", b"2", b"3"])

    def test_returned_packet_goes_to_another_neighbour(self):
        self.run_silent(self.mesh.send_data, 9, "F")
        self.mesh.topo_tracker.feed(mesh_core.TopologyPacket(3, 1, {9: (-80, 5.0)}), self.clock.now)
        self.receive(b"D:1:9:1:1:5:F")  # node 2 would route over this node
        self.assertEqual(self.radio.sent[1:], [b"A:1:1", b"D:1:9:3:1:4:F"])

    def test_packet_without_a_route_is_never_confirmed(self):
        for _ in range(2):
            self.receive(b"D:5:77:1:7:5:F")
        self.assertEqual([p for p in self.radio.sent if p.startswith(b"A:")], [])

    def test_management_packets_are_not_confirmed(self):
        self.run_silent(self.mesh.send_data, 9, "WELCOME:C")
        self.repeat(5)
        self.assertEqual(len(self.data_packets()), 1)

    def test_neighbour_that_is_heard_again_is_used_at_once(self):
        self.run_silent(self.mesh.send_data, 9, "F")
        self.repeat(3)
        self.assertIn(2, self.mesh._avoid)
        self.receive(b"H:2:R:7:1,-80,8")
        self.assertNotIn(2, self.mesh._avoid)

    def test_silent_neighbour_is_better_than_none(self):
        self.mesh._avoid[2] = self.clock.now + 30
        self.assertEqual(self.run_silent(self.mesh._next_hop_for, 9), 2)

    def test_silent_neighbour_is_used_again_later(self):
        self.run_silent(self.mesh.send_data, 9, "F")
        self.repeat(3)
        self.assertIn(2, self.mesh._avoid)
        self.repeat(31)
        self.assertNotIn(2, self.mesh._avoid)

    def test_last_node_answers_and_repeats_the_answer_but_delivers_once(self):
        delivered = []
        self.mesh.endpoint = type("E", (), {"on_data": lambda s, p, m: delivered.append(p.payload)})()
        for _ in range(2):
            self.receive(b"D:9:1:1:7:5:F")
        self.assertEqual(self.radio.sent, [b"A:9:7", b"A:9:7"])
        self.assertEqual(delivered, ["F"])

    def test_nothing_changes_while_the_option_is_off(self):
        mesh_core.HOP_CONFIRM = False
        self.run_silent(self.mesh.send_data, 9, "F")
        self.repeat(5)
        self.receive(b"D:9:1:1:7:5:F")
        self.assertEqual(self.radio.sent, [b"D:1:9:2:1:6:F"])

    def test_weak_link_loses_against_a_longer_route(self):
        weak, longer = (1, -123), (3, -90)
        self.assertLess(mesh_core._route_score(*weak), mesh_core._route_score(*longer))
        mesh_core.LINK_MARGIN = True
        self.assertGreater(mesh_core._route_score(*weak), mesh_core._route_score(*longer))


if __name__ == "__main__":
    unittest.main()
