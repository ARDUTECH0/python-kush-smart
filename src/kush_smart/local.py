"""The direct connection to a unit on the same network."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Callable
from ipaddress import IPv4Address, IPv4Network
from typing import Any

import aiohttp

_MAX_RETRY_DELAY = 60
_LAN = [
    IPv4Network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
]


def is_lan_address(address: object) -> bool:
    """Return whether this is an address on a home network, and nothing else.

    Units report their own address, so it is checked before connecting to it.
    """
    try:
        ip = IPv4Address(str(address))
    except ValueError:
        return False
    return any(ip in network for network in _LAN)


class LocalLink:
    """A WebSocket to one unit, opened again whenever it drops."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        on_report: Callable[[dict[str, Any]], None],
        on_change: Callable[[], None],
    ) -> None:
        """Initialize. on_change is called when the link comes up or goes down."""
        self._session = session
        self._on_report = on_report
        self._on_change = on_change
        self._address: str | None = None
        self._socket: aiohttp.ClientWebSocketResponse | None = None
        self._task: asyncio.Task[None] | None = None
        self._sending: set[asyncio.Task[bool]] = set()

    @property
    def connected(self) -> bool:
        """Return whether the unit is reached directly."""
        return self._socket is not None

    def start(self, address: str) -> None:
        """Connect to an address, unless that is already being done."""
        if address == self._address:
            return
        self._address = address
        if self._task:
            self._task.cancel()
        self._task = asyncio.create_task(self._run(address))

    async def stop(self) -> None:
        """Close the link."""
        self._address = None
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def send(self, message: dict[str, Any]) -> bool:
        """Send a message. Returns whether it was sent."""
        if self._socket is None:
            return False
        try:
            await self._socket.send_json(message)
        except (aiohttp.ClientError, ConnectionError):
            return False
        return True

    def send_soon(self, message: dict[str, Any]) -> None:
        """Send a message without waiting for it."""
        task = asyncio.create_task(self.send(message))
        self._sending.add(task)
        task.add_done_callback(self._sending.discard)

    async def _run(self, address: str) -> None:
        delay = 2
        while True:
            try:
                async with self._session.ws_connect(
                    f"ws://{address}/ws", heartbeat=20
                ) as socket:
                    self._socket = socket
                    self._on_change()
                    delay = 2
                    async for message in socket:
                        if message.type is aiohttp.WSMsgType.TEXT:
                            self._handle(message.data)
            except (aiohttp.ClientError, TimeoutError, OSError):
                pass  # not on this network, or gone from it
            finally:
                was_connected, self._socket = self._socket is not None, None
            if was_connected:
                self._on_change()
            await asyncio.sleep(delay)
            delay = min(delay * 2, _MAX_RETRY_DELAY)

    def _handle(self, text: str) -> None:
        try:
            report = json.loads(text)
        except ValueError:
            return
        if isinstance(report, dict):
            self._on_report(report)
