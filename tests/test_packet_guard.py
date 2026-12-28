# SPDX-License-Identifier: MIT
"""Protection of packets with a shared key (NETWORK_KEY)."""

import hashlib
import hmac
import os
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "toDevice"))

import mesh_core

KEY = "a key only for tests"
COMMAND = b"D:1:3:3:17:6:SERVO:90"


class Air:
    """The driver of the radio. Keeps what was sent and hands over what is put in `inbox`."""

    def __init__(self):
        self.sent, self.inbox = [], []

    def send(self, data): self.sent.append(bytes(data))
    def recv_poll(self): return (self.inbox.pop(0), 0) if self.inbox else None
    def getRSSI(self): return -80
    def getSNR(self): return 8.0


class Hardware:
    def __init__(self): self.lora = Air()


class Endpoint(mesh_core.BaseEndpoint):
    def __init__(self): self.received = []
    def on_data(self, packet, mesh): self.received.append(packet.payload)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.sender, self.receiver = (mesh_core.PacketGuard(KEY, n) for n in (1, 3))

    def test_tag_is_the_start_of_hmac_sha256(self):
        for key in (KEY, "k" * 64, "k" * 100):
            sealed = mesh_core.PacketGuard(key, 1).seal(COMMAND)
            expected = hmac.new(key.encode(), sealed[:-4], hashlib.sha256).digest()[:4]
            self.assertEqual(sealed[-4:], expected)

    def test_genuine_packets_arrive_unchanged(self):
        for _ in range(3):
            self.assertEqual(self.receiver.open(self.sender.seal(COMMAND)), COMMAND)

    def test_every_changed_bit_is_noticed(self):
        sealed = self.sender.seal(COMMAND)
        for i in range(len(sealed) * 8):
            changed = bytearray(sealed)
            changed[i // 8] ^= 1 << i % 8
            self.assertIsNone(self.receiver.open(changed))
        self.assertEqual(self.receiver.open(sealed), COMMAND)

    def test_repeated_and_older_packets_are_rejected(self):
        first, second = self.sender.seal(COMMAND), self.sender.seal(COMMAND)
        self.assertEqual(self.receiver.open(second), COMMAND)
        self.assertIsNone(self.receiver.open(second))
        self.assertIsNone(self.receiver.open(first))

    def test_senders_are_counted_separately(self):
        for _ in range(5):
            self.receiver.open(self.sender.seal(COMMAND))
        self.assertEqual(self.receiver.open(mesh_core.PacketGuard(KEY, 2).seal(COMMAND)), COMMAND)

    def test_own_plain_and_foreign_packets_are_rejected(self):
        self.assertIsNone(self.sender.open(self.sender.seal(COMMAND)))
        self.assertIsNone(self.receiver.open(COMMAND))
        self.assertIsNone(self.receiver.open(b""))
        self.assertIsNone(self.receiver.open(mesh_core.PacketGuard("another key, also long", 1).seal(COMMAND)))

    def test_short_key_is_refused(self):
        with self.assertRaises(ValueError):
            mesh_core.PacketGuard("short", 1)


class CounterTests(unittest.TestCase):
    def test_numbers_never_repeat_after_a_restart(self):
        memory, used = bytearray(b"\xff" * 16), []
        for packets in (3, 0, mesh_core.COUNTER_BLOCK + 2, 1):
            counter = mesh_core.PacketCounter(memory)
            used += [counter.take() for _ in range(packets)]
        self.assertEqual(used, sorted(set(used)))
        self.assertEqual(bytes(memory[7:]), b"\xff" * 9)

    def test_memory_is_written_once_for_each_block(self):
        class Memory(bytearray):
            writes = 0

            def __setitem__(self, place, value):
                self.writes += 1
                super().__setitem__(place, value)

        memory = Memory(16)
        counter = mesh_core.PacketCounter(memory)
        for _ in range(2 * mesh_core.COUNTER_BLOCK):
            counter.take()
        self.assertEqual(memory.writes, 2)


class MeshTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, mesh_core, "NETWORK_KEY", mesh_core.NETWORK_KEY)

    def node(self, node_id, key):
        mesh_core.NETWORK_KEY = key
        hardware = Hardware()
        return mesh_core.MeshNetwork(node_id, mesh_core.RadioAdapter(hardware), Endpoint()), hardware.lora

    def deliver(self, mesh, air, data):
        air.inbox.append(data)
        with redirect_stdout(StringIO()):
            mesh.poll_radio()
        return mesh.endpoint.received

    def test_command_is_executed_once_and_a_forged_one_never(self):
        controller, air = self.node(1, KEY)
        controller.radio.send(COMMAND)
        sealed = air.sent[-1]
        rover, radio = self.node(3, KEY)
        self.assertEqual(self.deliver(rover, radio, COMMAND), [])
        self.assertEqual(self.deliver(rover, radio, sealed), ["SERVO:90"])
        rover.data_cache = mesh_core.DedupCache()  # as after 60 other packets
        self.assertEqual(self.deliver(rover, radio, sealed), ["SERVO:90"])

    def test_forged_beacon_changes_no_table(self):
        rover, radio = self.node(3, KEY)
        self.deliver(rover, radio, b"H:2:R:7")
        self.deliver(rover, radio, b"R:1:2:42:1")
        self.assertFalse(rover.neighbors.has(2))
        self.assertIsNone(rover.routes.get(1))

    def test_without_a_key_nothing_changes(self):
        mesh, air = self.node(3, None)
        mesh.radio.send(b"H:3:R:7")
        self.assertEqual(air.sent, [b"H:3:R:7"])
        self.assertEqual(self.deliver(mesh, air, COMMAND), ["SERVO:90"])


if __name__ == "__main__":
    unittest.main()
