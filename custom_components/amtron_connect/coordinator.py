"""DataUpdateCoordinator for the wallbox."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from modbus_connection import ModbusError

from .const import DOMAIN, SCAN_INTERVAL
from .device import (
    MAX_CURRENT_32A,
    MIN_CURRENT,
    Identity,
    InvalidCurrentError,
    InvalidPowerError,
    Wallbox,
    max_current,
)

_LOGGER = logging.getLogger(__name__)

SAVE_DELAY = 60  # seconds; a changing limit (e.g. PV surplus) is not written every time

type AmtronConfigEntry = ConfigEntry[AmtronCoordinator]


def hems_issue_id(entry: ConfigEntry) -> str:
    """Repairs issue raised while the wallbox Modbus server has HEMS switched off."""
    return f"hems_inactive_{entry.entry_id}"


def limit_store(hass: HomeAssistant, entry: ConfigEntry) -> Store[dict[str, int]]:
    """Storage for the limit to resume with; a paused wallbox only reports 0 A."""
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")


class AmtronCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls all register blocks in one cycle for all entities."""

    config_entry: AmtronConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: AmtronConfigEntry,
        wallbox: Wallbox,
        identity: Identity,
    ) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=SCAN_INTERVAL
        )
        self.wallbox = wallbox
        self.identity = identity
        # Last non-zero HEMS current limit: restored when charging is resumed. Until one
        # is known, resume with the minimum rather than more than the user had chosen.
        self.requested_limit = MIN_CURRENT
        self._store = limit_store(hass, entry)
        self._limit_saved = True

    async def _async_setup(self) -> None:
        """Load the limit from before the restart (runs once, before the first poll)."""
        if stored := await self._store.async_load():
            self.requested_limit = stored["requested_limit"]

    @callback
    def remember_limit(self, amps: int) -> None:
        """Remember the limit to resume with."""
        amps = max(MIN_CURRENT, min(amps, MAX_CURRENT_32A))
        if amps != self.requested_limit:
            self.requested_limit = amps
            self._limit_saved = False
            self._store.async_delay_save(self._limit_data, SAVE_DELAY)

    @property
    def max_current(self) -> int:
        """Highest current limit this wallbox accepts."""
        return max_current(self.data)

    @property
    def resume_limit(self) -> int:
        """The limit that charging resumes with."""
        return min(self.requested_limit, self.max_current)

    @callback
    def _limit_data(self) -> dict[str, int]:
        return {"requested_limit": self.requested_limit}

    async def async_save_limit(self) -> None:
        """Write a changed limit now instead of after the delay."""
        if not self._limit_saved:
            await self._store.async_save(self._limit_data())
            self._limit_saved = True

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await self.wallbox.async_poll()
        except ModbusError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="communication_error",
                translation_placeholders={"error": str(err)},
            ) from err
        if limit := data.get("hems_current_limit"):
            self.remember_limit(limit)
        elif limit == 0:
            # Paused: from now on only our copy knows the limit.
            await self.async_save_limit()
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
            # The address may belong to another Modbus device since setup (new DHCP lease).
            if await self.wallbox.async_read_device_id() != self.identity.device_id:
                raise HomeAssistantError(translation_domain=DOMAIN, translation_key="unsupported_device")
            await write()
        except InvalidCurrentError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_current",
                translation_placeholders={"max": str(err.maximum)},
            ) from err
        except InvalidPowerError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_power",
                translation_placeholders={"min": str(err.minimum), "max": str(err.maximum)},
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
