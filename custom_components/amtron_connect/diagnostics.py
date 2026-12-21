"""Diagnostics: the raw registers of the last poll and how they were decoded."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .coordinator import AmtronConfigEntry

TO_REDACT = {CONF_HOST, "device_name"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AmtronConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry (no extra Modbus requests)."""
    coordinator = entry.runtime_data
    wallbox = coordinator.wallbox
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "identity": async_redact_data(asdict(coordinator.identity), TO_REDACT),
        "protocol_15": wallbox.v15,
        "unsupported_blocks": sorted(wallbox.unsupported),
        "last_update_success": coordinator.last_update_success,
        "requested_limit": coordinator.requested_limit,
        "data": coordinator.data,
        "registers": {str(address): words for address, words in sorted(wallbox.raw.items())},
    }
