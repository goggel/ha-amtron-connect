"""Sensors (read-only, phase 1)."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import device as dev
from .coordinator import AmtronConfigEntry
from .entity import AmtronEntity


@dataclass(frozen=True, kw_only=True)
class AmtronSensorDescription(SensorEntityDescription):
    scale: float = 1  # raw value -> HA unit


def _enum(key: str, table: dict[int, str], **kw) -> AmtronSensorDescription:
    return AmtronSensorDescription(
        key=key, translation_key=key, device_class=SensorDeviceClass.ENUM,
        options=sorted(set(table.values())), **kw,
    )


_A = UnitOfElectricCurrent.AMPERE
_ENERGY = {"device_class": SensorDeviceClass.ENERGY, "native_unit_of_measurement": UnitOfEnergy.WATT_HOUR}

DESCRIPTIONS: tuple[AmtronSensorDescription, ...] = (
    _enum("ocpp_status", dev.OCPP_STATUS),
    _enum("vehicle_state", dev.VEHICLE_STATE),
    _enum("plug_lock_status", dev.PLUG_LOCK_STATUS, entity_registry_enabled_default=False),
    _enum("hems_config", dev.HEMS_CONFIG),
    _enum("phase_switch_mode", dev.PHASE_SWITCH_MODE, entity_registry_enabled_default=False),
    _enum("assigned_phases", dev.ASSIGNED_PHASES, entity_registry_enabled_default=False),
    _enum("authorization_status", dev.AUTH_STATUS, entity_registry_enabled_default=False),
    # Meter
    AmtronSensorDescription(key="energy_total", translation_key="energy_total",
        state_class=SensorStateClass.TOTAL_INCREASING, **_ENERGY),
    AmtronSensorDescription(key="power_total", translation_key="power_total",
        device_class=SensorDeviceClass.POWER, native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT),
    *(
        AmtronSensorDescription(key=f"{kind}_l{n}", translation_key=f"{kind}_l{n}", **kw)
        for n in (1, 2, 3)
        for kind, kw in (
            ("power", {"device_class": SensorDeviceClass.POWER,
                "native_unit_of_measurement": UnitOfPower.WATT, "state_class": SensorStateClass.MEASUREMENT,
                "entity_registry_enabled_default": False}),
            ("current", {"device_class": SensorDeviceClass.CURRENT,
                "native_unit_of_measurement": _A, "scale": 0.001, "suggested_display_precision": 2,
                "state_class": SensorStateClass.MEASUREMENT}),
            ("voltage", {"device_class": SensorDeviceClass.VOLTAGE,
                "native_unit_of_measurement": UnitOfElectricPotential.VOLT,
                "state_class": SensorStateClass.MEASUREMENT}),
        )
    ),
    # Session
    # Resets to 0 when a new session starts: TOTAL_INCREASING treats that drop as a
    # meter reset instead of negative energy in the long-term statistics.
    AmtronSensorDescription(key="charged_energy", translation_key="charged_energy",
        state_class=SensorStateClass.TOTAL_INCREASING, **_ENERGY),
    AmtronSensorDescription(key="charging_duration", translation_key="charging_duration",
        device_class=SensorDeviceClass.DURATION, native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.MINUTES),
    *(
        AmtronSensorDescription(key=k, translation_key=k, device_class=SensorDeviceClass.CURRENT,
            native_unit_of_measurement=_A, state_class=SensorStateClass.MEASUREMENT)
        for k in ("signaled_current", "operator_current_limit", "min_charging_current",
                  "max_charging_current", "hems_current_limit", "safe_current")
    ),
    AmtronSensorDescription(key="hems_power_limit", translation_key="hems_power_limit",
        device_class=SensorDeviceClass.POWER, native_unit_of_measurement=UnitOfPower.WATT),
    AmtronSensorDescription(key="comm_timeout", translation_key="comm_timeout",
        device_class=SensorDeviceClass.DURATION, native_unit_of_measurement=UnitOfTime.SECONDS,
        entity_registry_enabled_default=False),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: AmtronConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        AmtronSensor(coordinator, d) for d in DESCRIPTIONS if d.key in coordinator.data
    )


class AmtronSensor(AmtronEntity, SensorEntity):
    entity_description: AmtronSensorDescription

    def __init__(self, coordinator, description: AmtronSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self):
        value = self.coordinator.data[self._key]
        if value is None or self.entity_description.scale == 1:
            return value
        return value * self.entity_description.scale
