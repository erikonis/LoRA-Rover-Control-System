# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Erikas Kadiša

"""Multi-port serial monitor with timestamped output.

Example:
python tools/serial_monitor.py --ports COM5 COM8 --baud 115200 --log logs/run1.txt
"""

import argparse
import datetime
import threading
import time


def _open_serial(port, baud):
    try:
        import serial  # type: ignore
    except Exception as exc:
        raise RuntimeError("pyserial is required: pip install pyserial") from exc
    return serial.Serial(port=port, baudrate=baud, timeout=0.2)


def _reader(port, baud, stop_event, sink, logfile=None):
    ser = _open_serial(port, baud)
    try:
        while not stop_event.is_set():
            raw = ser.readline()
            if not raw:
                continue
            text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            now = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
            line = "[{0}] [{1}] {2}".format(now, port, text)
            sink(line)
            if logfile is not None:
                logfile.write(line + "\n")
                logfile.flush()
    finally:
        ser.close()


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Timestamped multi-port serial monitor")
    p.add_argument("--ports", nargs="+", required=True, help="Serial ports, e.g. COM5 COM8")
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--log", default=None, help="Optional log file path")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    stop_event = threading.Event()

    logfile = None
    if args.log:
        logfile = open(args.log, "a", encoding="utf-8")

    threads = []
    try:
        for port in args.ports:
            t = threading.Thread(
                target=_reader,
                args=(port, args.baud, stop_event, print, logfile),
                daemon=True,
            )
            t.start()
            threads.append(t)

        print("Monitoring ports: {0}".format(", ".join(args.ports)))
        print("Press Ctrl+C to stop.")
        while True:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        for t in threads:
            t.join(timeout=1.0)
        if logfile is not None:
            logfile.close()


if __name__ == "__main__":
    main()
