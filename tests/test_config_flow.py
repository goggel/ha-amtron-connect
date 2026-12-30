"""Config flow: user step, errors, duplicates, reconfigure, DHCP discovery."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.components.dhcp.models import DATA_DHCP, DHCPData, DhcpMatchers
from homeassistant.config_entries import SOURCE_DHCP, SOURCE_IGNORE, SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from modbus_connection import ModbusTimeoutError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.amtron_connect.const import CONF_UNIT_ID, DOMAIN, MAC_PREFIXES

from .conftest import ENTRY_DATA, _ascii

NEW = {CONF_HOST: "192.0.2.99", CONF_PORT: 502, CONF_UNIT_ID: 1}


async def test_user_flow_creates_entry(hass: HomeAssistant, wallbox):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Garage"  # device name register
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id is None  # no hardware id; duplicates matched by data


async def test_user_flow_cannot_connect_then_recovers(hass: HomeAssistant, wallbox):
    wallbox.fail_requests(ModbusTimeoutError())
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}

    wallbox.fail_requests(None)  # device is back
    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_duplicate_aborts(hass: HomeAssistant, wallbox, entry):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reconfigure_changes_host(hass: HomeAssistant, wallbox, entry):
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], NEW)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_HOST] == "192.0.2.99"
    await hass.async_block_till_done()  # let the reload that reconfigure triggers finish


async def test_user_flow_rejects_other_device(hass: HomeAssistant, wallbox):
    wallbox.holding[141] = _ascii("XY", 1)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unsupported_device"}


async def test_user_flow_unexpected_error(hass: HomeAssistant, wallbox):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    with patch(
        "custom_components.amtron_connect.config_flow._async_probe", side_effect=RuntimeError("boom")
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unknown"}


async def test_new_wallbox_at_old_ip_after_reconfigure(hass: HomeAssistant, wallbox, entry):
    result = await entry.start_reconfigure_flow(hass)
    await hass.config_entries.flow.async_configure(result["flow_id"], NEW)
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_reconfigure_onto_other_entry_aborts(hass: HomeAssistant, wallbox, entry):
    other = MockConfigEntry(domain=DOMAIN, data=NEW, title="Carport")
    other.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], NEW)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "192.0.2.10"


async def test_reconfigure_same_connection_is_allowed(hass: HomeAssistant, wallbox, entry):
    """Re-submitting the entry's own settings must not abort as a duplicate of itself."""
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()


MAC = "e0:ae:b2:11:22:33"


async def _discover(hass: HomeAssistant, ip: str = "192.0.2.10", mac: str = MAC):
    info = DhcpServiceInfo(ip=ip, hostname="", macaddress=mac.replace(":", ""))
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=info
    )


async def test_dhcp_discovery_creates_entry(hass: HomeAssistant, wallbox):
    result = await _discover(hass)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "discovery_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Garage"
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id == MAC


