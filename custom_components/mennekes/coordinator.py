"""DataUpdateCoordinator for the MENNEKES AMTRON wallbox."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from modbus_connection import ModbusError

from .const import DOMAIN, SCAN_INTERVAL
from .device import Identity, InvalidCurrentError, Wallbox

_LOGGER = logging.getLogger(__name__)

type MennekesConfigEntry = ConfigEntry[MennekesCoordinator]


def hems_issue_id(entry: ConfigEntry) -> str:
    """Repairs issue raised while the wallbox Modbus server has HEMS switched off."""
    return f"hems_inactive_{entry.entry_id}"


class MennekesCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls all register blocks in one cycle for all entities."""

    config_entry: MennekesConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MennekesConfigEntry,
        wallbox: Wallbox,
        identity: Identity,
    ) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=SCAN_INTERVAL
        )
        self.wallbox = wallbox
        self.identity = identity
        # Last non-zero HEMS current limit: restored when charging is resumed.
        self.requested_limit = 16

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await self.wallbox.async_poll()
        except ModbusError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="communication_error",
                translation_placeholders={"error": str(err)},
            ) from err
        if (limit := data.get("hems_current_limit")) and limit > 0:
            self.requested_limit = limit
        self._update_repair_issue(data)
        return data

    def _update_repair_issue(self, data: dict[str, Any]) -> None:
        """Tell the user when HEMS is switched off in the wallbox.

        "Read only" is a deliberate monitoring setup (control entities are just
        unavailable), so only "inactive" raises an issue.
        """
        issue_id = hems_issue_id(self.config_entry)
        if data.get("hems_config") == "inactive":
            ir.async_create_issue(
                self.hass, DOMAIN, issue_id, is_fixable=False,
                severity=ir.IssueSeverity.WARNING, translation_key="hems_inactive",
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    async def async_write(self, write: Callable[[], Awaitable[None]]) -> None:
        """Run a wallbox write, map errors for the UI and re-read the real state."""
        if self.data.get("hems_config") != "read_write":
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="hems_not_writable_error")
        try:
            await write()
        except InvalidCurrentError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="invalid_current"
            ) from err
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_value",
                translation_placeholders={"error": str(err)},
            ) from err
        except ModbusError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_error",
                translation_placeholders={"error": str(err)},
            ) from err
        # Not async_request_refresh(): its debouncer would delay a second write's refresh.
        await self.async_refresh()
