MeshCore LAN GUI (PySide6)

Connects to a MeshCore companion node over TCP (default port 5000).

Install:
  python -m venv venv
  source venv/bin/activate
  pip install -r requirements.txt

Run:
  python app.py

Notes:
- Message history is persisted in SQLite under ~/.config/meshcore_lan_gui/messages.sqlite by default.
- Telemetry modes and advert location policy can be changed under Settings.

Settings tabs:
 - Radio: set frequency/bandwidth/SF/CR, TX power, and send adverts (zero-hop or flood).
 - Location & Telemetry: latitude/longitude, sharing policy, and telemetry mode bits.
 - Channels: configure channel names + 16-byte secrets (PSK) and apply to device.
 - Keys: set device PIN, export device private key (if enabled), and local key generation/import/export.
