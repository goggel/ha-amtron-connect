"""Shared fixtures: a seeded in-memory wallbox from modbus_connection.mock."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.amtron_connect.const import CONF_UNIT_ID, DOMAIN

ENTRY_ID = "test_entry"
ENTRY_DATA = {CONF_HOST: "192.0.2.10", CONF_PORT: 502, CONF_UNIT_ID: 1}


def _ascii(text: str, regs: int) -> list[int]:
    raw = text.encode().ljust(regs * 2, b"\0")
    return [int.from_bytes(raw[i : i + 2], "big") for i in range(0, regs * 2, 2)]


def _i32(value: int) -> list[int]:
    value &= 0xFFFFFFFF
    return [value >> 16, value & 0xFFFF]


def seed_wallbox(unit, *, hems: int = 2, limit: int = 10) -> None:
    """Fill the mock with a charging AMTRON speaking protocol 1.5 (3 phases, 230 V)."""
    h = unit.holding
    h[100] = _ascii("1.52", 2)
    h[120] = _ascii("1.50", 2)
    h[141] = _ascii("AM", 1)
    h[142] = _ascii("AMTRON 4You", 10)
    h[2158] = _ascii("Garage", 16)
    h[104] = 3  # OCPP charging
    h[105] = [0] * 8
    h[122] = 3  # vehicle state C
    h[131] = [10, 60]  # safe current, comm timeout
    h[134] = 16
    h[140] = 1
    h[152] = 2
    h[200] = _i32(12_000) + _i32(0) + _i32(0)  # energy L1..L3
    h[206] = _i32(2300) + _i32(2300) + _i32(2300)  # power
    h[212] = _i32(10_000) + _i32(10_000) + _i32(10_000)  # current mA
    h[218] = _i32(12_000)
    h[220] = _i32(6900)
    h[222] = _i32(230) + _i32(231) + _i32(232)
    h[706] = 10
    h[712] = 6
    h[715] = [16] + _i32(5000) + _i32(1800)
    h[2010] = [hems, 0, 1380, 11_000]
    h[2000] = [limit, limit * 10, 6900]
    h[2020] = [1, 0, 0, 2]
    h[2030] = 0


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations, hass_storage):
    """Let HA load custom_components/amtron_connect; keep .storage in memory."""


@pytest.fixture
def wallbox(mock_modbus_unit):
    """The mock unit, seeded; patch the HA modbus helpers to hand it out."""
    seed_wallbox(mock_modbus_unit)

    class _Temp:
        async def __aenter__(self):
            return mock_modbus_unit

        async def __aexit__(self, *exc):
            return False

    with (
        patch("custom_components.amtron_connect.async_get_unit", return_value=mock_modbus_unit),
        patch("custom_components.amtron_connect.config_flow.async_get_temporary_unit", return_value=_Temp()),
    ):
        yield mock_modbus_unit


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    """An entry added by hand before Home Assistant saw its MAC: no unique id."""
    e = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, entry_id=ENTRY_ID, title="Garage")
    e.add_to_hass(hass)
    return e
