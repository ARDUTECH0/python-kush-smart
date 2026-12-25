import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import aiohttp
import aiomqtt
import pytest
from aiohttp import web
from amqtt.broker import Broker

from kush_smart import Credentials, KushSmartClient

ACCOUNT = "account"


async def until(condition: Callable[[], Any]) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.02)


@pytest.fixture
async def broker(unused_tcp_port: int) -> AsyncIterator[Broker]:
    broker = Broker(
        {
            "listeners": {
                "default": {"type": "tcp", "bind": f"127.0.0.1:{unused_tcp_port}"}
            },
            "plugins": {
                "amqtt.plugins.authentication.AnonymousAuthPlugin": {
                    "allow_anonymous": True
                }
            },
        }
    )
    await broker.start()
    yield broker
    if broker.transitions.is_started():
        await broker.shutdown()


@pytest.fixture
def credentials(unused_tcp_port: int) -> Credentials:
    return Credentials(
        account_id=ACCOUNT,
        host="127.0.0.1",
        port=unused_tcp_port,
        username="user",
        password="secret",
    )


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as session:
        yield session


class Board:
    """Plays a unit: on the broker, and on the local network."""

    def __init__(self, mqtt: aiomqtt.Client) -> None:
        self.mqtt = mqtt
        self.commands: list[dict[str, Any]] = []
        self.local_commands: list[dict[str, Any]] = []
        self.sockets: list[web.WebSocketResponse] = []
        self.greeting: dict[str, Any] = {}

    async def say(self, kind: str, data: Any, *, retain: bool = False) -> None:
        text = data if isinstance(data, str) else json.dumps(data)
        await self.mqtt.publish(f"{ACCOUNT}/S1/{kind}", text, qos=1, retain=retain)

    async def listen(self) -> None:
        await self.mqtt.subscribe(f"{ACCOUNT}/S1/set")
        async for message in self.mqtt.messages:
            self.commands.append(json.loads(message.payload))

    async def socket(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        self.sockets.append(socket)
        await socket.send_str("not json")
        await socket.send_json(self.greeting)
        async for message in socket:
            self.local_commands.append(json.loads(message.data))
        return socket


@pytest.fixture
async def board(broker: Broker, credentials: Credentials) -> AsyncIterator[Board]:
    async with aiomqtt.Client(credentials.host, credentials.port) as mqtt:
        board = Board(mqtt)
        task = asyncio.create_task(board.listen())
        yield board
        task.cancel()


@pytest.fixture
async def local_address(
    board: Board, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[str]:
    monkeypatch.setattr("kush_smart.client.is_lan_address", lambda _: True)
    app = web.Application()
    app.router.add_get("/ws", board.socket)
    runner = web.AppRunner(app, shutdown_timeout=0.1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    yield f"127.0.0.1:{runner.addresses[0][1]}"
    await runner.cleanup()


@pytest.fixture
async def client(
    broker: Broker, credentials: Credentials, session: aiohttp.ClientSession
) -> AsyncIterator[KushSmartClient]:
    client = KushSmartClient(credentials, session)
    await client.connect()
    yield client
    await client.disconnect()
