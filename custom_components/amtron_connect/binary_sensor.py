"""Binary sensors (read-only, phase 1)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import AmtronConfigEntry
from .entity import AmtronEntity


def _known(value: str | None, test: Callable[[str], bool]) -> bool | None:
    """Unknown enum values decode to None: report unknown, not off."""
    return None if value is None else test(value)


def _fault(data: dict[str, Any]) -> bool | None:
    codes = [data[f"error_code_{i}"] for i in range(1, 5)]
    if any(codes):
        return True
    return None if None in codes else False


@dataclass(frozen=True, kw_only=True)
class AmtronBinaryDescription(BinarySensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], bool | None]
    required_key: str


DESCRIPTIONS: tuple[AmtronBinaryDescription, ...] = (
    AmtronBinaryDescription(
        key="relay", translation_key="relay", required_key="relay_state",
        device_class=BinarySensorDeviceClass.POWER, value_fn=lambda d: d["relay_state"] == 1,
    ),
    AmtronBinaryDescription(
        key="charging", translation_key="charging", required_key="ocpp_status",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
        value_fn=lambda d: _known(d["ocpp_status"], lambda v: v == "charging"),
    ),
    AmtronBinaryDescription(
        key="ev_connected", translation_key="ev_connected", required_key="vehicle_state",
        device_class=BinarySensorDeviceClass.PLUG,
        value_fn=lambda d: _known(d["vehicle_state"], lambda v: v in ("b", "c", "d")),
    ),
    AmtronBinaryDescription(
        key="fault", translation_key="fault", required_key="error_code_1",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=_fault,
    ),
    AmtronBinaryDescription(
        key="hems_timeout", translation_key="hems_timeout", required_key="hems_comm_timeout_active",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda d: d["hems_comm_timeout_active"] == 1,
    ),
    AmtronBinaryDescription(
        key="phase_switch_running", translation_key="phase_switch_running",
        required_key="phase_switch_running", value_fn=lambda d: d["phase_switch_running"] == 1,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: AmtronConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        AmtronBinarySensor(coordinator, d)
        for d in DESCRIPTIONS
        if d.required_key in coordinator.data
    )


class AmtronBinarySensor(AmtronEntity, BinarySensorEntity):
    entity_description: AmtronBinaryDescription

    def __init__(self, coordinator, description: AmtronBinaryDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._required_key = description.required_key

    @property
    def is_on(self) -> bool | None:
        return self.entity_description.value_fn(self.coordinator.data)
