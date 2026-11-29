"""MENNEKES AMTRON wallbox integration (Modbus TCP, via the core ``modbus`` integration)."""

from __future__ import annotations

from homeassistant.components.modbus import async_get_unit
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from modbus_connection import ModbusError, ModbusTcpParams

from .const import CONF_UNIT_ID, DOMAIN
from .coordinator import MennekesConfigEntry, MennekesCoordinator, hems_issue_id
from .device import Wallbox

PLATFORMS = [Platform.BINARY_SENSOR, Platform.NUMBER, Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: MennekesConfigEntry) -> bool:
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

    # 0.1.0 raised this issue for read-only mode too; it is no longer managed.
    ir.async_delete_issue(hass, DOMAIN, f"hems_not_writable_{entry.entry_id}")

    coordinator = MennekesCoordinator(hass, entry, wallbox, identity)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MennekesConfigEntry) -> bool:
    """Unload a config entry."""
    # Also covers removal and disabling, which unload first; a reload re-creates
    # the issue on its first poll if it still applies.
    ir.async_delete_issue(hass, DOMAIN, hems_issue_id(entry))
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
