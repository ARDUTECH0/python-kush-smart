# kush-smart

Asynchronous Python client for [KUSH SMART](https://kushsmart.space) home devices.
It is written to be used by a Home Assistant integration.

```python
import asyncio

import aiohttp

from kush_smart import KushSmartClient, start_pairing


async def main() -> None:
    async with aiohttp.ClientSession() as session:
        pairing = await start_pairing(session)
        print(f"In the app: Profile > Link Home Assistant, then type {pairing.code}")
        while (credentials := await pairing.check()) is None:
            await asyncio.sleep(2)

        client = KushSmartClient(credentials, session)
        await client.connect()
        client.add_listener(lambda: print(client.units))
        await asyncio.sleep(60)
        await client.disconnect()


asyncio.run(main())
```

Units are discovered through the KUSH SMART cloud. A unit on the same network is
also connected to directly, so it keeps working when the internet is down.

This version covers switches. Other kinds of devices follow.

## Development

```bash
uv sync
uv run pytest --cov=kush_smart
uv run ruff check && uv run ruff format --check && uv run mypy
```

To release: raise `version` in `pyproject.toml`, then publish a GitHub release whose
tag is that version (`v0.1.0`). GitHub Actions builds it and puts it on PyPI.
