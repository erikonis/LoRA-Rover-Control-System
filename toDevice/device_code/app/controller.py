# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Erikas Kadiša

from app.base import BaseApp
from net.forwarder import Forwarder
from net.neighbor_table import NeighborTable
from net.sf_controller import SFController
from protocol.packets import PACKET_TYPE_TO_ID, PacketHeader, decode_packet, decode_typed_payload
from support.serial_console import read_command_line
from support.status_led import StatusLed
from support.timebase import ticks_ms
from support.logger import get_logger


class ControllerApp(BaseApp):
    """Controller role behavior: send commands and consume rover responses."""

    def __init__(self, radio, logger):
        super().__init__(radio, logger)
        self.forwarder = None
        self.node_id = 0
        self.target_id = 2
        self.next_seq = 1
        self.auto_heartbeat = False
        self.heartbeat_interval_ms = 1000
        self.last_heartbeat_ms = 0
        self.received_messages = []
        self.neighbors = None
        self.sf_controller = SFController(n_up=2, n_down=4, cooldown_ms=5000)
        self._fwd_log_idx = 0
        self._last_seq_by_src = {}
        self._link_established = False
        self._status_led = StatusLed(logger=logger, blink_interval_ms=250)

    def setup(self, runtime):
        super().setup(runtime)
        self.node_id = int(runtime.node_id)
        self.forwarder = Forwarder(node_id=self.node_id)
        self.neighbors = NeighborTable(capacity=16)
        self.last_heartbeat_ms = int(ticks_ms())
        self.auto_heartbeat = True
        self._status_led.initialize()

    def set_target(self, node_id):
        self.target_id = int(node_id)

    def _next_sequence(self):
        seq = self.next_seq
        self.next_seq += 1
        if self.next_seq > 0xFFFF:
            self.next_seq = 1
        return seq

    def queue_command(self, command, args=None, dst=None, requires_ack=True, ttl=4):
        args = args or []
        dst = self.target_id if dst is None else int(dst)
        cmd = str(command).strip().upper()
        text = cmd if not args else cmd + " " + " ".join(str(v) for v in args)

        header = PacketHeader(
            src=self.node_id,
            dst=dst,
            prev_hop=self.node_id,
            next_hop=dst,
            seq=self._next_sequence(),
            packet_type="DATA",
            ttl=int(ttl),
            flags=0,
            sf=int(getattr(self.radio, "spreading_factor", 9)),
        )
        return self.forwarder.queue_outbound(header, payload_fields=text.encode("utf-8"), requires_ack=requires_ack)

    def _handle_local_data(self, header, payload):
        typed = decode_typed_payload("DATA", payload)
        data = typed.get("data", b"")
        try:
            text = data.decode("utf-8", errors="ignore")
        except Exception:
            text = ""
        row = {"src": int(header.src), "seq": int(header.seq), "text": text}
        self.received_messages.append(row)
        self.logger.info("Controller RX DATA src=%s seq=%s text=%s", row["src"], row["seq"], row["text"])

    def _flush_forwarder_logs(self):
        rows = self.forwarder.logs
        while self._fwd_log_idx < len(rows):
            row = rows[self._fwd_log_idx]
            self._fwd_log_idx += 1
            self.logger.info("FWD %s", row)

    def _update_link_metrics(self, header, now_ms):
        if self.neighbors is None:
            return None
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
            # Gap indicates likely missed packets, lowering inferred PDR.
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
            self.logger.warn("Controller dropped invalid packet")
            return

        result = self.forwarder.process_incoming(header, payload)

        if int(header.src) == int(self.target_id):
            if header.type == PACKET_TYPE_TO_ID["ACK"] and result["consumed"]:
                if not self._link_established:
                    self._link_established = True
                    self.logger.info("Controller link established with node=%s", self.target_id)
            elif header.type == PACKET_TYPE_TO_ID["DATA"]:
                if not self._link_established:
                    self._link_established = True
                    self.logger.info("Controller link established with node=%s", self.target_id)

        entry = self._update_link_metrics(header, now_ms)
        if entry is not None:
            action = self.sf_controller.suggest(entry, now_ms=now_ms)
            if self.sf_controller.apply_suggestion(entry, action, now_ms=now_ms):
                self.radio.set_spreading_factor(entry.current_sf)
                self.logger.info("SF update src=%s action=%s new_sf=%s", header.src, action["reason"], entry.current_sf)
        if header.dst != self.node_id:
            return

        if header.type == PACKET_TYPE_TO_ID["DATA"]:
            self._handle_local_data(header, payload)
        elif header.type == PACKET_TYPE_TO_ID["METRIC"]:
            self.logger.info("Controller RX METRIC src=%s seq=%s", header.src, header.seq)
        elif header.type == PACKET_TYPE_TO_ID["ACK"] and result["consumed"]:
            self.logger.info("Controller RX ACK src=%s seq=%s", header.src, header.seq)

    def _handle_console_command(self, line):
        raw = str(line).strip()
        if not raw:
            return
        upper = raw.upper()

        if upper == "STATUS":
            self.logger.info(
                "Controller status node=%s target=%s link=%s heartbeat=%s",
                self.node_id,
                self.target_id,
                self._link_established,
                self.auto_heartbeat,
            )
            return

        if upper.startswith("TARGET:"):
            try:
                value = int(raw.split(":", 1)[1].strip(), 0)
            except ValueError:
                self.logger.warn("Invalid TARGET command: %s", raw)
                return
            self.set_target(value)
            self._link_established = False
            self.logger.info("Controller target set to node=%s", self.target_id)
            return

        if upper.startswith("HEARTBEAT:"):
            state = raw.split(":", 1)[1].strip().upper()
            if state in ("ON", "1", "TRUE"):
                self.auto_heartbeat = True
                self.logger.info("Controller heartbeat enabled")
            elif state in ("OFF", "0", "FALSE"):
                self.auto_heartbeat = False
                self.logger.info("Controller heartbeat disabled")
            else:
                self.logger.warn("Invalid HEARTBEAT value: %s", state)
            return

        if upper.startswith("SEND:"):
            body = raw.split(":", 1)[1].strip()
            if not body:
                self.logger.warn("SEND requires payload")
                return
            parts = body.split()
            ok = self.queue_command(parts[0], args=parts[1:], dst=self.target_id, requires_ack=True)
            self.logger.info("Controller SEND queued=%s cmd=%s", ok, body)
            return

        self.logger.warn("Unknown console command: %s", raw)

    def tick(self):
        logger = get_logger("main")
        logger.info("Entered tick")
        now_ms = int(ticks_ms())
        line = read_command_line()
        if line is not None:
            self.logger.info("Controller console RX: %s", line)
            self._handle_console_command(line)

        if self.auto_heartbeat and (now_ms - int(self.last_heartbeat_ms)) >= self.heartbeat_interval_ms:
            self.queue_command("HEARTBEAT", dst=self.target_id, requires_ack=False)
            self.last_heartbeat_ms = now_ms

        self.forwarder.process_tick(self.radio, now_ms=now_ms)
        self._flush_forwarder_logs()
        self._status_led.tick(now_ms=now_ms, connected=self._link_established)
