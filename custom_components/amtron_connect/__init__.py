"""AMTRON Connect: MENNEKES AMTRON wallboxes over Modbus TCP (core ``modbus`` integration)."""

from __future__ import annotations

from homeassistant.components.modbus import async_get_unit
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from modbus_connection import ModbusError, ModbusTcpParams

from .const import CONF_UNIT_ID, DOMAIN
from .coordinator import AmtronConfigEntry, AmtronCoordinator, hems_issue_id, limit_store
from .device import MANUFACTURERS, Wallbox

PLATFORMS = [Platform.BINARY_SENSOR, Platform.NUMBER, Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: AmtronConfigEntry) -> bool:
    """Set up a wallbox from a config entry."""
    # The shared connection serializes requests and reconnects on demand;
    # asking for a unit does no I/O.
    unit = async_get_unit(
        hass,
        entry,
        ModbusTcpParams(host=entry.data[CONF_HOST], port=entry.data[CONF_PORT]),
        entry.data[CONF_UNIT_ID],
    )
    wallbox = Wallbox(unit)
    try:
        identity = await wallbox.async_read_identity()
    except ModbusError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"error": str(err)},
        ) from err

    if identity.device_id not in MANUFACTURERS:
        # E.g. the wallbox got a new IP address and another Modbus device has the old one.
        raise ConfigEntryNotReady(translation_domain=DOMAIN, translation_key="unsupported_device")

    coordinator = AmtronCoordinator(hass, entry, wallbox, identity)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AmtronConfigEntry) -> bool:
    """Unload a config entry."""
    # Also covers removal and disabling, which unload first; a reload re-creates
    # the issue on its first poll if it still applies.
    ir.async_delete_issue(hass, DOMAIN, hems_issue_id(entry))
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_save_limit()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: AmtronConfigEntry) -> None:
    """Delete the stored charging limit with the entry."""
    await limit_store(hass, entry).async_remove()
