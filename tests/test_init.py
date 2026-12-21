"""Setup, entities and control through Home Assistant (wallbox = modbus_connection mock)."""

from __future__ import annotations

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from modbus_connection import (
    IllegalDataAddressError,
    IllegalDataValueError,
    ModbusConnectionError,
    ModbusTimeoutError,
)

from custom_components.amtron_connect.const import DOMAIN
from custom_components.amtron_connect.diagnostics import async_get_config_entry_diagnostics

from .conftest import ENTRY_ID, _ascii, _i32

UID = ENTRY_ID


def _eid(hass: HomeAssistant, platform: str, key: str) -> str:
    eid = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{UID}_{key}")
    assert eid, f"no {platform} entity for {key}"
    return eid


async def _setup(hass, entry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def test_setup_and_sensor_values(hass, entry, wallbox):
    await _setup(hass, entry)
    assert hass.states.get(_eid(hass, "sensor", "ocpp_status")).state == "charging"
    assert hass.states.get(_eid(hass, "sensor", "vehicle_state")).state == "c"
    assert float(hass.states.get(_eid(hass, "sensor", "power_total")).state) == 6900
    assert float(hass.states.get(_eid(hass, "sensor", "current_l1")).state) == 10.0  # mA -> A
    assert float(hass.states.get(_eid(hass, "sensor", "charged_energy")).state) == 5000
    assert hass.states.get(_eid(hass, "binary_sensor", "charging")).state == STATE_ON
    assert hass.states.get(_eid(hass, "binary_sensor", "fault")).state == STATE_OFF
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, UID), entry.entry_id)
    assert device and device.model == "AMTRON 4You" and device.name == "Garage"
    assert device.sw_version == "1.52"


async def test_unload(hass, entry, wallbox):
    await _setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_retry_when_unreachable(hass, entry, wallbox):
    wallbox.fail_requests(ModbusTimeoutError())
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_old_firmware_without_v15_blocks(hass, entry, wallbox):
    wallbox.holding[120] = _ascii("1.00", 2)
    wallbox.holding[158] = _ascii("Garage", 16)
    for addr in (2000, 2010, 2020, 2030, 2158):  # this firmware drops the connection
        wallbox.fail_read(addr, ModbusConnectionError("closed"))
    await _setup(hass, entry)
    assert hass.states.get(_eid(hass, "sensor", "ocpp_status")).state == "charging"
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("switch", DOMAIN, f"{UID}_charging_allowed") is None
    assert registry.async_get_entity_id("number", DOMAIN, f"{UID}_current_limit") is None


async def test_switch_pause_and_resume(hass, entry, wallbox):
    await _setup(hass, entry)
    switch = _eid(hass, "switch", "charging_allowed")
    assert hass.states.get(switch).state == STATE_ON

    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: switch}, blocking=True)
    assert wallbox.holding[2000] == 0
    assert hass.states.get(switch).state == STATE_OFF

    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: switch}, blocking=True)
    assert wallbox.holding[2000] == 10  # last non-zero limit restored
    assert hass.states.get(switch).state == STATE_ON


async def test_number_sets_limit_and_rejects_nothing_below_6(hass, entry, wallbox):
    await _setup(hass, entry)
    number = _eid(hass, "number", "current_limit")
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: number, "value": 14}, blocking=True
    )
    assert wallbox.holding[2000] == 14
    assert float(hass.states.get(number).state) == 14
    with pytest.raises(ServiceValidationError):  # below native_min_value 6
        await hass.services.async_call(
            "number", "set_value", {ATTR_ENTITY_ID: number, "value": 3}, blocking=True
        )
    assert wallbox.holding[2000] == 14


async def test_number_while_paused_does_not_resume(hass, entry, wallbox):
    await _setup(hass, entry)
    switch, number = _eid(hass, "switch", "charging_allowed"), _eid(hass, "number", "current_limit")
    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: switch}, blocking=True)
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: number, "value": 8}, blocking=True
    )
    assert wallbox.holding[2000] == 0  # still paused
    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: switch}, blocking=True)
    assert wallbox.holding[2000] == 8


async def test_write_error_surfaces(hass, entry, wallbox):
    await _setup(hass, entry)
    wallbox.fail_write(2000, IllegalDataValueError())
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "switch", "turn_off", {ATTR_ENTITY_ID: _eid(hass, "switch", "charging_allowed")},
            blocking=True,
        )


def _issue(hass, entry):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"hems_inactive_{entry.entry_id}")


