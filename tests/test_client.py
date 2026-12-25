import asyncio
import hashlib
import hmac
import json
import logging

import aiohttp
import aiomqtt
import pytest
from amqtt.broker import Broker
from conftest import ACCOUNT, Board, until
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from kush_smart import (
    Credentials,
    InvalidCredentials,
    KushSmartClient,
    KushSmartConnectionError,
)
from kush_smart.client import _error_for
from kush_smart.local import is_lan_address

REPORT = {"pj": "Hall", "st": [False], "nm": ["Lamp"]}


async def test_discovery_and_command(client: KushSmartClient, board: Board) -> None:
    changes = []
    stop = client.add_listener(lambda: changes.append(1))
    await board.say("state", "nonsense")
    await board.say("state", [1])
    await board.say("state", REPORT)
    await until(lambda: "S1" in client.units)
    assert client.is_available("S1")
    assert not client.is_available("other")
    assert changes
    stop()

    await client.set_switch("S1", 0, True)
    await until(lambda: board.commands)
    assert board.commands[0].pop("cid") > 0
    assert board.commands == [{"relays": {"0": True}, "owner": ACCOUNT}]


async def test_status(client: KushSmartClient, board: Board) -> None:
    await board.say("status", {"s": "offline"})
    await until(lambda: "S1" in client.units)
    assert not client.is_available("S1")
    await board.say("status", {"status": "online"})
    await until(lambda: client.is_available("S1"))


async def test_kept_report_does_not_mean_online(
    board: Board, credentials: Credentials, session: aiohttp.ClientSession
) -> None:
    await board.say("status", {"s": "offline"}, retain=True)
    await board.say("state", REPORT, retain=True)
    client = KushSmartClient(credentials, session)
    await client.connect()
    await until(lambda: "S1" in client.units and client.units["S1"].switches)
    await until(lambda: not client.is_available("S1"))
    await client.disconnect()


async def test_local(
    client: KushSmartClient, board: Board, broker: Broker, local_address: str
) -> None:
    board.greeting = {**REPORT, "st": [True], "sg": 1, "nc": 7, "hi": 1}
    await board.say("state", {**REPORT, "ip": local_address})
    await until(lambda: board.local_commands)  # it asked who this is
    assert json.loads(board.local_commands[0]["body"])["action"] == "info"
    assert client.units["S1"].switches[0].is_on

    await client.set_switch("S1", 0, False)
    await until(lambda: len(board.local_commands) == 2 and board.commands)
    signed = board.local_commands[1]
    body = json.loads(signed["body"])
    assert body["relays"] == {"0": False}
    assert (body["to"], body["nc"]) == ("S1", 7)
    assert signed["sig"] == (
        hmac.new(b"secret", signed["body"].encode(), hashlib.sha256).hexdigest()
    )
    assert board.commands[0]["cid"] == body["cid"]  # the same command, once

    # Without the internet the unit is still there.
    await broker.shutdown()
    await until(lambda: client._mqtt is None)
    assert client.is_available("S1")
    await client.set_switch("S1", 0, True)
    await until(lambda: len(board.local_commands) == 3)

    await board.sockets[0].close()
    await until(lambda: not client.is_available("S1"))
    with pytest.raises(KushSmartConnectionError):
        await client.set_switch("S1", 0, True)


async def test_unit_that_does_not_sign(
    client: KushSmartClient, board: Board, local_address: str
) -> None:
    board.greeting = REPORT
    await board.say("state", {**REPORT, "ip": local_address})
    await until(lambda: client._is_local("S1"))
    await client.set_switch("S1", 0, True)
    await until(lambda: board.local_commands)
    assert board.local_commands[0]["relays"] == {"0": True}
    await asyncio.sleep(0.1)
    assert not board.commands


async def test_new_address(
    client: KushSmartClient, board: Board, local_address: str
) -> None:
    await board.say("state", {**REPORT, "ip": "127.0.0.1:1"})
    await until(lambda: "S1" in client.units)
    assert not client._is_local("S1")
    await board.say("state", {**REPORT, "ip": local_address})
    await until(lambda: client._is_local("S1"))


async def test_only_connects_to_the_home_network(
    client: KushSmartClient, board: Board
) -> None:
    await board.say("state", {**REPORT, "ip": "127.0.0.1"})
    await until(lambda: "S1" in client.units)
    assert not client._links


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("192.168.1.20", True),
        ("10.0.0.5", True),
        ("172.16.4.4", True),
        ("172.32.0.1", False),
        ("8.8.8.8", False),
        ("127.0.0.1", False),
        ("169.254.169.254", False),
        ("0.0.0.0", False),
        ("192.168.1.20:8123", False),
        ("192.168.1.20/api?", False),
        ("router.local", False),
        ("::1", False),
        ("", False),
    ],
)
def test_lan_address(address: str, expected: bool) -> None:
    assert is_lan_address(address) is expected


async def test_reconnects(
    client: KushSmartClient, broker: Broker, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, "kush_smart")
    await broker.shutdown()
    await until(lambda: client._mqtt is None)
    await until(lambda: "retrying" in caplog.text)
    await broker.start()
    await until(lambda: client._mqtt is not None)


async def test_cannot_connect(
    credentials: Credentials, session: aiohttp.ClientSession
) -> None:
    with pytest.raises(KushSmartConnectionError):
        await KushSmartClient(credentials, session).connect()


@pytest.mark.parametrize(
    "rc",
    [5, ReasonCode(PacketTypes.CONNACK, "Not authorized")],
    ids=["number", "object"],
)
def test_refused(rc: object) -> None:
    error = _error_for(aiomqtt.MqttCodeError(rc))
    assert isinstance(error, InvalidCredentials)
