# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Erikas Kadiša

from app.base import BaseApp
from net.forwarder import Forwarder
from net.neighbor_table import NeighborTable
from net.sf_controller import SFController
from protocol.packets import PACKET_TYPE_TO_ID, decode_packet
from support.timebase import ticks_ms


class RelayApp(BaseApp):
    """Relay role behavior: decode, suppress duplicates, and forward traffic."""

    def __init__(self, radio, logger):
        super().__init__(radio, logger)
        self.forwarder = None
        self.node_id = 0
        self.local_rx = []
        self.neighbors = None
        self.sf_controller = SFController(n_up=2, n_down=4, cooldown_ms=5000)
        self._fwd_log_idx = 0
        self._last_seq_by_src = {}

    def setup(self, runtime):
        super().setup(runtime)
        self.node_id = int(runtime.node_id)
        self.forwarder = Forwarder(node_id=self.node_id)
        self.neighbors = NeighborTable(capacity=16)

    def _flush_forwarder_logs(self):
        rows = self.forwarder.logs
        while self._fwd_log_idx < len(rows):
            row = rows[self._fwd_log_idx]
            self._fwd_log_idx += 1
            self.logger.info("FWD %s", row)

    def _update_link_metrics(self, header, now_ms):
        get_rssi = getattr(self.radio, "get_rssi", None)
        get_snr = getattr(self.radio, "get_snr", None)
        rssi = get_rssi() if callable(get_rssi) else None
        snr = get_snr() if callable(get_snr) else None
        entry = self.neighbors.update_link_sample(
            header.src,
            rssi_dbm=rssi,
            snr_db=snr,
            delivered=True,
            retries=0,
            airtime_ms=0.0,
            queue_delay_ms=0.0,
            now_ms=now_ms,
        )
        last = self._last_seq_by_src.get(int(header.src))
        if last is not None and int(header.seq) > int(last) + 1:
            gap = int(header.seq) - int(last) - 1
            for _ in range(min(gap, 8)):
                entry.record_tx(False, retries=0, now_ms=now_ms)
        self._last_seq_by_src[int(header.src)] = int(header.seq)
        return entry

    def on_packet(self, packet):
        now_ms = int(ticks_ms())
        try:
            header, payload = decode_packet(packet)
        except Exception:
            self.logger.warn("Relay dropped invalid packet")
            return

        result = self.forwarder.process_incoming(header, payload)
        if not result["duplicate"]:
            entry = self._update_link_metrics(header, now_ms)
            action = self.sf_controller.suggest(entry, now_ms=now_ms)
            if self.sf_controller.apply_suggestion(entry, action, now_ms=now_ms):
                self.radio.set_spreading_factor(entry.current_sf)
                self.logger.info("SF update src=%s action=%s new_sf=%s", header.src, action["reason"], entry.current_sf)
        if result["duplicate"]:
            self.logger.warn("Relay duplicate src=%s seq=%s", header.src, header.seq)
            return

        if header.dst == self.node_id and header.type != PACKET_TYPE_TO_ID["ACK"]:
            self.local_rx.append({"src": int(header.src), "seq": int(header.seq), "type": int(header.type)})
            self.logger.info("Relay local consume src=%s seq=%s", header.src, header.seq)

    def tick(self):
        self.forwarder.process_tick(self.radio, now_ms=int(ticks_ms()))
        self._flush_forwarder_logs()
