# Dashboard

Browser control panel for the LoRa mesh network. Four tabs: **connect**, **mesh**, **serial**, and **control**.

No server required — open `dashboard/index.html` directly in Chrome or Edge.

For full documentation, see [docs/dashboard.md](../docs/dashboard.md).

## Quick start

```bash
python -m http.server 8000
# open http://localhost:8000/dashboard/
```

Or just double-click `dashboard/index.html` in Chrome.

## Requirements

- Chrome or Edge (requires File System Access API for flashing)
- Boards must be flashed with firmware from `toDevice/` before connecting
