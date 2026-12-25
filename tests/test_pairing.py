from collections.abc import AsyncIterator
from typing import Any

import aiohttp
import pytest
from aiohttp import web

from kush_smart import KushSmartConnectionError, PairingExpired, start_pairing

LINKED = {
    "status": "linked",
    "uid": "account",
    "host": "broker",
    "port": "8883",
    "username": "u",
    "password": "p",
    "tls": True,
}


@pytest.fixture
async def answers(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[list[Any]]:
    answers: list[Any] = []

    async def poll(request: web.Request) -> web.Response:
        assert dict(request.query) == {"id": "7", "tls": "1"}
        return web.json_response(answers.pop(0))

    async def new(_: web.Request) -> web.Response:
        return web.json_response({"code": "ABC234", "id": "7"})

    app = web.Application()
    app.router.add_post("/ha/pair/new", new)
    app.router.add_get("/ha/pair/poll", poll)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    port = runner.addresses[0][1]
    monkeypatch.setattr("kush_smart.pairing.SERVICE_URL", f"http://127.0.0.1:{port}")
    yield answers
    await runner.cleanup()


async def test_pairing(answers: list[Any], session: aiohttp.ClientSession) -> None:
    answers += [{"status": "pending"}, LINKED, {"status": "expired"}, []]
    pairing = await start_pairing(session)
    assert pairing.code == "ABC234"
    assert await pairing.check() is None
    credentials = await pairing.check()
    assert credentials is not None
    assert (credentials.account_id, credentials.port, credentials.tls) == (
        "account",
        8883,
        True,
    )
    with pytest.raises(PairingExpired):
        await pairing.check()
    with pytest.raises(KushSmartConnectionError):
        await pairing.check()


async def test_service_down(
    monkeypatch: pytest.MonkeyPatch, session: aiohttp.ClientSession
) -> None:
    monkeypatch.setattr("kush_smart.pairing.SERVICE_URL", "http://127.0.0.1:1")
    with pytest.raises(KushSmartConnectionError):
        await start_pairing(session)
