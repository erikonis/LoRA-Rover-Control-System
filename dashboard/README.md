# Dashboard

Browser control panel for the LoRa mesh network. Four tabs: **connect**, **mesh**, **serial**, and **control**.

For full documentation, see [docs/dashboard.md](../docs/dashboard.md).

## Quick start

```bash
python -m http.server 8000
# open http://localhost:8000/dashboard/
```

A double click on `dashboard/index.html` also works, except for flashing: the browser does not let a local file read the
firmware.

## Requirements

- Chrome or Edge (Web Bluetooth, Web Serial, and the File System Access API for flashing)
- Boards must be flashed with firmware from `toDevice/` before connecting
