"""Base entity."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import MennekesCoordinator


class MennekesEntity(CoordinatorEntity[MennekesCoordinator]):
    _attr_has_entity_name = True

    def __init__(
        self, coordinator: MennekesCoordinator, key: str, required_key: str | None = None
    ) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._key = key
        self._required_key = required_key or key  # data key that must be present to be available
        # Entries from 0.1.0 have a host-based unique id; newer ones have none.
        base_id = entry.unique_id or entry.entry_id
        self._attr_unique_id = f"{base_id}_{key}"
        ident = coordinator.identity
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, base_id)},
            manufacturer="MENNEKES",
            model=ident.model or "AMTRON",
            name=ident.device_name or ident.model or "AMTRON",
            sw_version=ident.firmware,
        )

    @property
    def available(self) -> bool:
        return super().available and self._required_key in self.coordinator.data
