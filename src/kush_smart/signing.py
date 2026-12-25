"""Signed commands for the local network.

A unit that belongs to an account refuses a local command that is not signed with
the secret of the account.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from typing import Any


def new_id() -> int:
    """Return a random positive 31-bit number."""
    return secrets.randbelow(0x7FFFFFFF) + 1


class Signer:
    """Signs commands for the units that ask for it."""

    def __init__(self, secret: str) -> None:
        """Initialize with the secret of the account."""
        self._secret = secret.encode()
        self._sender = new_id()
        self._last_timestamp = 0
        self._units: set[str] = set()
        self._starts: dict[str, int] = {}

    def note(self, serial: str, report: dict[str, Any], *, local: bool) -> None:
        """Learn from a report whether a unit wants signed commands.

        The number of its last start ("nc") is only believed locally: the last
        cloud report is kept by the broker and can be from before a restart.
        """
        if report.get("sg") != 1:
            return
        self._units.add(serial)
        if local and isinstance(start := report.get("nc"), int):
            self._starts[serial] = start

    def is_needed(self, serial: str) -> bool:
        """Return whether a unit wants signed commands."""
        return serial in self._units

    def sign(self, serial: str, command: dict[str, Any]) -> dict[str, str]:
        """Return a command in a signed envelope."""
        self._last_timestamp = max(int(time.time() * 1000), self._last_timestamp + 1)
        content = {**command, "to": serial}
        if serial in self._starts:
            content["nc"] = self._starts[serial]
        content |= {"ts": self._last_timestamp, "src": self._sender}
        body = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
        signature = hmac.new(self._secret, body.encode(), hashlib.sha256).hexdigest()
        return {"body": body, "sig": signature}
