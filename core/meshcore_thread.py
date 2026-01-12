from __future__ import annotations

import asyncio
import traceback
from dataclasses import dataclass
from typing import Any, Callable, Coroutine

from PySide6 import QtCore

from meshcore import MeshCore, EventType


@dataclass
class Cmd:
    name: str
    args: tuple[Any, ...] = ()
    kwargs: dict[str, Any] | None = None


class MeshCoreThread(QtCore.QThread):
    log = QtCore.Signal(str)
    error = QtCore.Signal(str)

    connected = QtCore.Signal(dict)
    disconnected = QtCore.Signal(dict)

    device_info = QtCore.Signal(dict)
    self_info = QtCore.Signal(dict)
    battery = QtCore.Signal(dict)

    contacts = QtCore.Signal(dict)
    new_pending_contact = QtCore.Signal(dict)  # full contact dict (manual_add_contacts mode)
    advert = QtCore.Signal(dict)               # advert payload (may be key only)

    dm_recv = QtCore.Signal(dict)
    chan_recv = QtCore.Signal(dict)
    ack = QtCore.Signal(dict)

    sync_started = QtCore.Signal(dict)
    sync_finished = QtCore.Signal(dict)

    channel_info = QtCore.Signal(dict)  # {channel_idx, name, secret? ...}

    contact_uri = QtCore.Signal(dict)   # export_contact result

    def __init__(self, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._q: asyncio.Queue[Cmd] | None = None
        self._mc: MeshCore | None = None
        self._subs: list[Any] = []
        self._drain_lock = asyncio.Lock()

    def enqueue(self, cmd: Cmd) -> None:
        if not self._loop or not self._q:
            self.error.emit("Worker not started yet.")
            return
        asyncio.run_coroutine_threadsafe(self._q.put(cmd), self._loop)

    def stop_worker(self) -> None:
        self.enqueue(Cmd("stop"))

    def run(self) -> None:
        try:
            asyncio.run(self._amain())
        except Exception:
            self.error.emit("Worker crashed:\n" + traceback.format_exc())

    async def _amain(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._q = asyncio.Queue()
        self.log.emit("MeshCore worker started.")

        while True:
            cmd = await self._q.get()
            if cmd.kwargs is None:
                cmd.kwargs = {}

            try:
                if cmd.name == "stop":
                    await self._disconnect()
                    self.log.emit("MeshCore worker stopped.")
                    return

                if cmd.name == "connect":
                    host = str(cmd.args[0])
                    port = int(cmd.args[1])
                    await self._connect(host, port)
                    continue

                if cmd.name == "disconnect":
                    await self._disconnect()
                    continue

                if not self._mc or not self._mc.is_connected:
                    self.error.emit(f"Not connected (cannot run '{cmd.name}').")
                    continue

                await self._handle_connected_command(cmd)

            except Exception:
                self.error.emit(f"Command '{cmd.name}' failed:\n{traceback.format_exc()}")

    async def _connect(self, host: str, port: int) -> None:
        await self._disconnect()

        self.log.emit(f"Connecting TCP {host}:{port} ...")
        self._mc = await MeshCore.create_tcp(host, port)
        self._install_subscriptions(self._mc)
        self.connected.emit({"host": host, "port": port})

        await self._pull_device_info()
        await self._pull_self_info()
        await self._pull_battery()
        await self._pull_contacts()

        await self._drain_messages(reason="on_connect")

    async def _disconnect(self) -> None:
        if self._mc:
            self.log.emit("Disconnecting ...")
            try:
                for s in self._subs:
                    try:
                        self._mc.unsubscribe(s)
                    except Exception:
                        pass
                self._subs.clear()
                await self._mc.disconnect()
            except Exception:
                self.error.emit("Disconnect error:\n" + traceback.format_exc())
            finally:
                self.disconnected.emit({"reason": "user"})
                self._mc = None

    async def _handle_connected_command(self, cmd: Cmd) -> None:
        assert self._mc is not None

        if cmd.name == "refresh_all":
            await self._pull_device_info()
            await self._pull_self_info()
            await self._pull_battery()
            await self._pull_contacts()
            return

        if cmd.name == "refresh_contacts":
            await self._pull_contacts()
            return

        if cmd.name == "refresh_self":
            await self._pull_self_info()
            return

        if cmd.name == "set_name":
            name = str(cmd.args[0])
            res = await self._mc.commands.set_name(name)
            await self._ok_or_error("set_name", res)
            await self._pull_self_info()
            return

        if cmd.name == "set_tx_power":
            pwr = int(cmd.args[0])
            res = await self._mc.commands.set_tx_power(pwr)
            await self._ok_or_error("set_tx_power", res)
            await self._pull_self_info()
            return

        if cmd.name == "set_radio":
            freq_mhz, bw_khz, sf, cr = cmd.args
            res = await self._mc.commands.set_radio(float(freq_mhz), float(bw_khz), int(sf), int(cr))
            await self._ok_or_error("set_radio", res)
            await self._pull_self_info()
            return

        if cmd.name == "set_tuning":
            rx_dly, af = cmd.args
            res = await self._mc.commands.set_tuning(int(rx_dly), int(af))
            await self._ok_or_error("set_tuning", res)
            await self._pull_self_info()
            return

        if cmd.name == "send_advert":
            flood = bool(cmd.args[0])
            res = await self._mc.commands.send_advert(flood=flood)
            await self._ok_or_error("send_advert", res)
            return

        if cmd.name == "set_manual_add_contacts":
            enabled = bool(cmd.args[0])
            res = await self._mc.commands.set_manual_add_contacts(enabled)
            await self._ok_or_error("set_manual_add_contacts", res)
            await self._pull_self_info()
            return

        if cmd.name == "get_channel":
            chan_idx = int(cmd.args[0])
            res = await self._mc.commands.get_channel(chan_idx)
            if res.type == EventType.ERROR:
                self.error.emit(f"get_channel({chan_idx}) error: {res.payload}")
            else:
                self.channel_info.emit(res.payload)
            return

        if cmd.name == "set_channel":
            chan_idx, name, secret16 = cmd.args
            res = await self._mc.commands.set_channel(int(chan_idx), str(name), secret16)
            await self._ok_or_error("set_channel", res)
            # reload after set
            await asyncio.sleep(0)
            await self._handle_connected_command(Cmd("get_channel", (int(chan_idx),)))
            return

        if cmd.name == "send_dm":
            contact = cmd.args[0]
            text = str(cmd.args[1])
            res = await self._mc.commands.send_msg(contact, text)
            await self._ok_or_error("send_msg", res)
            return

        if cmd.name == "send_chan":
            chan_idx = int(cmd.args[0])
            text = str(cmd.args[1])
            res = await self._mc.commands.send_chan_msg(chan_idx, text)
            await self._ok_or_error("send_chan_msg", res)
            return

        if cmd.name == "recv_next":
            await self._recv_one_message()
            return

        if cmd.name == "sync_unread":
            await self._drain_messages(reason="manual_sync")
            return

        # contact ops
        if cmd.name == "remove_contact":
            key = cmd.args[0]
            res = await self._mc.commands.remove_contact(key)
            await self._ok_or_error("remove_contact", res)
            await self._pull_contacts()
            return

        if cmd.name == "reset_path":
            key = cmd.args[0]
            res = await self._mc.commands.reset_path(key)
            await self._ok_or_error("reset_path", res)
            await self._pull_contacts()
            return

        if cmd.name == "share_contact":
            key = cmd.args[0]
            res = await self._mc.commands.share_contact(key)
            await self._ok_or_error("share_contact", res)
            return

        if cmd.name == "export_contact":
            key = cmd.args[0]  # None exports self
            res = await self._mc.commands.export_contact(key)
            if res.type == EventType.ERROR:
                self.error.emit(f"export_contact error: {res.payload}")
            else:
                self.contact_uri.emit(res.payload)
            return

        if cmd.name == "import_contact":
            card_bytes = cmd.args[0]
            res = await self._mc.commands.import_contact(card_bytes)
            await self._ok_or_error("import_contact", res)
            await self._pull_contacts()
            return

        if cmd.name == "add_contact":
            contact = cmd.args[0]  # dict from NEW_CONTACT payload
            res = await self._mc.commands.add_contact(contact)
            await self._ok_or_error("add_contact", res)
            await self._pull_contacts()
            return

        self.error.emit(f"Unknown command: {cmd.name}")

    async def _ok_or_error(self, name: str, res: Any) -> None:
        if res.type == EventType.ERROR:
            self.error.emit(f"{name} error: {res.payload}")
        else:
            self.log.emit(f"{name}: OK")

    async def _pull_device_info(self) -> None:
        assert self._mc is not None
        res = await self._mc.commands.send_device_query()
        if res.type == EventType.ERROR:
            self.error.emit(f"device_query error: {res.payload}")
            return
        self.device_info.emit(res.payload)

    async def _pull_self_info(self) -> None:
        assert self._mc is not None
        res = await self._mc.commands.send_appstart()
        if res.type == EventType.ERROR:
            self.error.emit(f"appstart/self_info error: {res.payload}")
            return
        self.self_info.emit(res.payload)

    async def _pull_battery(self) -> None:
        assert self._mc is not None
        res = await self._mc.commands.get_bat()
        if res.type == EventType.ERROR:
            self.error.emit(f"get_bat error: {res.payload}")
            return
        self.battery.emit(res.payload)

    async def _pull_contacts(self) -> None:
        assert self._mc is not None
        res = await self._mc.commands.get_contacts()
        if res.type == EventType.ERROR:
            self.error.emit(f"get_contacts error: {res.payload}")
            return
        self.contacts.emit(res.payload)

    async def _recv_one_message(self) -> None:
        assert self._mc is not None
        res = await self._mc.commands.get_msg(timeout=0)
        if res.type == EventType.ERROR:
            self.error.emit(f"get_msg error: {res.payload}")
            return
        await self._dispatch_message_event(res)

    async def _drain_messages(self, reason: str) -> None:
        assert self._mc is not None
        async with self._drain_lock:
            self.sync_started.emit({"reason": reason})
            drained = 0
            while True:
                res = await self._mc.commands.get_msg(timeout=0)
                if res.type == EventType.ERROR:
                    self.error.emit(f"get_msg error during drain: {res.payload}")
                    break
                if res.type == EventType.NO_MORE_MSGS:
                    break
                dispatched = await self._dispatch_message_event(res)
                if dispatched:
                    drained += 1
            self.sync_finished.emit({"reason": reason, "drained": drained})

    async def _dispatch_message_event(self, res: Any) -> bool:
        if res.type == EventType.CONTACT_MSG_RECV:
            self.dm_recv.emit(res.payload)
            return True
        if res.type == EventType.CHANNEL_MSG_RECV:
            self.chan_recv.emit(res.payload)
            return True
        if res.type == EventType.NO_MORE_MSGS:
            return False
        self.log.emit(f"get_msg returned {res.type}: {res.payload}")
        return False

    def _install_subscriptions(self, mc: MeshCore) -> None:
        async def _wrap(handler: Callable[[Any], Coroutine[Any, Any, None]], event: Any) -> None:
            try:
                await handler(event)
            except Exception:
                self.error.emit("Event handler error:\n" + traceback.format_exc())

        async def on_connected(event: Any) -> None:
            self.log.emit(f"CONNECTED: {event.payload}")

        async def on_disconnected(event: Any) -> None:
            self.log.emit(f"DISCONNECTED: {event.payload}")
            self.disconnected.emit(event.payload)

        async def on_dm(event: Any) -> None:
            self.dm_recv.emit(event.payload)

        async def on_chan(event: Any) -> None:
            self.chan_recv.emit(event.payload)

        async def on_ack(event: Any) -> None:
            self.ack.emit(event.payload)

        async def on_messages_waiting(_event: Any) -> None:
            await self._drain_messages(reason="messages_waiting_push")

        async def on_advert(event: Any) -> None:
            # payload may be minimal (e.g. key); UI can decide whether to refresh contacts
            self.advert.emit(event.payload)

        async def on_new_contact(event: Any) -> None:
            # manual_add_contacts mode -> full contact payload
            self.new_pending_contact.emit(event.payload)

        self._subs.append(mc.subscribe(EventType.CONNECTED, lambda e: _wrap(on_connected, e)))
        self._subs.append(mc.subscribe(EventType.DISCONNECTED, lambda e: _wrap(on_disconnected, e)))
        self._subs.append(mc.subscribe(EventType.CONTACT_MSG_RECV, lambda e: _wrap(on_dm, e)))
        self._subs.append(mc.subscribe(EventType.CHANNEL_MSG_RECV, lambda e: _wrap(on_chan, e)))
        self._subs.append(mc.subscribe(EventType.ACK, lambda e: _wrap(on_ack, e)))
        self._subs.append(mc.subscribe(EventType.MESSAGES_WAITING, lambda e: _wrap(on_messages_waiting, e)))
        self._subs.append(mc.subscribe(EventType.ADVERTISEMENT, lambda e: _wrap(on_advert, e)))
        self._subs.append(mc.subscribe(EventType.NEW_CONTACT, lambda e: _wrap(on_new_contact, e)))

        self.log.emit("Subscriptions installed.")