async def test_dhcp_ignores_other_device(hass: HomeAssistant, wallbox):
    wallbox.holding[141] = _ascii("XY", 1)
    result = await _discover(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unsupported_device"


async def test_dhcp_does_not_contact_other_manufacturer(hass: HomeAssistant, wallbox):
    with patch("custom_components.amtron_connect.config_flow._async_probe") as probe:
        result = await _discover(hass, mac="7c:70:bc:11:22:33")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unsupported_device"
    probe.assert_not_called()


async def test_dhcp_ignores_device_without_modbus(hass: HomeAssistant, wallbox):
    wallbox.fail_requests(ModbusTimeoutError())
    result = await _discover(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_dhcp_learns_mac_then_follows_new_ip(hass: HomeAssistant, wallbox, entry):
    result = await _discover(hass)
    assert result["reason"] == "already_configured"
    assert entry.unique_id == MAC

    result = await _discover(hass, "192.0.2.99")
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "192.0.2.99"
    await hass.async_block_till_done()


async def test_reconfigure_to_other_host_forgets_mac(hass: HomeAssistant, wallbox, entry):
    await _discover(hass)
    result = await entry.start_reconfigure_flow(hass)
    await hass.config_entries.flow.async_configure(result["flow_id"], NEW)
    assert entry.unique_id is None
    await hass.async_block_till_done()


async def test_discovered_then_added_by_hand(hass: HomeAssistant, wallbox):
    discovered = await _discover(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)
    result = await hass.config_entries.flow.async_configure(discovered["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    await hass.async_block_till_done()


@pytest.fixture
def seen(hass: HomeAssistant):
    """Pretend the dhcp integration runs; returns a function that makes it see a device."""
    data = DHCPData(DhcpMatchers(set(), {}, {}))
    hass.data[DATA_DHCP] = data
    hass.config.components.add("dhcp")

    def see(ip: str, mac: str = MAC) -> None:
        data.address_data[mac.replace(":", "")] = {"hostname": "", "ip": ip}

    return see


async def _add_by_hand(hass: HomeAssistant, data=ENTRY_DATA):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    return result


def test_mac_prefixes_match_manifest():
    path = Path(__file__).parent.parent / "custom_components" / DOMAIN / "manifest.json"
    matchers = [m["macaddress"] for m in json.loads(path.read_text())["dhcp"]]
    assert matchers == [p.replace(":", "").upper() + "*" for p in MAC_PREFIXES]


async def test_added_by_hand_after_dhcp_saw_it(hass: HomeAssistant, wallbox, seen):
    """dhcp does not report the wallbox again, so the MAC has to be looked up."""
    seen("192.0.2.10")
    await _discover(hass)
    entry = (await _add_by_hand(hass))["result"]
    assert entry.unique_id == MAC
    assert not hass.config_entries.flow.async_progress()  # pending discovery is gone

    result = await _discover(hass, "192.0.2.99")
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "192.0.2.99"
    await hass.async_block_till_done()


async def test_added_by_hand_replaces_ignored_discovery(hass: HomeAssistant, wallbox, seen):
    MockConfigEntry(domain=DOMAIN, data={}, unique_id=MAC, source=SOURCE_IGNORE).add_to_hass(hass)
    seen("192.0.2.10")
    entry = (await _add_by_hand(hass))["result"]
    assert entry.unique_id == MAC
    assert hass.config_entries.async_entries(DOMAIN) == [entry]


async def test_added_by_hand_behind_other_device(hass: HomeAssistant, wallbox, seen):
    """A Modbus proxy's MAC is not the wallbox's; it may serve several unit ids."""
    seen("192.0.2.10", "02:00:00:00:00:01")
    assert (await _add_by_hand(hass))["result"].unique_id is None


async def test_reconfigure_learns_mac_of_new_host(hass: HomeAssistant, wallbox, entry, seen):
    seen("192.0.2.99")
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], NEW)
    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == MAC
    await hass.async_block_till_done()


async def test_reconfigure_onto_wallbox_of_other_entry(hass: HomeAssistant, wallbox, entry, seen):
    other = MockConfigEntry(domain=DOMAIN, data={**NEW, CONF_UNIT_ID: 2}, unique_id=MAC)
    other.add_to_hass(hass)
    seen("192.0.2.99")
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], NEW)
    assert result["reason"] == "already_configured"
    assert entry.data == ENTRY_DATA


async def test_dhcp_new_ip_replaces_unconfirmed_discovery(hass: HomeAssistant, wallbox):
    await _discover(hass)
    result = await _discover(hass, "192.0.2.99")
    assert [f["flow_id"] for f in hass.config_entries.flow.async_progress()] == [result["flow_id"]]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["data"][CONF_HOST] == "192.0.2.99"
    await hass.async_block_till_done()


async def test_dhcp_recognizes_entry_with_host_name(hass: HomeAssistant, wallbox):
    entry = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, CONF_HOST: "wallbox.lan"})
    entry.add_to_hass(hass)
    with patch.object(
        hass.loop, "getaddrinfo", return_value=[(0, 0, 0, "", ("192.0.2.10", 0))]
    ):
        result = await _discover(hass)
    assert result["reason"] == "already_configured"
    assert entry.unique_id == MAC

    # DNS follows the wallbox: keep the name.
    result = await _discover(hass, "192.0.2.99")
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "wallbox.lan"


async def test_dhcp_unresolvable_host_name_does_not_block(hass: HomeAssistant, wallbox):
    entry = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, CONF_HOST: "wallbox.lan"})
    entry.add_to_hass(hass)
    with patch.object(hass.loop, "getaddrinfo", side_effect=OSError):
        result = await _discover(hass)
    assert result["type"] is FlowResultType.FORM
    assert entry.unique_id is None
