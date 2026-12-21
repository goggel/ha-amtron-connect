"""Switch: pause / resume charging by writing 0 A / the last limit (phase 2)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import AmtronConfigEntry, AmtronCoordinator
from .entity import AmtronEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: AmtronConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    if "hems_current_limit" in coordinator.data:
        async_add_entities([AmtronChargingSwitch(coordinator)])


class AmtronChargingSwitch(AmtronEntity, SwitchEntity):
    """ON = HEMS limit > 0 A. OFF writes 0 A, ON restores the last non-zero limit."""

    _attr_translation_key = "charging_allowed"

    def __init__(self, coordinator: AmtronCoordinator) -> None:
        super().__init__(coordinator, "charging_allowed", "hems_current_limit")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.get("hems_config") == "read_write"

    @property
    def is_on(self) -> bool | None:
        limit = self.coordinator.data["hems_current_limit"]
        return None if limit is None else limit > 0

    async def async_turn_on(self, **kwargs: Any) -> None:
        limit = self.coordinator.resume_limit
        await self.coordinator.async_write(
            lambda: self.coordinator.wallbox.async_set_current_limit(limit, self.coordinator.max_current)
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write(
            lambda: self.coordinator.wallbox.async_set_current_limit(0)
        )