async def test_read_only_mode_disables_control_without_issue(hass, entry, wallbox):
    wallbox.holding[2010] = [1, 0, 1380, 11_000]  # HEMS read only: deliberate monitoring setup
    await _setup(hass, entry)
    assert hass.states.get(_eid(hass, "switch", "charging_allowed")).state == STATE_UNAVAILABLE
    assert hass.states.get(_eid(hass, "number", "current_limit")).state == STATE_UNAVAILABLE
    assert _issue(hass, entry) is None
    # sensors keep working
    assert hass.states.get(_eid(hass, "sensor", "ocpp_status")).state == "charging"


async def test_inactive_mode_issue_clears_and_is_removed_on_unload(hass, entry, wallbox):
    wallbox.holding[2010] = [0, 0, 1380, 11_000]  # HEMS inactive
    await _setup(hass, entry)
    assert hass.states.get(_eid(hass, "switch", "charging_allowed")).state == STATE_UNAVAILABLE
    assert _issue(hass, entry)

    wallbox.holding[2010] = [2, 0, 1380, 11_000]  # user enables read/write
    await entry.runtime_data.async_refresh()
    assert _issue(hass, entry) is None
    assert hass.states.get(_eid(hass, "switch", "charging_allowed")).state == STATE_ON

    wallbox.holding[2010] = [0, 0, 1380, 11_000]
    await entry.runtime_data.async_refresh()
    assert _issue(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _issue(hass, entry) is None  # no orphan after unload / removal


async def test_session_energy_is_total_increasing(hass, entry, wallbox):
    await _setup(hass, entry)
    state = hass.states.get(_eid(hass, "sensor", "charged_energy"))
    assert state.attributes["state_class"] == "total_increasing"


async def test_unknown_enum_makes_binary_sensors_unknown(hass, entry, wallbox):
    wallbox.holding[104] = 42  # undocumented OCPP status
    wallbox.holding[122] = 0  # undocumented vehicle state
    await _setup(hass, entry)
    assert hass.states.get(_eid(hass, "binary_sensor", "charging")).state == STATE_UNKNOWN
    assert hass.states.get(_eid(hass, "binary_sensor", "ev_connected")).state == STATE_UNKNOWN


async def test_invalid_safe_current_has_translated_error(hass, entry, wallbox):
    await _setup(hass, entry)
    number = _eid(hass, "number", "safe_current_setting")
    er.async_get(hass).async_update_entity(number, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError) as exc:
        await hass.services.async_call(
            "number", "set_value", {ATTR_ENTITY_ID: number, "value": 3}, blocking=True
        )
    assert exc.value.translation_key == "invalid_current"
    assert wallbox.holding[131] == [10, 60]  # safe current + timeout untouched


async def _enable(hass, entry, key) -> str:
    """Enable a number entity that is disabled by default."""
    number = _eid(hass, "number", key)
    er.async_get(hass).async_update_entity(number, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    return number


async def _switch(hass, service: str) -> None:
    await hass.services.async_call(
        "switch", service, {ATTR_ENTITY_ID: _eid(hass, "switch", "charging_allowed")}, blocking=True
    )


async def test_setup_refuses_foreign_device(hass, entry, wallbox):
    wallbox.holding[141] = _ascii("XY", 1)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_no_write_if_address_now_belongs_to_another_device(hass, entry, wallbox):
    await _setup(hass, entry)
    wallbox.holding[141] = _ascii("XY", 1)
    with pytest.raises(HomeAssistantError) as exc:
        await _switch(hass, "turn_off")
    assert exc.value.translation_key == "unsupported_device"
    assert wallbox.holding[2000] == [10, 100, 6900]


async def test_limit_survives_reload_while_paused(hass, entry, wallbox):
    await _setup(hass, entry)
    await _switch(hass, "turn_off")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert float(hass.states.get(_eid(hass, "number", "current_limit")).state) == 10
    await _switch(hass, "turn_on")
    assert wallbox.holding[2000] == 10


async def test_limit_is_stored_as_soon_as_charging_is_paused(hass, entry, wallbox, hass_storage):
    """A crash gives no chance to save on shutdown."""
    await _setup(hass, entry)
    await _switch(hass, "turn_off")
    key = f"{DOMAIN}.{entry.entry_id}"
    assert hass_storage[key]["data"] == {"requested_limit": 10}
    await hass.services.async_call(
        "number", "set_value",
        {ATTR_ENTITY_ID: _eid(hass, "number", "current_limit"), "value": 8}, blocking=True,
    )
    assert hass_storage[key]["data"] == {"requested_limit": 8}
    assert await hass.config_entries.async_remove(entry.entry_id)
    assert key not in hass_storage


async def test_unknown_limit_resumes_with_minimum(hass, entry, wallbox):
    wallbox.holding[2000] = [0, 0, 6900]  # already paused on the very first start
    await _setup(hass, entry)
    await _switch(hass, "turn_on")
    assert wallbox.holding[2000] == 6


async def test_limit_above_maximum_can_be_resumed(hass, entry, wallbox):
    wallbox.holding[2000] = [32, 320, 22_000]
    await _setup(hass, entry)
    await _switch(hass, "turn_off")
    await _switch(hass, "turn_on")
    assert wallbox.holding[2000] == 16  # an 11 kW model


async def test_invalid_readings_are_unknown(hass, entry, wallbox):
    wallbox.holding[218] = _i32(-1)
    wallbox.holding[715] = [0xFFFF] + _i32(-1) + _i32(-1)
    wallbox.holding[105] = [0xFFFF] * 8
    wallbox.holding[2000] = [0xFFFF, 0xFFFF, 0xFFFF]
    await _setup(hass, entry)
    for platform, key in (
        ("sensor", "energy_total"), ("sensor", "charged_energy"), ("sensor", "charging_duration"),
        ("sensor", "max_charging_current"), ("binary_sensor", "fault"),
        ("switch", "charging_allowed"), ("number", "current_limit"),
    ):
        assert hass.states.get(_eid(hass, platform, key)).state == STATE_UNKNOWN, key


async def test_ocpp_unavailable_is_not_an_unavailable_entity(hass, entry, wallbox):
    wallbox.holding[104] = 8
    await _setup(hass, entry)
    assert hass.states.get(_eid(hass, "sensor", "ocpp_status")).state == "out_of_service"


async def test_rejected_secondary_block_does_not_break_setup(hass, entry, wallbox):
    wallbox.fail_read(152, IllegalDataAddressError())
    await _setup(hass, entry)
    assert hass.states.get(_eid(hass, "sensor", "ocpp_status")).state == "charging"


async def test_power_limit_uses_device_range(hass, entry, wallbox):
    await _setup(hass, entry)
    number = await _enable(hass, entry, "power_limit")
    assert hass.states.get(number).attributes["max"] == 11_000
    with pytest.raises(ServiceValidationError) as exc:  # the device would pause
        await hass.services.async_call(
            "number", "set_value", {ATTR_ENTITY_ID: number, "value": 1000}, blocking=True
        )
    assert exc.value.translation_key == "invalid_power"
    for value in (4140, 0):
        await hass.services.async_call(
            "number", "set_value", {ATTR_ENTITY_ID: number, "value": value}, blocking=True
        )
        assert wallbox.holding[2002] == value


async def test_comm_timeout_must_exceed_polling(hass, entry, wallbox):
    await _setup(hass, entry)
    number = await _enable(hass, entry, "comm_timeout_setting")
    assert hass.states.get(number).attributes["min"] == 30


async def test_diagnostics(hass, entry, wallbox):
    await _setup(hass, entry)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["registers"]["2000"] == [10, 100, 6900]
    assert diag["identity"]["protocol_version"] == "1.50"
    assert diag["data"]["ocpp_status"] == "charging"
    assert "192.0.2.10" not in str(diag) and "Garage" not in str(diag)


async def test_22_kw_model_offers_32_a(hass, entry, wallbox):
    wallbox.holding[2010] = [2, 0, 4140, 22_080]
    await _setup(hass, entry)
    number = _eid(hass, "number", "current_limit")
    assert hass.states.get(number).attributes["max"] == 32
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: number, "value": 32}, blocking=True
    )
    assert wallbox.holding[2000] == 32
    await _switch(hass, "turn_off")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _switch(hass, "turn_on")
    assert wallbox.holding[2000] == 32


async def test_11_kw_model_stays_at_16_a(hass, entry, wallbox):
    await _setup(hass, entry)
    number = _eid(hass, "number", "current_limit")
    assert hass.states.get(number).attributes["max"] == 16
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "number", "set_value", {ATTR_ENTITY_ID: number, "value": 17}, blocking=True
        )
    assert wallbox.holding[2000] == [10, 100, 6900]


@pytest.mark.parametrize(
    ("device_id", "manufacturer"), [("AM", "MENNEKES"), ("LK", "KOSTAL"), ("VI", "Viessmann")]
)
async def test_manufacturers(hass, entry, wallbox, device_id, manufacturer):
    wallbox.holding[141] = _ascii(device_id, 1)
    await _setup(hass, entry)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, UID), entry.entry_id)
    assert device.manufacturer == manufacturer
    await _switch(hass, "turn_off")
    assert wallbox.holding[2000] == 0
