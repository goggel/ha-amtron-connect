"""Number entities: HEMS current/power limit and failsafe settings (phase 2)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import EntityCategory, UnitOfElectricCurrent, UnitOfPower, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SCAN_INTERVAL
from .coordinator import AmtronConfigEntry, AmtronCoordinator
from .device import MIN_CURRENT
from .entity import AmtronEntity

PARALLEL_UPDATES = 1

# Polling is what keeps the wallbox from falling back to Safe Current: leave room for two
# failed polls.
MIN_COMM_TIMEOUT = 3 * int(SCAN_INTERVAL.total_seconds())

# Used while the wallbox does not report its own power range (registers 2012/2013).
FALLBACK_MIN_POWER = 1380  # 1 phase * 6 A * 230 V
FALLBACK_MAX_POWER = 22000


def _power_range(data: dict[str, Any]) -> tuple[int, int]:
    """Power limits accepted by the wallbox besides 0 W."""
    return (
        data.get("hems_power_min") or FALLBACK_MIN_POWER,
        data.get("hems_power_max") or FALLBACK_MAX_POWER,
    )


@dataclass(frozen=True, kw_only=True)
class AmtronNumberDescription(NumberEntityDescription):
    data_key: str
    set_fn: Callable[[AmtronCoordinator, int], Awaitable[None]]
    max_fn: Callable[[AmtronCoordinator], int] | None = None  # overrides native_max_value


DESCRIPTIONS: tuple[AmtronNumberDescription, ...] = (
    # 6 A..max_current. Pausing (0 A) is the "charging allowed" switch, so 0 is not offered here.
    AmtronNumberDescription(
        key="current_limit", translation_key="current_limit", data_key="hems_current_limit",
        device_class=NumberDeviceClass.CURRENT, native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        native_min_value=MIN_CURRENT, native_step=1, mode=NumberMode.SLIDER,
        max_fn=lambda c: c.max_current,
        set_fn=lambda c, v: c.wallbox.async_set_current_limit(v, c.max_current),
    ),
    AmtronNumberDescription(
        key="power_limit", translation_key="power_limit", data_key="hems_power_limit",
        device_class=NumberDeviceClass.POWER, native_unit_of_measurement=UnitOfPower.WATT,
        native_min_value=0, native_step=10, mode=NumberMode.BOX,
        entity_registry_enabled_default=False,
        max_fn=lambda c: _power_range(c.data)[1],
        set_fn=lambda c, v: c.wallbox.async_set_power_limit(v, *_power_range(c.data)),
    ),
    AmtronNumberDescription(
        key="safe_current_setting", translation_key="safe_current_setting", data_key="safe_current",
        device_class=NumberDeviceClass.CURRENT, native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        native_min_value=0, native_step=1, mode=NumberMode.BOX,
        entity_category=EntityCategory.CONFIG, entity_registry_enabled_default=False,
        max_fn=lambda c: c.max_current,
        set_fn=lambda c, v: c.wallbox.async_set_safe_current(v, c.max_current),
    ),
    AmtronNumberDescription(
        key="comm_timeout_setting", translation_key="comm_timeout_setting", data_key="comm_timeout",
        device_class=NumberDeviceClass.DURATION, native_unit_of_measurement=UnitOfTime.SECONDS,
        native_min_value=MIN_COMM_TIMEOUT, native_max_value=3600, native_step=1, mode=NumberMode.BOX,
        entity_category=EntityCategory.CONFIG, entity_registry_enabled_default=False,
        set_fn=lambda c, v: c.wallbox.async_set_comm_timeout(v),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: AmtronConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    # Created whenever the device speaks protocol 1.5; availability follows HEMS mode.
    if "hems_config" in coordinator.data:
        async_add_entities(
            AmtronNumber(coordinator, d) for d in DESCRIPTIONS if d.data_key in coordinator.data
        )


class AmtronNumber(AmtronEntity, NumberEntity):
    entity_description: AmtronNumberDescription

    def __init__(self, coordinator: AmtronCoordinator, description: AmtronNumberDescription) -> None:
        super().__init__(coordinator, description.key, description.data_key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.get("hems_config") == "read_write"

    @property
    def native_max_value(self) -> float:
        if self.entity_description.max_fn:
            return self.entity_description.max_fn(self.coordinator)
        return super().native_max_value

    @property
    def native_value(self) -> float | None:
        value = self.coordinator.data[self.entity_description.data_key]
        if self.entity_description.key == "current_limit" and value == 0:
            # Paused: show the limit that charging will resume with.
            return self.coordinator.resume_limit
        return value

    async def async_set_native_value(self, value: float) -> None:
        amps_paused = (
            self.entity_description.key == "current_limit"
            and self.coordinator.data.get("hems_current_limit") == 0
        )
        if amps_paused:
            # Charging is paused on purpose: only remember the new limit, do not resume.
            self.coordinator.remember_limit(int(value))
            await self.coordinator.async_save_limit()
            self.async_write_ha_state()
            return
        await self.coordinator.async_write(
            lambda: self.entity_description.set_fn(self.coordinator, int(value))
        )
