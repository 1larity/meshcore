\
from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from typing import Any, Dict, Optional

from PySide6 import QtCore

from meshcore import MeshCore, EventType


def _telemetry_pack(base_mode: int, loc_mode: int) -> int:
    base_mode = int(base_mode) & 0b11
    loc_mode = int(loc_mode) & 0b11
    return base_mode | (loc_mode << 2)


class MeshWorker(QtCore.QObject):
    # Lifecycle
    sig_log = QtCore.Signal(str)
    sig_connected = QtCore.Signal(dict)       # self_info
    sig_disconnected = QtCore.Signal(str)     # reason
    sig_error = QtCore.Signal(str)

    # Data
    sig_contacts = QtCore.Signal(dict)        # contacts dict
    sig_message = QtCore.Signal(dict)         # normalized message dict
    sig_self_info = QtCore.Signal(dict)       # refreshed self_info
    sig_private_key = QtCore.Signal(str)      # exported private key hex
    sig_channel = QtCore.Signal(int, dict)    # idx, channel info

    def __init__(self) -> None:
        super().__init__()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._mesh: Optional[MeshCore] = None
        self._connected = False
        self._stop_evt = threading.Event()
        self._loop_ready = threading.Event()

    # -------- thread/loop --------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._loop_ready.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        if not self._loop_ready.wait(timeout=5.0):
            self.sig_error.emit("Worker loop failed to start")

    def stop(self) -> None:
        self._stop_evt.set()
        if self._loop:
            self._loop.call_soon_threadsafe(lambda: None)

    def _run_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.create_task(self._idle())
        self._loop_ready.set()
        self._loop.run_forever()

    async def _idle(self) -> None:
        while not self._stop_evt.is_set():
            await asyncio.sleep(0.2)

    def _submit(self, coro) -> None:
        if not self._loop:
            self.sig_error.emit("Worker loop not started")
            return
        asyncio.run_coroutine_threadsafe(coro, self._loop)

    # -------- API called by UI --------
    def connect_tcp(self, host: str, port: int) -> None:
        self.start()
        self._submit(self._connect_tcp(host, int(port)))

    def disconnect(self) -> None:
        self._submit(self._disconnect())

    def refresh_contacts(self) -> None:
        self._submit(self._refresh_contacts())

    def send_channel_message(self, channel_idx: int, text: str) -> None:
        self._submit(self._send_channel_message(int(channel_idx), text))

    def set_name(self, name: str) -> None:
        self._submit(self._set_name(str(name)))

    def send_dm(self, contact: Dict[str, Any], text: str) -> None:
        self._submit(self._send_dm(contact, text))

    def set_radio(self, freq_mhz: float, bw_khz: float, sf: int, cr: int) -> None:
        self._submit(self._set_radio(float(freq_mhz), float(bw_khz), int(sf), int(cr)))

    def set_tx_power(self, dbm: int) -> None:
        self._submit(self._set_tx_power(int(dbm)))

    def set_advert_location(self, share: bool, lat: float, lon: float) -> None:
        self._submit(self._set_advert_location(bool(share), float(lat), float(lon)))

    def set_telemetry_modes(self, base_mode: int, loc_mode: int) -> None:
        self._submit(self._set_telemetry_modes(int(base_mode), int(loc_mode)))

    def export_private_key(self) -> None:
        self._submit(self._export_private_key())

    def set_device_pin(self, pin: int) -> None:
        self._submit(self._set_device_pin(int(pin)))

    def send_advert(self, flood: bool = False) -> None:
        self._submit(self._send_advert(bool(flood)))

    def set_channel(self, idx: int, name: str, secret: bytes) -> None:
        self._submit(self._set_channel(int(idx), str(name), bytes(secret)))

    def get_channel(self, idx: int) -> None:
        self._submit(self._get_channel(int(idx)))

    # -------- internals --------
    async def _connect_tcp(self, host: str, port: int) -> None:
        try:
            if self._mesh and self._mesh.is_connected:
                await self._mesh.disconnect()

            self.sig_log.emit(f"Connecting TCP {host}:{port} ...")
            self._mesh = await MeshCore.create_tcp(host, port, auto_reconnect=True)
            self._connected = True

            # Initial "app start" to get self info
            res = await self._mesh.commands.send_appstart()
            if res.type == EventType.ERROR:
                raise RuntimeError(f"send_appstart failed: {res.payload}")

            self_info = dict(res.payload)
            self.sig_connected.emit(self_info)
            self.sig_self_info.emit(self_info)

            # Contacts
            await self._emit_contacts()

            # Channels (best-effort: load first 4)
            for i in range(4):
                try:
                    await self._get_channel(i)
                except Exception:
                    pass

            # Start message pump
            self._loop.create_task(self._message_pump())
        except Exception as e:
            self._connected = False
            self.sig_error.emit(str(e))

    async def _disconnect(self) -> None:
        try:
            self._connected = False
            if self._mesh:
                await self._mesh.disconnect()
            self.sig_disconnected.emit("disconnected")
        except Exception as e:
            self.sig_error.emit(str(e))

    async def _refresh_contacts(self) -> None:
        await self._emit_contacts()

    async def _emit_contacts(self) -> None:
        if not self._mesh:
            return
        res = await self._mesh.commands.get_contacts()
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"get_contacts failed: {res.payload}")
            return
        self.sig_contacts.emit(dict(res.payload))
        try:
            count = len(res.payload)
        except Exception:
            count = "?"
        self.sig_log.emit(f"Contacts retrieved: {count}")

    async def _send_channel_message(self, channel_idx: int, text: str) -> None:
        if not self._mesh:
            return
        res = await self._mesh.commands.send_chan_msg(channel_idx, text)
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"send_chan_msg failed: {res.payload}")
            return
        self.sig_log.emit(f"Sent channel message to {channel_idx}")

    async def _send_dm(self, contact: Dict[str, Any], text: str) -> None:
        if not self._mesh:
            return
        res = await self._mesh.commands.send_msg(contact, text)
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"send_msg failed: {res.payload}")
            return
        self.sig_log.emit(f"Sent DM to {contact.get('public_key') or contact.get('adv_name') or 'unknown'}")

    async def _set_radio(self, freq_mhz: float, bw_khz: float, sf: int, cr: int) -> None:
        if not self._mesh:
            return
        res = await self._mesh.commands.set_radio(freq_mhz, bw_khz, sf, cr)
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"set_radio failed: {res.payload}")
            return
        self.sig_log.emit(f"Radio updated: {freq_mhz}MHz {bw_khz}kHz SF{sf} CR{cr}")
        await self._refresh_self_info()

    async def _set_name(self, name: str) -> None:
        if not self._mesh:
            return
        res = await self._mesh.commands.set_name(name)
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"set_name failed: {res.payload}")
            return
        await self._refresh_self_info()

    async def _set_tx_power(self, dbm: int) -> None:
        if not self._mesh:
            return
        res = await self._mesh.commands.set_tx_power(dbm)
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"set_tx_power failed: {res.payload}")
            return
        self.sig_log.emit(f"TX power set to {dbm} dBm")
        await self._refresh_self_info()

    async def _set_advert_location(self, share: bool, lat: float, lon: float) -> None:
        if not self._mesh:
            return
        # Set coords first (device stores them)
        res = await self._mesh.commands.set_coords(lat, lon)
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"set_coords failed: {res.payload}")
            return
        # Then set advert policy (0=don't share, 1=share)
        res2 = await self._mesh.commands.set_advert_loc_policy(1 if share else 0)
        if res2.type == EventType.ERROR:
            self.sig_error.emit(f"set_advert_loc_policy failed: {res2.payload}")
            return
        mode = "sharing" if share else "not sharing"
        self.sig_log.emit(f"Advert location {mode} lat={lat} lon={lon}")
        await self._refresh_self_info()

    async def _set_telemetry_modes(self, base_mode: int, loc_mode: int) -> None:
        if not self._mesh:
            return
        # Prefer explicit commands when available (meshcore>=2.2.5 exposes these)
        res1 = await self._mesh.commands.set_telemetry_mode_base(base_mode)
        if res1.type == EventType.ERROR:
            self.sig_error.emit(f"set_telemetry_mode_base failed: {res1.payload}")
            return
        res2 = await self._mesh.commands.set_telemetry_mode_loc(loc_mode)
        if res2.type == EventType.ERROR:
            self.sig_error.emit(f"set_telemetry_mode_loc failed: {res2.payload}")
            return
        self.sig_log.emit(f"Telemetry modes updated base={base_mode} loc={loc_mode}")
        await self._refresh_self_info()

    async def _export_private_key(self) -> None:
        if not self._mesh:
            return
        res = await self._mesh.commands.export_private_key()
        # Per library docs, export can be DISABLED depending on firmware/PIN
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"export_private_key failed: {res.payload}")
            return
        # payload format varies; normalize to hex string for UI
        priv_hex = ""
        try:
            if isinstance(res.payload, (bytes, bytearray)):
                priv_hex = bytes(res.payload).hex()
            elif isinstance(res.payload, str):
                priv_hex = res.payload.strip()
            elif isinstance(res.payload, dict):
                for k in ("private_key", "key", "priv", "privkey", "privkey_hex"):
                    if k in res.payload:
                        priv_hex = str(res.payload[k]).strip()
                        break
        except Exception:
            priv_hex = ""

        if priv_hex:
            self.sig_private_key.emit(priv_hex)
        self.sig_log.emit(f"Private key export result: {res.type} {('OK' if priv_hex else res.payload)}")

    async def _send_advert(self, flood: bool) -> None:
        if not self._mesh:
            return
        res = await self._mesh.commands.send_advert(flood=flood)
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"send_advert failed: {res.payload}")
            return
        mode = "flood" if flood else "zero-hop"
        self.sig_log.emit(f"Advert sent ({mode})")


    async def _set_channel(self, idx: int, name: str, secret: bytes) -> None:
        if not self._mesh:
            return
        res = await self._mesh.commands.set_channel(idx, name, secret)
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"set_channel failed: {res.payload}")
            return
        self.sig_log.emit(f"Channel {idx} updated ({name})")
        await self._get_channel(idx)

    async def _get_channel(self, idx: int) -> None:
        if not self._mesh:
            return
        res = await self._mesh.commands.get_channel(idx)
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"get_channel failed: {res.payload}")
            return
        self.sig_channel.emit(idx, dict(res.payload))

    async def _set_device_pin(self, pin: int) -> None:
        if not self._mesh:
            return
        res = await self._mesh.commands.set_devicepin(pin)
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"set_devicepin failed: {res.payload}")
            return
        await self._refresh_self_info()

    async def _refresh_self_info(self) -> None:
        if not self._mesh:
            return
        res = await self._mesh.commands.send_appstart()
        if res.type == EventType.ERROR:
            self.sig_error.emit(f"send_appstart (refresh) failed: {res.payload}")
            return
        self.sig_self_info.emit(dict(res.payload))

    async def _message_pump(self) -> None:
        """
        Pull pending messages from the device queue.

        Uses get_msg(timeout=...) repeatedly. If empty, the library returns NO_MORE_MSGS.
        """
        assert self._mesh is not None
        while self._connected and self._mesh and self._mesh.is_connected and not self._stop_evt.is_set():
            try:
                res = await self._mesh.commands.get_msg(timeout=0.75)
                if res.type == EventType.NO_MORE_MSGS:
                    continue
                if res.type == EventType.ERROR:
                    payload_str = str(res.payload or "")
                    lower = payload_str.lower()
                    if "no event" in lower or "no_event" in lower:
                        self.sig_log.emit(f"get_msg notice: {payload_str}")
                        await asyncio.sleep(0.5)
                        continue
                    self.sig_error.emit(f"get_msg error: {res.payload}")
                    await asyncio.sleep(0.5)
                    continue

                payload = dict(res.payload)
                msg = {
                    "event": res.type.value if hasattr(res.type, "value") else str(res.type),
                    "text": payload.get("text", ""),
                    "sender_timestamp": payload.get("sender_timestamp", 0),
                    "snr": payload.get("snr", None),
                    "path_len": payload.get("path_len", None),
                    "pubkey_prefix": payload.get("pubkey_prefix", ""),
                    "channel_idx": payload.get("channel_idx", 0),
                }
                msg["kind"] = "dm" if "pubkey_prefix" in payload else "channel"
                self.sig_log.emit(
                    f"Message pump event: kind={msg['kind']} sender_ts={msg['sender_timestamp']} "
                    f"channel={msg.get('channel_idx')} text={msg['text'][:40]!r}"
                )
                self.sig_message.emit(msg)
            except Exception as e:
                self.sig_error.emit(f"message_pump exception: {e}")
                await asyncio.sleep(0.75)
