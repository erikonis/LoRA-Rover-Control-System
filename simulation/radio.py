# SPDX-License-Identifier: MIT
"""Radio model: transmission time, signal strength, collisions, and a stand-in for the chip.

Parameters are those of the boards: 912 MHz, SF7, 125 kHz, coding rate 4/5, 22 dBm.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "toDevice"))
import sx1262  # noqa: E402

SYMBOL_S = 2 ** 7 / 125_000
PREAMBLE_SYMBOLS = 8 + 4.25
NOISE_FLOOR_DBM = -174 + 10 * math.log10(125_000) + 6  # thermal noise, 6 dB noise figure
SNR_LIMIT_DB = -7.5  # demodulation limit of SF7
CAPTURE_DB = 6  # a packet survives a later one that is weaker by this margin
LOCK_SYMBOLS = 5  # preamble symbols that a receiver needs


def airtime(length):
    """Transmission time of a packet of `length` bytes (Semtech AN1200.13, SF7, CR 4/5)."""
    symbols = 8 + max(0, math.ceil((8 * length - 4 * 7 + 28 + 16) / (4 * 7)) * 5)
    return (PREAMBLE_SYMBOLS + symbols) * SYMBOL_S


def path_loss_db(distance_m, exponent):
    """Log-distance model with free space up to one metre."""
    return 31.7 + 10 * exponent * math.log10(max(distance_m, 1))


class Transmission:
    __slots__ = ("sender", "start", "end", "data", "rssi")

    def __init__(self, sender, start, end, data, rssi):
        self.sender, self.start, self.end, self.data, self.rssi = sender, start, end, data, rssi


class Channel:
    """The air between the nodes. All nodes share one frequency."""

    def __init__(self, sim, link_rssi, fading_db=1.5):
        self.sim = sim
        self.link_rssi = link_rssi  # {sender: {receiver: mean dBm}}
        self.fading_db = fading_db
        self.recent = []
        self.counts = {"sent": 0, "received": 0, "collided": 0, "deaf": 0}

    @staticmethod
    def audible(rssi):
        return rssi - NOISE_FLOOR_DBM >= SNR_LIMIT_DB

    def busy(self, receiver):
        now = self.sim.now
        return any(t.start <= now < t.end and self.audible(t.rssi.get(receiver, -999))
                   for t in self.recent)

    def transmit(self, sender, data):
        now, rng = self.sim.now, self.sim.rng
        self.recent = [t for t in self.recent if t.end > now - 0.5]
        rssi = {node: mean + rng.gauss(0, self.fading_db)
                for node, mean in self.link_rssi[sender].items()}
        packet = Transmission(sender, now, now + airtime(len(data)), data, rssi)
        self.recent.append(packet)
        self.counts["sent"] += 1
        self.sim.at(packet.end, lambda: self._arrive(packet))
        return packet

    def _arrive(self, packet):
        for node, rssi in packet.rssi.items():
            if not self.audible(rssi):
                continue
            radio = self.sim.nodes[node].radio
            if not radio.heard_since(packet.start + (PREAMBLE_SYMBOLS - LOCK_SYMBOLS) * SYMBOL_S):
                self.counts["deaf"] += 1
            elif self._collides(packet, node, rssi):
                self.counts["collided"] += 1
            else:
                self.counts["received"] += 1
                self.sim.on_reception(packet, node)
                radio.deliver(packet.data, rssi, rssi - NOISE_FLOOR_DBM)

    def _collides(self, packet, node, rssi):
        for other in self.recent:
            if other is packet or other.end <= packet.start or other.start >= packet.end:
                continue
            level = other.rssi.get(node, -999)
            if not self.audible(level):
                continue
            # The receiver stays with the packet that came first. That packet is lost too if
            # the later one is not clearly weaker.
            if other.start <= packet.start or level > rssi - CAPTURE_DB:
                return True
        return False


class SimulatedRadio(sx1262.SX1262):
    """The driver of the boards, with the access to the chip replaced by the channel.

    `send_lbt`, `getRSSI` and `getSNR` are inherited, so they are the code of the boards.
    The behaviour of the chip that matters is kept: a node does not hear while it sends,
    checks the channel or waits for the next attempt, and a packet that has not been read is
    lost when the next one arrives or the node starts to send.
    """

    def __init__(self, sim, node_id):
        self.sim, self.node_id = sim, node_id
        self._sf = 7
        self._last_rssi, self._last_snr = -999, 0.0
        self._listening_since = None
        self._pending = None
        self.on = True
        self.airtime_s = 0.0

    def heard_since(self, moment):
        return self.on and self._listening_since is not None and self._listening_since <= moment

    def deliver(self, data, rssi, snr):
        self._pending = (data, rssi, snr)
        self.sim.nodes[self.node_id].wake()

    def recv_start(self, timeout_ms=0):
        self._pending = None
        self._listening_since = self.sim.now

    def recv_poll(self):
        if self._pending is None:
            return None
        data, self._last_rssi, self._last_snr = self._pending
        self._pending = None
        return data, 0

    def _stop_listening(self):
        self._pending = None
        self._listening_since = None

    def send(self, data, timeout_ms=5000):
        self._stop_listening()
        packet = self.sim.channel.transmit(self.node_id, bytes(data))
        self.airtime_s += packet.end - packet.start
        self.sim.on_transmission(packet)
        self.sim.sleep(packet.end - packet.start)

    def cad(self, timeout_ms=250):
        self._stop_listening()
        self.sim.sleep(2 * SYMBOL_S)
        return self.sim.channel.busy(self.node_id)

    def set_sf(self, sf):
        self._sf = sf
