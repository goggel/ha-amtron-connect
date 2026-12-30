"""Config flow for AMTRON Connect."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from modbus_connection import ModbusError, ModbusTcpParams

from .const import CONF_UNIT_ID, DEFAULT_PORT, DEFAULT_UNIT_ID, DOMAIN
from .device import MANUFACTURERS, Identity, Wallbox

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
    """Probe the device; fill ``errors`` and return None if it is not a supported wallbox."""
    try:
        identity = await _async_probe(hass, data)
    except (ModbusError, HomeAssistantError):
        errors["base"] = "cannot_connect"
    except Exception:
        _LOGGER.exception("Unexpected error while probing the wallbox")
        errors["base"] = "unknown"
    else:
        if identity.device_id in MANUFACTURERS:
            return identity
        errors["base"] = "unsupported_device"
    return None


def _title(identity: Identity) -> str:
    return identity.device_name or identity.model or "Wallbox"


def _connection(data: dict[str, Any]) -> dict[str, Any]:
    return {k: data[k] for k in (CONF_HOST, CONF_PORT, CONF_UNIT_ID)}


class AmtronConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the UI setup flow.

    The register map has no serial number or MAC. Duplicates are therefore
    detected by connection settings, and entities use the entry id. The unique id
    is the MAC address reported by DHCP, if one was seen; it lets the entry follow
    the wallbox to a new IP address.
    """

    VERSION = 1

    _discovered: dict[str, Any]
    _discovered_title: str

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """Offer a device with a MENNEKES MAC prefix if it is a supported wallbox."""
        mac = format_mac(discovery_info.macaddress)
        host = discovery_info.ip
        await self.async_set_unique_id(mac)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})

        for entry in self._async_current_entries(include_ignore=False):
            if entry.data[CONF_HOST] == host:
                # Set up by hand: learn the MAC, so that an IP change is noticed.
                if entry.unique_id is None:
                    self.hass.config_entries.async_update_entry(entry, unique_id=mac)
                return self.async_abort(reason="already_configured")

        # The MAC prefixes also match other MENNEKES products: only offer what answers.
        self._discovered = {CONF_HOST: host, CONF_PORT: DEFAULT_PORT, CONF_UNIT_ID: DEFAULT_UNIT_ID}
        errors: dict[str, str] = {}
        identity = await _async_validate(self.hass, self._discovered, errors)
        if identity is None:
            return self.async_abort(reason=errors["base"])
        self._discovered_title = _title(identity)
        self.context["title_placeholders"] = {"name": self._discovered_title, "host": host}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user confirm a discovered wallbox."""
        # It may have been added by hand since it was discovered.
        self._async_abort_entries_match(_connection(self._discovered))
        if user_input is not None:
            return self.async_create_entry(title=self._discovered_title, data=self._discovered)
        self._set_confirm_only()
        return self.async_show_form(
            step_id="discovery_confirm",
            description_placeholders=self.context["title_placeholders"],
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._async_abort_entries_match(_connection(user_input))
            if identity := await _async_validate(self.hass, user_input, errors):
                return self.async_create_entry(title=_title(identity), data=user_input)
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
                # Another address may be another device: forget the MAC, DHCP reports it again.
                unique_id = entry.unique_id if user_input[CONF_HOST] == entry.data[CONF_HOST] else None
                return self.async_update_reload_and_abort(
                    entry, unique_id=unique_id, data_updates=user_input
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(STEP_USER_SCHEMA, user_input or entry.data),
            errors=errors,
        )
