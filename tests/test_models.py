from kush_smart import Credentials, Unit

ZIGBEE = {
    "dv": [
        {"a": "0xA", "n": "Wall", "mf": "KUSH", "md": "SW2", "fw": 3, "c": [1, 2]},
        {"a": "0xB", "md": "Plug", "c": [4], "on": False},
        {"n": "no address"},
    ]
}


def test_board() -> None:
    unit = Unit(serial="S1")
    unit.update(
        {"pj": "Hall", "bd": "ESP32", "fw": 1.2, "st": [True, False], "nm": ["Lamp"]}
    )
    assert (unit.name, unit.model, unit.firmware) == ("Hall", "ESP32", "1.2")
    assert [(s.name, s.is_on) for s in unit.switches.values()] == [
        ("Lamp", True),
        ("Switch 2", False),
    ]


def test_long_keys() -> None:
    unit = Unit(serial="S1")
    unit.update({"project": "Hall", "states": [True], "names": ["Lamp"]})
    assert unit.name == "Hall"
    assert unit.switches[0].name == "Lamp"


def test_partial_report_keeps_the_rest() -> None:
    unit = Unit(serial="S1")
    unit.update({"pj": "Hall", "st": [True], "nm": ["Lamp"]})
    unit.update({"ota": 40})
    assert unit.switches[0].is_on
    unit.update({"st": [False]})
    assert (unit.name, unit.switches[0].name) == ("Hall", "Lamp")
    assert not unit.switches[0].is_on


def test_nameless_unit_is_called_by_its_serial() -> None:
    unit = Unit(serial="S1")
    unit.update({})
    assert unit.name == "S1"


def test_switch_that_is_gone() -> None:
    unit = Unit(serial="S1")
    unit.update({"st": [True, True]})
    unit.update({"st": [True]})
    assert unit.is_switch_available(0)
    assert not unit.is_switch_available(1)


def test_zigbee_hub() -> None:
    unit = Unit(serial="S1")
    unit.update({"st": [False, True, False, False, True], "zb": ZIGBEE})
    assert list(unit.switches) == [1, 2, 4]  # the others are gaps
    assert unit.switches[1].zigbee_address == "0xA"
    assert unit.zigbee_devices["0xA"].firmware == "3"
    assert unit.zigbee_devices["0xB"].name == "Plug"
    assert unit.is_switch_available(1)
    assert not unit.is_switch_available(4)
    # A report without the list of devices says nothing about them.
    unit.update({"st": [False, False, False, False, True]})
    assert list(unit.switches) == [1, 2, 4]


def test_password_is_not_shown() -> None:
    credentials = Credentials(
        account_id="a", host="h", port=1, username="u", password="secret"
    )
    assert "secret" not in repr(credentials)
