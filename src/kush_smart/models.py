"""What an account holds, read from the reports its units send."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True, kw_only=True)
class Credentials:
    """What it takes to connect to an account."""

    account_id: str
    host: str
    port: int
    username: str
    password: str = field(repr=False)
    tls: bool = False


@dataclass(slots=True, kw_only=True)
class ZigbeeDevice:
    """A device behind a Zigbee hub."""

    address: str
    name: str
    manufacturer: str | None = None
    model: str | None = None
    firmware: str | None = None
    online: bool = True


@dataclass(slots=True, kw_only=True)
class Switch:
    """One relay of a unit, or of a Zigbee device behind it."""

    index: int
    name: str
    is_on: bool
    zigbee_address: str | None = None


def _dicts(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = data.get(key)
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _either(data: dict[str, Any], long: str, short: str) -> Any:
    """Read a key that newer firmware shortened."""
    return data[long] if long in data else data.get(short)


@dataclass(slots=True, kw_only=True)
class Unit:
    """A KUSH SMART board."""

    serial: str
    name: str = ""
    model: str | None = None
    firmware: str | None = None
    ip_address: str | None = None
    online: bool = False
    switches: dict[int, Switch] = field(default_factory=dict)
    zigbee_devices: dict[str, ZigbeeDevice] = field(default_factory=dict)
    is_zigbee_hub: bool = False
    _relay_owners: dict[int, str] = field(default_factory=dict, repr=False)

    def update(self, report: dict[str, Any]) -> None:
        """Take in a state report.

        Reports can be partial: what one leaves out has not changed.
        """
        self.name = str(_either(report, "project", "pj") or self.name or self.serial)
        self.model = _either(report, "board", "bd") or self.model
        if fw := report.get("fw"):
            self.firmware = str(fw)
        self.ip_address = report.get("ip") or self.ip_address
        self._update_zigbee(report.get("zb"))
        self._update_switches(report)

    def _update_zigbee(self, zigbee: Any) -> None:
        if not isinstance(zigbee, dict) or not isinstance(zigbee.get("dv"), list):
            return
        self.is_zigbee_hub = True
        self.zigbee_devices = {}
        self._relay_owners = {}
        for item in _dicts(zigbee, "dv"):
            if not (address := item.get("a")):
                continue
            self.zigbee_devices[address] = ZigbeeDevice(
                address=address,
                name=item.get("n") or item.get("md") or address,
                manufacturer=item.get("mf") or None,
                model=item.get("md") or None,
                firmware=str(item["fw"]) if item.get("fw") else None,
                online=item.get("on") is not False,
            )
            channels = item.get("c")
            for index in channels if isinstance(channels, list) else []:
                self._relay_owners[index] = address

    def _update_switches(self, report: dict[str, Any]) -> None:
        states = _either(report, "states", "st")
        if not isinstance(states, list):
            return
        names = _either(report, "names", "nm")
        names = names if isinstance(names, list) else []
        previous, self.switches = self.switches, {}
        for index, state in enumerate(states):
            owner = self._relay_owners.get(index)
            if self.is_zigbee_hub and owner is None:
                continue  # a gap in the numbering of a hub, not a relay
            name = names[index] if index < len(names) else None
            if not name and index in previous:
                name = previous[index].name
            self.switches[index] = Switch(
                index=index,
                name=name or f"Switch {index + 1}",
                is_on=state is True,
                zigbee_address=owner,
            )

    def is_switch_available(self, index: int) -> bool:
        """Return whether a switch exists and can be reached through this unit."""
        if (switch := self.switches.get(index)) is None:
            return False
        if switch.zigbee_address is None:
            return True
        device = self.zigbee_devices.get(switch.zigbee_address)
        return device is not None and device.online
