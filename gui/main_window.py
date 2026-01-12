\
from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import math

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6 import QtCore, QtWidgets, QtGui

from core.config_io import AppConfig, load_config, save_config, merge_self_info_into_config
from core.mesh_worker import MeshWorker
from core.store import MessageStore
from gui.chat_widget import ChatWidget, ChatLine
from gui.settings_widget import SettingsWidget


PUBLIC_CHANNEL_ID = "channel:0"


def chat_id_for_dm(pubkey: str) -> str:
    return f"dm:{pubkey}"


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    # Earth radius (km)
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return r * c


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("MeshCore LAN GUI")

        self.cfg: AppConfig = load_config()
        self.store = MessageStore(self.cfg.db_path)

        self.worker = MeshWorker()
        self.worker.sig_log.connect(self._log)
        self.worker.sig_error.connect(self._err)
        self.worker.sig_connected.connect(self._on_connected)
        self.worker.sig_disconnected.connect(self._on_disconnected)
        self.worker.sig_contacts.connect(self._on_contacts)
        self.worker.sig_message.connect(self._on_message)
        self.worker.sig_self_info.connect(self._on_self_info)
        self.worker.sig_private_key.connect(self._on_private_key)
        self.worker.sig_channel.connect(self._on_channel_info)

        # UI elements
        self._host = QtWidgets.QLineEdit(self.cfg.host)
        self._port = QtWidgets.QSpinBox(); self._port.setRange(1, 65535); self._port.setValue(int(self.cfg.port))
        self._btn_conn = QtWidgets.QPushButton("Connect")
        self._btn_conn.clicked.connect(self._toggle_connect)

        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Host:"))
        top.addWidget(self._host, 1)
        top.addWidget(QtWidgets.QLabel("Port:"))
        top.addWidget(self._port)
        top.addWidget(self._btn_conn)

        self._contacts = QtWidgets.QListWidget()
        self._contacts.itemSelectionChanged.connect(self._on_select_contact)

        self._channels = QtWidgets.QListWidget()
        self._rebuild_channel_sidebar()
        self._channels.itemSelectionChanged.connect(self._on_select_channel)
        self._channels.setCurrentRow(0)

        self._chat = ChatWidget()
        self._chat.sendRequested.connect(self._send_current_chat)

        self._settings = SettingsWidget()
        self._settings.set_from_config(self.cfg)
        self._settings.applyRadioRequested.connect(self._apply_radio)
        self._settings.applyTxPowerRequested.connect(self._apply_tx_power)
        self._settings.sendAdvertRequested.connect(self.worker.send_advert)
        self._settings.applyAdvertLocRequested.connect(self._apply_advert_loc)
        self._settings.applyTelemetryModesRequested.connect(self._apply_telemetry_modes)
        self._settings.exportPrivateKeyRequested.connect(self.worker.export_private_key)
        self._settings.setDevicePinRequested.connect(self._apply_device_pin)
        self._settings.applyNameRequested.connect(self._apply_device_name)
        self._settings.channelsChanged.connect(self._on_channels_changed)
        self._settings.channelApplyRequested.connect(self._apply_channel)
        self._settings.localKeysChanged.connect(self._on_local_keys_changed)

        self._log_view = QtWidgets.QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setMaximumBlockCount(5000)

        # Layout
        left_tabs = QtWidgets.QTabWidget()
        left_tabs.addTab(self._channels, "Channels")
        left_tabs.addTab(self._contacts, "Contacts")
        left_tabs.setTabPosition(QtWidgets.QTabWidget.North)
        left_tabs.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Expanding)
        left_tabs.setMinimumWidth(300)

        right_tabs = QtWidgets.QTabWidget()
        right_tabs.addTab(self._chat, "Chat")
        right_tabs.addTab(self._settings, "Settings")
        right_tabs.addTab(self._log_view, "Log")

        split = QtWidgets.QSplitter()
        split.addWidget(left_tabs)
        split.addWidget(right_tabs)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)

        center = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(center)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        self.setCentralWidget(center)

        self._contacts_map: Dict[str, Dict[str, Any]] = {}  # pubkey -> contact dict
        self._self_info: Dict[str, Any] = {}

        # Ensure default public chat selected
        self._select_chat(PUBLIC_CHANNEL_ID, title="Public")

        self._build_menu()

    def closeEvent(self, event) -> None:
        try:
            self.cfg.host = self._host.text().strip()
            self.cfg.port = int(self._port.value())
            # Persist latest UI values from Settings
            try:
                patch = self._settings.get_current_values()
                for k, v in patch.items():
                    if hasattr(self.cfg, k):
                        setattr(self.cfg, k, v)
            except Exception:
                pass
            save_config(self.cfg)
        finally:
            self.store.close()
        return super().closeEvent(event)

    # ---------- menu ----------
    def _build_menu(self) -> None:
        m = self.menuBar().addMenu("File")
        act_save = QtGui.QAction("Save config", self)
        act_save.triggered.connect(lambda: self._save_cfg_prompt())
        m.addAction(act_save)

        act_load = QtGui.QAction("Load config", self)
        act_load.triggered.connect(lambda: self._load_cfg_prompt())
        m.addAction(act_load)

        m.addSeparator()

        act_quit = QtGui.QAction("Quit", self)
        act_quit.triggered.connect(self.close)
        m.addAction(act_quit)

    def _save_cfg_prompt(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save config", "", "JSON (*.json)")
        if not path:
            return
        self._sync_cfg_from_ui()
        try:
            patch = self._settings.get_current_values()
            for k, v in patch.items():
                if hasattr(self.cfg, k):
                    setattr(self.cfg, k, v)
        except Exception:
            pass
        save_config(self.cfg, path)
        self._log(f"Config saved: {path}")

    def _load_cfg_prompt(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Load config", "", "JSON (*.json)")
        if not path:
            return
        self.cfg = load_config(path)
        self._host.setText(self.cfg.host)
        self._port.setValue(int(self.cfg.port))
        self._settings.set_from_config(self.cfg)
        self._rebuild_channel_sidebar()
        # Re-open DB
        self.store.close()
        self.store = MessageStore(self.cfg.db_path)
        self._log(f"Config loaded: {path}")
        # Restore last selected chat
        self._select_chat(self.cfg.selected_chat, title=self._title_for_chat(self.cfg.selected_chat))

    def _sync_cfg_from_ui(self) -> None:
        self.cfg.host = self._host.text().strip()
        self.cfg.port = int(self._port.value())

    def _rebuild_channel_sidebar(self) -> None:
        """Rebuild the left 'Channels' list from config."""
        self._channels.clear()

        channels = self.cfg.channels or []
        # Ensure channel 0 always present
        if not any(int(c.get("idx", -1)) == 0 for c in channels):
            channels = [{"idx": 0, "name": "Public", "secret_hex": ""}] + list(channels)

        for c in sorted(channels, key=lambda x: int(x.get("idx", 0))):
            idx = int(c.get("idx", 0))
            name = str(c.get("name") or ("Public" if idx == 0 else f"Channel {idx}"))
            it = QtWidgets.QListWidgetItem(name)
            it.setData(QtCore.Qt.ItemDataRole.UserRole, idx)
            self._channels.addItem(it)

        # Default select public
        if self._channels.count() > 0:
            self._channels.setCurrentRow(0)

    # ---------- settings handlers ----------
    def _apply_radio(self, freq_mhz: float, bw_khz: float, sf: int, cr: int) -> None:
        self.cfg.radio_freq_mhz = float(freq_mhz)
        self.cfg.radio_bw_khz = float(bw_khz)
        self.cfg.radio_sf = int(sf)
        self.cfg.radio_cr = int(cr)
        save_config(self.cfg)
        self.worker.set_radio(freq_mhz, bw_khz, sf, cr)

    def _apply_tx_power(self, dbm: int) -> None:
        self.cfg.tx_power_dbm = int(dbm)
        save_config(self.cfg)
        self.worker.set_tx_power(dbm)

    def _apply_device_pin(self, pin: int) -> None:
        self.cfg.device_pin = int(pin)
        save_config(self.cfg)
        self.worker.set_device_pin(pin)

    def _apply_device_name(self, name: str) -> None:
        name = str(name or "").strip()
        if not name:
            self._err("Device name cannot be empty.")
            return
        self.cfg.device_name = name
        save_config(self.cfg)
        self._settings.set_device_name(name)
        self.worker.set_name(name)

    def _on_local_keys_changed(self, priv_hex: str, pub_hex: str) -> None:
        self.cfg.local_privkey_hex = str(priv_hex or "")
        self.cfg.local_pubkey_hex = str(pub_hex or "")
        save_config(self.cfg)

    def _on_channels_changed(self, channels: object) -> None:
        if isinstance(channels, list):
            self.cfg.channels = [dict(x) for x in channels]
            save_config(self.cfg)
            self._rebuild_channel_sidebar()

    def _apply_channel(self, idx: int, name: str, secret_hex: str) -> None:
        # persist to config already happens via channelsChanged
        try:
            s = secret_hex.strip().lower()
            if s.startswith("0x"):
                s = s[2:]
            secret = bytes.fromhex(s)
            if len(secret) != 16:
                raise ValueError("Channel secret must be 16 bytes")
        except Exception as e:
            self._err(str(e))
            return
        self.worker.set_channel(int(idx), str(name), secret)

    def _on_private_key(self, priv_hex: str) -> None:
        self._settings.set_device_private_key_export(priv_hex)
        # Not persisted automatically

    def _on_channel_info(self, idx: int, info: Dict[str, Any]) -> None:
        # Best-effort: update config channel names from device-reported info
        dev_name = None
        for k in ("name", "channel_name", "chan_name"):
            if k in info:
                dev_name = str(info.get(k) or "")
                break
        if dev_name:
            for c in (self.cfg.channels or []):
                if int(c.get("idx", -1)) == int(idx):
                    c["name"] = dev_name
            save_config(self.cfg)
            self._settings.set_from_config(self.cfg)
            self._rebuild_channel_sidebar()

    # ---------- connect ----------
    def _toggle_connect(self) -> None:
        if self._btn_conn.text() == "Connect":
            self._sync_cfg_from_ui()
            save_config(self.cfg)
            self.worker.connect_tcp(self.cfg.host, self.cfg.port)
        else:
            self.worker.disconnect()

    def _on_connected(self, self_info: Dict[str, Any]) -> None:
        self._btn_conn.setText("Disconnect")
        self._log("Connected.")
        merge_self_info_into_config(self.cfg, self_info)
        save_config(self.cfg)
        self._settings.set_from_self_info(self_info)

    def _on_disconnected(self, reason: str) -> None:
        self._btn_conn.setText("Connect")
        self._log(f"Disconnected: {reason}")

    # ---------- data ----------
    def _on_self_info(self, self_info: Dict[str, Any]) -> None:
        self._self_info = dict(self_info)
        self._settings.set_from_self_info(self_info)

    def _on_contacts(self, contacts: Dict[str, Any]) -> None:
        # contacts: dict keyed by public_key string
        self._contacts_map = dict(contacts)
        self._contacts.clear()
        # sort by adv_name for display
        items: list[tuple[str, Dict[str, Any]]] = sorted(self._contacts_map.items(), key=lambda kv: kv[1].get("adv_name", ""))
        for pubkey, c in items:
            name = c.get("adv_name") or pubkey[:12]
            # If both sides have coords, include distance
            disp = name
            try:
                my_lat = float(getattr(self.cfg, "advert_lat", 0.0))
                my_lon = float(getattr(self.cfg, "advert_lon", 0.0))
                lat = c.get("adv_lat", None)
                lon = c.get("adv_lon", None)
                if lat is not None and lon is not None:
                    km = _haversine_km(my_lat, my_lon, float(lat), float(lon))
                    disp = f"{name}  ({km:.1f} km)"
            except Exception:
                pass

            it = QtWidgets.QListWidgetItem(disp)
            it.setData(QtCore.Qt.ItemDataRole.UserRole, pubkey)
            # Tooltip includes long/lat if present
            tip = []
            tip.append(f"Public key: {pubkey}")
            if "adv_lat" in c and "adv_lon" in c:
                tip.append(f"Latitude: {c.get('adv_lat')}")
                tip.append(f"Longitude: {c.get('adv_lon')}")
            if "snr" in c:
                tip.append(f"SNR: {c.get('snr')}")
            it.setToolTip("\n".join(tip))
            self._contacts.addItem(it)
        self._log(f"Contacts synced: {len(self._contacts_map)}")

    def _on_message(self, msg: Dict[str, Any]) -> None:
        """
        msg has:
          kind: dm/channel
          text
          sender_timestamp
          pubkey_prefix
          channel_idx
          snr
          path_len
        """
        kind = msg.get("kind", "channel")
        text = str(msg.get("text", ""))
        ts = int(msg.get("sender_timestamp", 0))
        snr = msg.get("snr", None)
        path_len = msg.get("path_len", None)

        if kind == "channel":
            chat_id = f"channel:{int(msg.get('channel_idx', 0))}"
            sender = msg.get("pubkey_prefix", "") or "?"
        else:
            # For dm we only have pubkey_prefix (first 6 bytes). We cannot map reliably.
            # Store under a synthetic key based on prefix.
            sender = msg.get("pubkey_prefix", "") or "?"
            chat_id = f"dm_prefix:{sender}"

        self.store.add_message(
            chat_id=chat_id,
            direction="in",
            ts=ts,
            sender=sender,
            text=text,
            snr=snr if snr is None else float(snr) / 4.0 if isinstance(snr, (int, float)) else None,
            path_len=int(path_len) if path_len is not None else None,
        )

        if self.cfg.selected_chat == chat_id:
            self._chat.append_line(ChatLine(ts=ts, sender=sender, direction="in", text=text, snr=snr, path_len=path_len))

    # ---------- chat selection ----------
    def _on_select_channel(self) -> None:
        if not self._channels.selectedItems():
            return
        it = self._channels.currentItem()
        idx = int(it.data(QtCore.Qt.ItemDataRole.UserRole)) if it else self._channels.currentRow()
        chat_id = f"channel:{idx}"
        self._select_chat(chat_id, title=self._title_for_chat(chat_id))

    def _on_select_contact(self) -> None:
        it = self._contacts.currentItem()
        if not it:
            return
        pubkey = str(it.data(QtCore.Qt.ItemDataRole.UserRole))
        name = it.text()
        self._select_chat(chat_id_for_dm(pubkey), title=f"DM: {name}")

    def _title_for_chat(self, chat_id: str) -> str:
        if chat_id.startswith("channel:"):
            idx = int(chat_id.split(":", 1)[1])
            name = None
            for c in (self.cfg.channels or []):
                if int(c.get("idx", -1)) == idx:
                    name = str(c.get("name") or "")
                    break
            if not name:
                name = "Public" if idx == 0 else f"Channel {idx}"
            return name
        if chat_id.startswith("dm:"):
            pubkey = chat_id.split(":", 1)[1]
            c = self._contacts_map.get(pubkey)
            return f"DM: {c.get('adv_name')}" if c else f"DM: {pubkey[:12]}"
        return chat_id

    def _select_chat(self, chat_id: str, title: str) -> None:
        self.cfg.selected_chat = chat_id
        save_config(self.cfg)
        # Keep left selection in sync
        if chat_id.startswith("channel:"):
            try:
                idx = int(chat_id.split(":", 1)[1])
                for i in range(self._channels.count()):
                    it = self._channels.item(i)
                    if it and int(it.data(QtCore.Qt.ItemDataRole.UserRole)) == idx:
                        self._channels.setCurrentRow(i)
                        break
            except Exception:
                pass
        self._chat.set_title(title)
        self._chat.clear()
        # load history
        for m in self.store.load_history(chat_id, limit=800):
            self._chat.append_line(ChatLine(ts=m.ts, sender=m.sender, direction=m.direction, text=m.text, snr=m.snr, path_len=m.path_len))

    # ---------- send ----------
    def _send_current_chat(self, text: str) -> None:
        chat_id = self.cfg.selected_chat
        if chat_id.startswith("channel:"):
            chan = int(chat_id.split(":", 1)[1])
            self.worker.send_channel_message(chan, text)
            self.store.add_message(chat_id=chat_id, direction="out", ts=0, sender="me", text=text)
            self._chat.append_line(ChatLine(ts=0, sender="me", direction="out", text=text))
            return

        if chat_id.startswith("dm:"):
            pubkey = chat_id.split(":", 1)[1]
            contact = self._contacts_map.get(pubkey)
            if not contact:
                self._err("Contact not available (not in contacts list)")
                return
            self.worker.send_dm(contact, text)
            self.store.add_message(chat_id=chat_id, direction="out", ts=0, sender="me", text=text)
            self._chat.append_line(ChatLine(ts=0, sender="me", direction="out", text=text))
            return

        self._err(f"Unsupported chat id: {chat_id}")

    # ---------- settings apply ----------
    def _apply_advert_loc(self, share: bool, lat: float, lon: float) -> None:
        self.cfg.advert_share_location = share
        self.cfg.advert_lat = lat
        self.cfg.advert_lon = lon
        save_config(self.cfg)
        self.worker.set_advert_location(share, lat, lon)

    def _apply_telemetry_modes(self, base: int, loc: int) -> None:
        self.cfg.telemetry_base_mode = base
        self.cfg.telemetry_loc_mode = loc
        save_config(self.cfg)
        self.worker.set_telemetry_modes(base, loc)

    # ---------- logging ----------
    def _log(self, s: str, *, level: str = "INFO") -> None:
        ts = datetime.utcnow().strftime("%H:%M:%S")
        self._log_view.appendPlainText(f"{ts} [{level}] {s}")

    def _err(self, s: str) -> None:
        self._log_view.appendPlainText(f"ERROR: {s}")
        QtWidgets.QMessageBox.warning(self, "MeshCore LAN GUI", s)
