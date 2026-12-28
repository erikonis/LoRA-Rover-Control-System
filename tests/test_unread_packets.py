# SPDX-License-Identifier: MIT
"""A packet that arrived while the node was busy is not lost when the node sends."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "toDevice"))

import mesh_core


class Chip:
    """Like the radio chip, it holds one received packet and forgets it when it sends or starts to receive."""

    def __init__(self):
        self.waiting, self.rssi, self.sent = None, -999, []

    def arrive(self, data, rssi): self.waiting = (data, rssi)

    def recv_poll(self):
        if self.waiting is None: return None
        data, self.rssi = self.waiting
        self.waiting = None
        return data, 0

    def recv_start(self): self.waiting = None
    def getRSSI(self): return self.rssi
    def getSNR(self): return 5.0

    def send(self, data):
        self.waiting = None
        self.sent.append(data)


class Hardware:
    def __init__(self): self.lora = Chip()


class UnreadPacketTests(unittest.TestCase):
    def setUp(self):
        self.radio = mesh_core.RadioAdapter(Hardware())
        self.chip = self.radio.hardware.lora

    def test_packet_is_read_before_sending(self):
        self.chip.arrive(b"first", -80)
        self.radio.send(b"own")
        self.chip.arrive(b"second", -90)
        self.assertEqual([self.radio.poll(), self.radio.poll(), self.radio.poll()], [b"first", b"second", None])

    def test_signal_belongs_to_the_packet_that_is_processed(self):
        self.chip.arrive(b"first", -80)
        self.assertEqual(self.radio.poll(), b"first")
        self.chip.arrive(b"second", -90)
        self.radio.send(b"confirmation of the first")
        self.assertEqual(self.radio.rssi(), -80)
        self.assertEqual(self.radio.poll(), b"second")
        self.assertEqual(self.radio.rssi(), -90)

    def test_memory_is_limited(self):
        for i in range(mesh_core.UNREAD_MAX + 5):
            self.chip.arrive(b"%d" % i, -80)
            self.radio.send(b"own")
        self.assertEqual(len(self.radio._unread), mesh_core.UNREAD_MAX)


if __name__ == "__main__":
    unittest.main()
