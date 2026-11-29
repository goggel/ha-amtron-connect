"""Config flow for the MENNEKES AMTRON wallbox."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from modbus_connection import ModbusError, ModbusTcpParams

from .const import CONF_UNIT_ID, DEFAULT_PORT, DEFAULT_UNIT_ID, DOMAIN
from .device import DEVICE_ID, Identity, Wallbox

_LOGGER = logging.getLogger(__name__)

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PORT, default=DEFAULT_PORT): vol.All(int, vol.Range(1, 65535)),
        vol.Required(CONF_UNIT_ID, default=DEFAULT_UNIT_ID): vol.All(int, vol.Range(0, 247)),
    }
)


async def _async_probe(hass: HomeAssistant, data: dict[str, Any]) -> Identity:
    async with async_get_temporary_unit(
        hass,
        ModbusTcpParams(host=data[CONF_HOST], port=data[CONF_PORT]),
        data[CONF_UNIT_ID],
    ) as unit:
        return await Wallbox(unit).async_read_identity()


async def _async_validate(
    hass: HomeAssistant, data: dict[str, Any], errors: dict[str, str]
) -> Identity | None:
    """Probe the device; fill ``errors`` and return None if it is not a usable AMTRON."""
    try:
        identity = await _async_probe(hass, data)
    except (ModbusError, HomeAssistantError):
        errors["base"] = "cannot_connect"
    except Exception:
        _LOGGER.exception("Unexpected error while probing the wallbox")
        errors["base"] = "unknown"
    else:
        if identity.device_id == DEVICE_ID:
            return identity
        errors["base"] = "not_amtron"
    return None


def _connection(data: dict[str, Any]) -> dict[str, Any]:
    return {k: data[k] for k in (CONF_HOST, CONF_PORT, CONF_UNIT_ID)}


class MennekesConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the UI setup flow.

    The register map has no serial number or MAC, so there is no stable device
    identifier: new entries get no unique id (entities use the entry id) and
    duplicates are detected by their connection settings. Entries created by
    0.1.0 keep their ``host_unitid`` unique id so their entities are unchanged.
    """

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._async_abort_entries_match(_connection(user_input))
            if identity := await _async_validate(self.hass, user_input, errors):
                return self.async_create_entry(
                    title=identity.device_name or identity.model or "AMTRON", data=user_input
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(STEP_USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change host/port/unit id (e.g. new IP) while keeping the entry and its entities."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            # Another entry already talking to this wallbox; this entry itself is excluded.
            self._async_abort_entries_match(_connection(user_input))
            if await _async_validate(self.hass, user_input, errors):
                return self.async_update_reload_and_abort(entry, data_updates=user_input)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(STEP_USER_SCHEMA, user_input or entry.data),
            errors=errors,
        )
