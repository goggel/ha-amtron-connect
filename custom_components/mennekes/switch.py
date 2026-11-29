"""Switch: pause / resume charging by writing 0 A / the last limit (phase 2)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import MennekesConfigEntry, MennekesCoordinator
from .entity import MennekesEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: MennekesConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    if "hems_current_limit" in coordinator.data:
        async_add_entities([MennekesChargingSwitch(coordinator)])


class MennekesChargingSwitch(MennekesEntity, SwitchEntity):
    """ON = HEMS limit > 0 A. OFF writes 0 A, ON restores the last non-zero limit."""

    _attr_translation_key = "charging_allowed"

    def __init__(self, coordinator: MennekesCoordinator) -> None:
        super().__init__(coordinator, "charging_allowed", "hems_current_limit")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.get("hems_config") == "read_write"

    @property
    def is_on(self) -> bool:
        return self.coordinator.data["hems_current_limit"] > 0

    async def async_turn_on(self, **kwargs: Any) -> None:
        limit = self.coordinator.requested_limit
        await self.coordinator.async_write(
            lambda: self.coordinator.wallbox.async_set_current_limit(limit)
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write(
            lambda: self.coordinator.wallbox.async_set_current_limit(0)
        )
