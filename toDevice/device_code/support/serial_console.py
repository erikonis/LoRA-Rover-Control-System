# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Erikas Kadiša

"""Non-blocking serial command helper for interactive controller input."""


_LINE_BUFFER = ""
_DATA_BUFFER = ""


def _extract_line_from_buffer(buf):
    for sep in ("\r", "\n"):
        idx = buf.find(sep)
        if idx >= 0:
            line = buf[:idx].strip()
            rest = buf[idx + 1 :]
            # Drop paired CRLF/LFCR second char if present.
            if rest.startswith("\n") or rest.startswith("\r"):
                rest = rest[1:]
            return (line if line else None), rest
    return None, buf


def _read_from_usb_cdc_data():
    global _DATA_BUFFER
    try:
        import usb_cdc  # type: ignore

        data_port = getattr(usb_cdc, "data", None)
        if data_port is None:
            return None
        waiting = int(getattr(data_port, "in_waiting", 0))
        if waiting <= 0:
            return None

        raw = data_port.read(waiting)
        if not raw:
            return None
        chunk = raw.decode("utf-8", errors="ignore")
        _DATA_BUFFER += chunk

        line, rest = _extract_line_from_buffer(_DATA_BUFFER)
        _DATA_BUFFER = rest
        if line is not None:
            return line

        # If sender pushes one-shot text without terminator, treat it as a command.
        if _DATA_BUFFER.strip():
            line = _DATA_BUFFER.strip()
            _DATA_BUFFER = ""
            return line
        return None
    except Exception:
        return None


def read_command_line():
    """Return one console line when available, else None.

    CircuitPython path uses supervisor.runtime.serial_bytes_available.
    In host/unit-test environments this safely returns None.
    """
    global _LINE_BUFFER

    line = _read_from_usb_cdc_data()
    if line is not None:
        return line

    try:
        import supervisor  # type: ignore
        import sys

        available = int(getattr(supervisor.runtime, "serial_bytes_available", 0))
        if available <= 0:
            return None

        while int(getattr(supervisor.runtime, "serial_bytes_available", 0)) > 0:
            ch = sys.stdin.read(1)
            if not ch:
                break
            if ch in ("\r", "\n"):
                line = _LINE_BUFFER.strip()
                _LINE_BUFFER = ""
                return line if line else None
            _LINE_BUFFER += ch

        # Some serial tools send a one-shot command without newline.
        # If bytes were drained and buffer has content, treat it as a full command.
        if _LINE_BUFFER:
            line = _LINE_BUFFER.strip()
            _LINE_BUFFER = ""
            return line if line else None

        return None
    except Exception:
        return None