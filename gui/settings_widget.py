from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

from PySide6 import QtCore, QtWidgets


def _hex_to_bytes(s: str) -> bytes:
    s = s.strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    if s == "":
        return b""
    if any(c not in "0123456789abcdef" for c in s):
        raise ValueError("Not hex")
    if len(s) % 2 != 0:
        raise ValueError("Hex length must be even")
    return bytes.fromhex(s)


def _bytes_to_hex(b: bytes) -> str:
    return b.hex()


class SettingsWidget(QtWidgets.QWidget):
    # Device actions / settings
    applyRadioRequested = QtCore.Signal(float, float, int, int)  # freq_mhz,bw_khz,sf,cr
    applyTxPowerRequested = QtCore.Signal(int)
    sendAdvertRequested = QtCore.Signal(bool)  # flood?
    applyAdvertLocRequested = QtCore.Signal(bool, float, float)
    applyTelemetryModesRequested = QtCore.Signal(int, int)  # base,loc
    setDevicePinRequested = QtCore.Signal(int)
    exportPrivateKeyRequested = QtCore.Signal()
    applyNameRequested = QtCore.Signal(str)
    # Channel management
    channelApplyRequested = QtCore.Signal(int, str, str)  # idx, name, secret_hex
    channelsChanged = QtCore.Signal(object)  # list[dict]
    # Local key mgmt (persisted in config)
    localKeysChanged = QtCore.Signal(str, str)  # priv_hex, pub_hex

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)

        self._channels: List[dict] = [
            {"idx": 0, "name": "Public", "secret_hex": ""},
            {"idx": 1, "name": "Channel 1", "secret_hex": ""},
            {"idx": 2, "name": "Channel 2", "secret_hex": ""},
            {"idx": 3, "name": "Channel 3", "secret_hex": ""},
        ]

        tabs = QtWidgets.QTabWidget()
        tabs.addTab(self._build_radio_tab(), "Radio")
        tabs.addTab(self._build_location_tab(), "Location & Telemetry")
        tabs.addTab(self._build_channels_tab(), "Channels")
        tabs.addTab(self._build_keys_tab(), "Keys")

        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(tabs)

    # ----------------------------- public API -----------------------------
    def set_from_config(self, cfg: Any) -> None:
        """Populate controls from AppConfig (or any object with matching attrs)."""
        # Radio
        self._freq.setValue(float(getattr(cfg, "radio_freq_mhz", self._freq.value())))
        self._bw.setValue(float(getattr(cfg, "radio_bw_khz", self._bw.value())))
        self._sf.setValue(int(getattr(cfg, "radio_sf", self._sf.value())))
        self._cr.setValue(int(getattr(cfg, "radio_cr", self._cr.value())))
        self._tx.setValue(int(getattr(cfg, "tx_power_dbm", self._tx.value())))

        # Location
        self._share_loc.setChecked(bool(getattr(cfg, "advert_share_location", False)))
        self._lat.setValue(float(getattr(cfg, "advert_lat", 0.0)))
        self._lon.setValue(float(getattr(cfg, "advert_lon", 0.0)))

        # Telemetry
        base = int(getattr(cfg, "telemetry_base_mode", 1))
        loc = int(getattr(cfg, "telemetry_loc_mode", 1))
        self._tele_base.setCurrentIndex(max(0, self._tele_base.findData(base)))
        self._tele_loc.setCurrentIndex(max(0, self._tele_loc.findData(loc)))

        # PIN
        self._pin.setValue(int(getattr(cfg, "device_pin", 0)))
        self._device_name.setText(str(getattr(cfg, "device_name", "") or ""))

        # Channels
        ch = getattr(cfg, "channels", None)
        if isinstance(ch, list) and ch:
            self._channels = [dict(x) for x in ch]
        self._rebuild_channel_list()

        # Local keys
        priv = str(getattr(cfg, "local_privkey_hex", "") or "")
        pub = str(getattr(cfg, "local_pubkey_hex", "") or "")
        self._local_priv.setPlainText(priv)
        self._local_pub.setPlainText(pub)

    def set_from_self_info(self, self_info: Dict[str, Any]) -> None:
        # Radio params
        if "radio_freq" in self_info:
            self._freq.setValue(float(self_info["radio_freq"]))
        if "radio_bw" in self_info:
            self._bw.setValue(float(self_info["radio_bw"]))
        if "radio_sf" in self_info:
            self._sf.setValue(int(self_info["radio_sf"]))
        if "radio_cr" in self_info:
            self._cr.setValue(int(self_info["radio_cr"]))
        if "tx_power_dbm" in self_info:
            self._tx.setValue(int(self_info["tx_power_dbm"]))

        # Advert loc
        self._share_loc.setChecked(bool(self_info.get("advert_loc_policy", 0)))
        if "adv_lat" in self_info:
            self._lat.setValue(float(self_info["adv_lat"]))
        if "adv_lon" in self_info:
            self._lon.setValue(float(self_info["adv_lon"]))

        # Telemetry bits: bits 0..1 base, 2..3 location
        tmode = int(self_info.get("telemetry_modes", 0))
        base = tmode & 0b11
        loc = (tmode >> 2) & 0b11
        self._tele_base.setCurrentIndex(max(0, self._tele_base.findData(base)))
        self._tele_loc.setCurrentIndex(max(0, self._tele_loc.findData(loc)))

        if not self._device_name.text().strip():
            hint = self._name_hint_from_self_info(self_info)
            if hint:
                self._device_name.setText(hint)

    def set_device_private_key_export(self, priv_hex: str) -> None:
        self._device_priv.setPlainText(priv_hex)

    def get_channels(self) -> List[dict]:
        return [dict(x) for x in self._channels]

    def get_current_values(self) -> Dict[str, Any]:
        """Return a config-shaped dict representing current UI state."""
        base = int(self._tele_base.currentData())
        loc = int(self._tele_loc.currentData())
        return {
            "radio_freq_mhz": float(self._freq.value()),
            "radio_bw_khz": float(self._bw.value()),
            "radio_sf": int(self._sf.value()),
            "radio_cr": int(self._cr.value()),
            "tx_power_dbm": int(self._tx.value()),
            "device_pin": int(self._pin.value()),
            "device_name": self._device_name.text().strip(),
            "advert_share_location": bool(self._share_loc.isChecked()),
            "advert_lat": float(self._lat.value()),
            "advert_lon": float(self._lon.value()),
            "telemetry_base_mode": base,
            "telemetry_loc_mode": loc,
            "channels": self.get_channels(),
            "local_privkey_hex": self._local_priv.toPlainText().strip(),
            "local_pubkey_hex": self._local_pub.toPlainText().strip(),
        }

    # ----------------------------- tabs -----------------------------
    def _build_radio_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(w)

        self._freq = QtWidgets.QDoubleSpinBox(); self._freq.setRange(100.0, 1000.0); self._freq.setDecimals(3); self._freq.setSuffix(" MHz")
        self._bw = QtWidgets.QDoubleSpinBox(); self._bw.setRange(1.0, 1000.0); self._bw.setDecimals(1); self._bw.setSuffix(" kHz")
        self._sf = QtWidgets.QSpinBox(); self._sf.setRange(5, 12)
        self._cr = QtWidgets.QSpinBox(); self._cr.setRange(5, 8)
        self._btn_apply_radio = QtWidgets.QPushButton("Apply Radio Params")
        self._btn_apply_radio.clicked.connect(self._apply_radio)

        self._tx = QtWidgets.QSpinBox(); self._tx.setRange(0, 30); self._tx.setSuffix(" dBm")
        self._btn_apply_tx = QtWidgets.QPushButton("Apply TX Power")
        self._btn_apply_tx.clicked.connect(self._apply_tx)

        self._btn_advert_zero = QtWidgets.QPushButton("Send Advert (Zero-hop)")
        self._btn_advert_zero.clicked.connect(lambda: self.sendAdvertRequested.emit(False))
        self._btn_advert_flood = QtWidgets.QPushButton("Send Advert (Flood)")
        self._btn_advert_flood.clicked.connect(lambda: self.sendAdvertRequested.emit(True))

        form.addRow("Frequency", self._freq)
        form.addRow("Bandwidth", self._bw)
        form.addRow("Spreading factor", self._sf)
        form.addRow("Coding rate", self._cr)
        form.addRow("", self._btn_apply_radio)
        form.addRow("TX power", self._tx)
        form.addRow("", self._btn_apply_tx)

        row = QtWidgets.QHBoxLayout()
        row.addWidget(self._btn_advert_zero)
        row.addWidget(self._btn_advert_flood)
        form.addRow("", row)
        form.addRow("", QtWidgets.QLabel("Advert can be sent as zero-hop or flood mode."))
        return w

    def _build_location_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(w)

        self._share_loc = QtWidgets.QCheckBox("Share my location (latitude/longitude) in adverts")
        self._lat = QtWidgets.QDoubleSpinBox(); self._lat.setRange(-90.0, 90.0); self._lat.setDecimals(6)
        self._lon = QtWidgets.QDoubleSpinBox(); self._lon.setRange(-180.0, 180.0); self._lon.setDecimals(6)
        self._btn_apply_loc = QtWidgets.QPushButton("Apply Advert Location")
        self._btn_apply_loc.clicked.connect(self._apply_loc)

        mode_items = [
            ("Deny", 0),
            ("Contact flags", 1),
            ("Allow all", 2),
        ]
        self._tele_base = QtWidgets.QComboBox()
        self._tele_loc = QtWidgets.QComboBox()
        for label, val in mode_items:
            self._tele_base.addItem(label, val)
            self._tele_loc.addItem(label, val)
        self._btn_apply_tele = QtWidgets.QPushButton("Apply Telemetry Modes")
        self._btn_apply_tele.clicked.connect(self._apply_telemetry)

        form.addRow(self._share_loc)
        form.addRow("Latitude", self._lat)
        form.addRow("Longitude", self._lon)
        form.addRow("", self._btn_apply_loc)
        form.addRow("Telemetry: base", self._tele_base)
        form.addRow("Telemetry: location", self._tele_loc)
        form.addRow("", self._btn_apply_tele)
        return w

    def _build_channels_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(w)

        self._channel_list = QtWidgets.QListWidget()
        self._channel_list.currentRowChanged.connect(self._on_channel_select)

        right = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(right)

        self._chan_idx = QtWidgets.QLabel("0")
        self._chan_name = QtWidgets.QLineEdit()
        self._chan_secret = QtWidgets.QLineEdit()
        self._chan_secret.setPlaceholderText("32 hex chars (16 bytes) - PSK")
        self._btn_chan_rand = QtWidgets.QPushButton("Random secret")
        self._btn_chan_rand.clicked.connect(self._chan_random_secret)

        self._btn_chan_save = QtWidgets.QPushButton("Save Channel (config)")
        self._btn_chan_save.clicked.connect(self._chan_save_only)
        self._btn_chan_apply = QtWidgets.QPushButton("Apply Channel (device)")
        self._btn_chan_apply.clicked.connect(self._chan_apply_device)

        form.addRow("Channel index", self._chan_idx)
        form.addRow("Name", self._chan_name)
        form.addRow("Secret (PSK)", self._chan_secret)
        form.addRow("", self._btn_chan_rand)
        form.addRow("", self._btn_chan_save)
        form.addRow("", self._btn_chan_apply)
        form.addRow("", QtWidgets.QLabel("Note: MeshCore expects a 16-byte channel secret."))

        lay.addWidget(self._channel_list, 1)
        lay.addWidget(right, 2)

        self._rebuild_channel_list()
        self._channel_list.setCurrentRow(0)
        return w

    def _build_keys_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)

        # Device PIN + export
        box_dev = QtWidgets.QGroupBox("Device")
        f1 = QtWidgets.QFormLayout(box_dev)
        self._pin = QtWidgets.QSpinBox(); self._pin.setRange(0, 999999); self._pin.setSpecialValueText("(unset)")
        self._btn_set_pin = QtWidgets.QPushButton("Set Device PIN")
        self._btn_set_pin.clicked.connect(self._set_pin)
        self._btn_export_pk = QtWidgets.QPushButton("Export device private key (if enabled)")
        self._btn_export_pk.clicked.connect(self.exportPrivateKeyRequested.emit)
        self._device_priv = QtWidgets.QPlainTextEdit(); self._device_priv.setReadOnly(True); self._device_priv.setMaximumBlockCount(200)
        self._btn_copy_device = QtWidgets.QPushButton("Copy exported key")
        self._btn_copy_device.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(self._device_priv.toPlainText().strip()))
        self._device_name = QtWidgets.QLineEdit()
        self._device_name.setPlaceholderText("Defaults to companion radio ID")
        self._btn_apply_name = QtWidgets.QPushButton("Apply device name")
        self._btn_apply_name.clicked.connect(self._apply_name)
        f1.addRow("Device PIN", self._pin)
        f1.addRow("", self._btn_set_pin)
        f1.addRow("Device name", self._device_name)
        f1.addRow("", self._btn_apply_name)
        f1.addRow("", self._btn_export_pk)
        f1.addRow("Exported key", self._device_priv)
        f1.addRow("", self._btn_copy_device)

        # Local key management
        box_local = QtWidgets.QGroupBox("Local identity key management")
        f2 = QtWidgets.QFormLayout(box_local)
        self._local_priv = QtWidgets.QPlainTextEdit(); self._local_priv.setPlaceholderText("128 hex chars (64 bytes)")
        self._local_pub = QtWidgets.QPlainTextEdit(); self._local_pub.setReadOnly(True)

        btns = QtWidgets.QHBoxLayout()
        self._btn_gen_keys = QtWidgets.QPushButton("Generate new keypair")
        self._btn_gen_keys.clicked.connect(self._local_generate)
        self._btn_import_keys = QtWidgets.QPushButton("Import private key")
        self._btn_import_keys.clicked.connect(self._local_import)
        self._btn_export_keys = QtWidgets.QPushButton("Export private key to file")
        self._btn_export_keys.clicked.connect(self._local_export)
        self._btn_copy_setcmd = QtWidgets.QPushButton("Copy console command: set prv.key ...")
        self._btn_copy_setcmd.clicked.connect(self._copy_set_prv_key_cmd)
        btns.addWidget(self._btn_gen_keys)
        btns.addWidget(self._btn_import_keys)
        btns.addWidget(self._btn_export_keys)
        btns.addWidget(self._btn_copy_setcmd)

        f2.addRow("Private key (hex)", self._local_priv)
        f2.addRow("Public key (hex)", self._local_pub)
        f2.addRow("", btns)
        f2.addRow("", QtWidgets.QLabel(
            "This GUI can generate/import/export a MeshCore-compatible key.\n"
            "Applying it to the device is usually done via the MeshCore app (Manage Identity Key)\n"
            "or via the console command (set prv.key <hex>) depending on firmware."))

        lay.addWidget(box_dev)
        lay.addWidget(box_local)
        lay.addStretch(1)
        return w

    # ----------------------------- actions -----------------------------
    def _apply_radio(self) -> None:
        self.applyRadioRequested.emit(self._freq.value(), self._bw.value(), self._sf.value(), self._cr.value())

    def _apply_tx(self) -> None:
        self.applyTxPowerRequested.emit(self._tx.value())

    def _apply_loc(self) -> None:
        self.applyAdvertLocRequested.emit(self._share_loc.isChecked(), self._lat.value(), self._lon.value())

    def _apply_telemetry(self) -> None:
        base = int(self._tele_base.currentData())
        loc = int(self._tele_loc.currentData())
        self.applyTelemetryModesRequested.emit(base, loc)

    def _set_pin(self) -> None:
        self.setDevicePinRequested.emit(int(self._pin.value()))

    def _apply_name(self) -> None:
        self.applyNameRequested.emit(self._device_name.text().strip())

    # ----------------------------- channels -----------------------------
    def _rebuild_channel_list(self) -> None:
        self._channel_list.clear()
        for c in sorted(self._channels, key=lambda x: int(x.get("idx", 0))):
            idx = int(c.get("idx", 0))
            name = str(c.get("name") or f"Channel {idx}")
            it = QtWidgets.QListWidgetItem(f"{idx}: {name}")
            it.setData(QtCore.Qt.ItemDataRole.UserRole, idx)
            self._channel_list.addItem(it)

    def _on_channel_select(self, row: int) -> None:
        if row < 0 or row >= len(self._channels):
            return
        # Find selected idx via item role, then lookup dict
        it = self._channel_list.item(row)
        if not it:
            return
        idx = int(it.data(QtCore.Qt.ItemDataRole.UserRole))
        c = next((x for x in self._channels if int(x.get("idx", -1)) == idx), None)
        if not c:
            return
        self._chan_idx.setText(str(idx))
        self._chan_name.setText(str(c.get("name") or ""))
        self._chan_secret.setText(str(c.get("secret_hex") or ""))

    def _chan_random_secret(self) -> None:
        self._chan_secret.setText(os.urandom(16).hex())

    def _chan_update_model_from_editor(self) -> Tuple[int, str, str]:
        idx = int(self._chan_idx.text())
        name = self._chan_name.text().strip() or f"Channel {idx}"
        secret_hex = self._chan_secret.text().strip().lower()
        # validation only if user provided
        if secret_hex:
            b = _hex_to_bytes(secret_hex)
            if len(b) != 16:
                raise ValueError("Channel secret must be 16 bytes (32 hex chars)")
        # update model
        for c in self._channels:
            if int(c.get("idx", -1)) == idx:
                c["name"] = name
                c["secret_hex"] = secret_hex
        self._rebuild_channel_list()
        self.channelsChanged.emit(self.get_channels())
        return idx, name, secret_hex

    def _chan_save_only(self) -> None:
        try:
            self._chan_update_model_from_editor()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Channels", str(e))

    def _chan_apply_device(self) -> None:
        try:
            idx, name, secret_hex = self._chan_update_model_from_editor()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Channels", str(e))
            return
        if not secret_hex:
            QtWidgets.QMessageBox.warning(self, "Channels", "Secret is empty. Provide a 16-byte (32 hex chars) secret.")
            return
        self.channelApplyRequested.emit(idx, name, secret_hex)

    # ----------------------------- local keys -----------------------------
    def _local_generate(self) -> None:
        try:
            from cryptography.hazmat.primitives.asymmetric import ed25519
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

            seed = os.urandom(32)
            priv = ed25519.Ed25519PrivateKey.from_private_bytes(seed)
            pub = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
            priv64 = seed + pub  # 64 bytes (128 hex chars)

            priv_hex = priv64.hex()
            pub_hex = pub.hex()
            self._local_priv.setPlainText(priv_hex)
            self._local_pub.setPlainText(pub_hex)
            self.localKeysChanged.emit(priv_hex, pub_hex)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Keys", f"Key generation failed: {e}")

    def _local_import(self) -> None:
        s = self._local_priv.toPlainText().strip()
        if not s:
            QtWidgets.QMessageBox.warning(self, "Keys", "Paste a 128-character private key hex first.")
            return
        try:
            b = _hex_to_bytes(s)
            if len(b) != 64:
                raise ValueError("Private key must be 64 bytes (128 hex chars)")

            from cryptography.hazmat.primitives.asymmetric import ed25519
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

            seed = b[:32]
            pub_given = b[32:]
            priv = ed25519.Ed25519PrivateKey.from_private_bytes(seed)
            pub = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
            pub_hex = pub.hex()

            if pub != pub_given:
                # Still accept, but show warning
                QtWidgets.QMessageBox.information(
                    self,
                    "Keys",
                    "Warning: public key suffix did not match the public key derived from the seed.\n"
                    "Using the derived public key in this UI.",
                )

            self._local_pub.setPlainText(pub_hex)
            self.localKeysChanged.emit(s.lower(), pub_hex)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Keys", str(e))

    def _local_export(self) -> None:
        priv_hex = self._local_priv.toPlainText().strip()
        if not priv_hex:
            QtWidgets.QMessageBox.warning(self, "Keys", "No private key to export.")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export private key", "", "Text (*.txt)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(priv_hex.strip() + "\n")
            QtWidgets.QMessageBox.information(self, "Keys", f"Saved: {path}")
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Keys", str(e))

    def _copy_set_prv_key_cmd(self) -> None:
        priv_hex = self._local_priv.toPlainText().strip()
        if not priv_hex:
            QtWidgets.QMessageBox.warning(self, "Keys", "No private key available.")
            return
        QtWidgets.QApplication.clipboard().setText(f"set prv.key {priv_hex}")

    def _name_hint_from_self_info(self, self_info: Dict[str, Any]) -> str:
        for key in ("radio_id", "device_id", "adv_name", "name"):
            val = self_info.get(key)
            if val:
                candidate = str(val).strip()
                if candidate:
                    return candidate
        return ""

    def set_device_name(self, name: str) -> None:
        self._device_name.setText(str(name or ""))
