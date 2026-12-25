"""Link an account by a code typed in, or scanned with, the KUSH SMART app."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import aiohttp

from .exceptions import KushSmartConnectionError, KushSmartError
from .models import Credentials

SERVICE_URL = "https://smart.kushsmart.space"
_TIMEOUT = aiohttp.ClientTimeout(total=20)


class PairingExpired(KushSmartError):
    """The code was not used in time."""


async def _request(
    session: aiohttp.ClientSession, method: str, path: str, **params: str
) -> dict[str, Any]:
    try:
        async with session.request(
            method, f"{SERVICE_URL}{path}", params=params, timeout=_TIMEOUT
        ) as response:
            response.raise_for_status()
            data = await response.json()
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise KushSmartConnectionError("Could not reach the service") from err
    if not isinstance(data, dict):
        raise KushSmartConnectionError("Unexpected answer from the service")
    return data


@dataclass(frozen=True, slots=True)
class Pairing:
    """A code waiting to be used in the app. It is valid for five minutes."""

    code: str
    _id: str
    _session: aiohttp.ClientSession

    async def check(self) -> Credentials | None:
        """Return the credentials once the code has been used, else None.

        They are handed out only once. Raises PairingExpired when it is too late.
        """
        data = await _request(
            self._session, "GET", "/ha/pair/poll", id=self._id, tls="1"
        )
        match data.get("status"):
            case "linked":
                return Credentials(
                    account_id=data["uid"],
                    host=data["host"],
                    port=int(data["port"]),
                    username=data["username"],
                    password=data["password"],
                    tls=data.get("tls") is True,
                )
            case "pending":
                return None
        raise PairingExpired("The code has expired")


async def start_pairing(session: aiohttp.ClientSession) -> Pairing:
    """Ask for a new code."""
    data = await _request(session, "POST", "/ha/pair/new")
    return Pairing(data["code"], data["id"], session)
