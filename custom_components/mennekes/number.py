"""Number entities: HEMS current/power limit and failsafe settings (phase 2)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import EntityCategory, UnitOfElectricCurrent, UnitOfPower, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import MennekesConfigEntry, MennekesCoordinator
from .device import Wallbox
from .entity import MennekesEntity

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class MennekesNumberDescription(NumberEntityDescription):
    data_key: str
    set_fn: Callable[[Wallbox, int], Awaitable[None]]


DESCRIPTIONS: tuple[MennekesNumberDescription, ...] = (
    # 6..16 A. Pausing (0 A) is the "charging allowed" switch, so 0 is not offered here.
    MennekesNumberDescription(
        key="current_limit", translation_key="current_limit", data_key="hems_current_limit",
        device_class=NumberDeviceClass.CURRENT, native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        native_min_value=6, native_max_value=16, native_step=1, mode=NumberMode.SLIDER,
        set_fn=lambda w, v: w.async_set_current_limit(v),
    ),
    MennekesNumberDescription(
        key="power_limit", translation_key="power_limit", data_key="hems_power_limit",
        device_class=NumberDeviceClass.POWER, native_unit_of_measurement=UnitOfPower.WATT,
        native_min_value=0, native_max_value=22000, native_step=10, mode=NumberMode.BOX,
        entity_registry_enabled_default=False,
        set_fn=lambda w, v: w.async_set_power_limit(v),
    ),
    MennekesNumberDescription(
        key="safe_current_setting", translation_key="safe_current_setting", data_key="safe_current",
        device_class=NumberDeviceClass.CURRENT, native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        native_min_value=0, native_max_value=16, native_step=1, mode=NumberMode.BOX,
        entity_category=EntityCategory.CONFIG, entity_registry_enabled_default=False,
        set_fn=lambda w, v: w.async_set_safe_current(v),
    ),
    MennekesNumberDescription(
        key="comm_timeout_setting", translation_key="comm_timeout_setting", data_key="comm_timeout",
        device_class=NumberDeviceClass.DURATION, native_unit_of_measurement=UnitOfTime.SECONDS,
        native_min_value=1, native_max_value=3600, native_step=1, mode=NumberMode.BOX,
        entity_category=EntityCategory.CONFIG, entity_registry_enabled_default=False,
        set_fn=lambda w, v: w.async_set_comm_timeout(v),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MennekesConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    # Created whenever the device speaks protocol 1.5; availability follows HEMS mode.
    if "hems_config" in coordinator.data:
        async_add_entities(
            MennekesNumber(coordinator, d) for d in DESCRIPTIONS if d.data_key in coordinator.data
        )


class MennekesNumber(MennekesEntity, NumberEntity):
    entity_description: MennekesNumberDescription

    def __init__(self, coordinator: MennekesCoordinator, description: MennekesNumberDescription) -> None:
        super().__init__(coordinator, description.key, description.data_key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.get("hems_config") == "read_write"

    @property
    def native_value(self) -> float | None:
        value = self.coordinator.data[self.entity_description.data_key]
        if self.entity_description.key == "current_limit" and value == 0:
            # Paused: show the limit that charging will resume with.
            return self.coordinator.requested_limit
        return value

    async def async_set_native_value(self, value: float) -> None:
        amps_paused = (
            self.entity_description.key == "current_limit"
            and self.coordinator.data.get("hems_current_limit") == 0
        )
        if amps_paused:
            # Charging is paused on purpose: only remember the new limit, do not resume.
            self.coordinator.requested_limit = int(value)
            self.async_write_ha_state()
            return
        await self.coordinator.async_write(
            lambda: self.entity_description.set_fn(self.coordinator.wallbox, int(value))
        )
