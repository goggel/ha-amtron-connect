"""Base entity."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AmtronCoordinator
from .device import MANUFACTURERS


class AmtronEntity(CoordinatorEntity[AmtronCoordinator]):
    _attr_has_entity_name = True

    def __init__(
        self, coordinator: AmtronCoordinator, key: str, required_key: str | None = None
    ) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._key = key
        self._required_key = required_key or key  # data key that must be present to be available
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        ident = coordinator.identity
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            manufacturer=MANUFACTURERS[ident.device_id],
            model=ident.model or None,
            name=ident.device_name or ident.model or "Wallbox",
            sw_version=ident.firmware,
        )

    @property
    def available(self) -> bool:
        return super().available and self._required_key in self.coordinator.data
