"""The connection to an account."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import ssl
from collections.abc import Callable
from typing import Any

import aiohttp
import aiomqtt

from .exceptions import InvalidCredentials, KushSmartConnectionError
from .local import LocalLink, is_lan_address
from .models import Credentials, Unit
from .signing import Signer, new_id

_LOGGER = logging.getLogger(__name__)

_CONNECT_TIMEOUT = 15
_MAX_RETRY_DELAY = 60
# Bad user name or password, and not authorized: as sent, and as paho renames them.
_REFUSED = {4, 5, 134, 135}

type Listener = Callable[[], None]


class KushSmartClient:
    """Follows the units of an account and sends them commands.

    Units are discovered through the cloud. A unit on the same network is also
    connected to directly, and then keeps working without the internet.
    """

    def __init__(
        self, credentials: Credentials, session: aiohttp.ClientSession
    ) -> None:
        """Initialize. Nothing is connected until connect() is called."""
        self.units: dict[str, Unit] = {}
        self._credentials = credentials
        self._session = session
        self._signer = Signer(credentials.password)
        self._listeners: set[Listener] = set()
        self._links: dict[str, LocalLink] = {}
        self._mqtt: aiomqtt.Client | None = None
        self._task: asyncio.Task[None] | None = None

    async def connect(self) -> None:
        """Connect, and stay connected until disconnect() is called."""
        first: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._task = asyncio.create_task(self._run(first))
        try:
            await first
        except BaseException:
            await self.disconnect()
            raise

    async def disconnect(self) -> None:
        """Close every connection."""
        for link in self._links.values():
            await link.stop()
        self._links.clear()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call a function after every change. Returns a function to stop that."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    def is_available(self, serial: str) -> bool:
        """Return whether a unit can be reached."""
        if self._is_local(serial):
            return True
        unit = self.units.get(serial)
        return self._mqtt is not None and unit is not None and unit.online

    async def set_switch(self, serial: str, index: int, on: bool) -> None:
        """Turn a switch on or off."""
        await self._send(serial, {"relays": {str(index): on}})

    def _is_local(self, serial: str) -> bool:
        return (link := self._links.get(serial)) is not None and link.connected

    async def _send(self, serial: str, command: dict[str, Any]) -> None:
        command = {**command, "owner": self._credentials.account_id, "cid": new_id()}
        sent = False
        if self._is_local(serial):
            signed = self._signer.is_needed(serial)
            sent = await self._links[serial].send(
                self._signer.sign(serial, command) if signed else command
            )
            # A unit that has just restarted refuses the signed copy, so the cloud
            # copy goes out as well. The unit runs a command id only once.
            if sent and not signed:
                return
        if self._mqtt is not None:
            topic = f"{self._credentials.account_id}/{serial}/set"
            try:
                await self._mqtt.publish(topic, json.dumps(command), qos=1)
            except aiomqtt.MqttError as err:
                if not sent:
                    raise KushSmartConnectionError("Command not sent") from err
        elif not sent:
            raise KushSmartConnectionError("Not connected")

    async def _run(self, first: asyncio.Future[None]) -> None:
        """Stay connected. The result of the first try is given to connect()."""
        account = self._credentials
        delay = 1
        while True:
            try:
                async with aiomqtt.Client(
                    account.host,
                    account.port,
                    username=account.username,
                    password=account.password,
                    tls_context=await self._tls_context() if account.tls else None,
                    timeout=_CONNECT_TIMEOUT,
                ) as mqtt:
                    await mqtt.subscribe(f"{account.account_id}/+/state")
                    await mqtt.subscribe(f"{account.account_id}/+/status")
                    self._mqtt = mqtt
                    delay = 1
                    if not first.done():
                        first.set_result(None)
                    self._notify()
                    async for message in mqtt.messages:
                        self._handle_message(message)
            except aiomqtt.MqttError as err:
                if not first.done():
                    first.set_exception(_error_for(err))
                    return
                _LOGGER.debug("Connection lost, retrying in %s s: %s", delay, err)
            finally:
                self._mqtt = None
            self._notify()
            await asyncio.sleep(delay)
            delay = min(delay * 2, _MAX_RETRY_DELAY)

    @staticmethod
    async def _tls_context() -> ssl.SSLContext:
        # Reads the certificates from disk.
        return await asyncio.to_thread(ssl.create_default_context)

    def _handle_message(self, message: aiomqtt.Message) -> None:
        _, serial, kind = message.topic.value.split("/")
        try:
            data = json.loads(message.payload)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        if kind == "status":
            unit = self.units.setdefault(serial, Unit(serial=serial, name=serial))
            unit.online = data.get("status", data.get("s")) == "online"
            self._notify()
        else:
            self._handle_report(serial, data, local=False, kept=message.retain)

    def _handle_report(
        self, serial: str, report: dict[str, Any], *, local: bool, kept: bool = False
    ) -> None:
        self._signer.note(serial, report, local=local)
        if local and report.get("hi") == 1 and self._signer.is_needed(serial):
            # A Zigbee hub reports only to who has shown it is the account's.
            self._links[serial].send_soon(self._signer.sign(serial, {"action": "info"}))
        if (unit := self.units.get(serial)) is None:
            # Its status follows. Until then a kept report is all there is.
            unit = self.units[serial] = Unit(serial=serial, online=True)
        if not kept:
            unit.online = True
        unit.update(report)
        if not local and unit.ip_address and is_lan_address(unit.ip_address):
            self._ensure_link(serial, unit.ip_address)
        self._notify()

    def _ensure_link(self, serial: str, address: str) -> None:
        if (link := self._links.get(serial)) is None:
            link = self._links[serial] = LocalLink(
                self._session,
                lambda report: self._handle_report(serial, report, local=True),
                self._notify,
            )
        link.start(address)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()


def _error_for(err: aiomqtt.MqttError) -> Exception:
    if isinstance(err, aiomqtt.MqttCodeError) and _reason(err) in _REFUSED:
        return InvalidCredentials("The credentials were refused")
    return KushSmartConnectionError(str(err))


def _reason(err: aiomqtt.MqttCodeError) -> int | None:
    # A plain number, or an object that holds it.
    value = getattr(err.rc, "value", err.rc)
    return value if isinstance(value, int) else None
