# Dashboard

Browser control panel for the LoRa mesh network. Four tabs: **Connect**, **Mesh**, **Serial**, and **Rover**.

For full documentation, see [docs/dashboard.md](../docs/dashboard.md).

## Quick start

```bash
python -m http.server 8000
# open http://localhost:8000/dashboard/
```

A double click on `dashboard/index.html` also works, except for flashing: the browser does not let a local file read the
firmware.

**Try it without boards** on the first tab starts a demo: six simulated nodes run the firmware of `toDevice/` in the page
(`demo.js`, `demo.py` and `greenlet.py`, with [Pyodide](https://pyodide.org)). It needs Chrome or Edge 137 or newer.

## Requirements

- Chrome or Edge (Web Bluetooth, Web Serial, and the File System Access API for flashing)
- Boards must be flashed with firmware from `toDevice/` before connecting
