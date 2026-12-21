"""Modbus TCP device layer for MENNEKES AMTRON 4You 400/500 and 4Business 600/700.

Register map: "AMTRON 4You 500 / 4Business 700 - Modbus TCP Server - Data
Points", protocol version 1.5, firmware 1.5.21 (all holding registers, port 502,
unit id 1):
https://www.mennekes.de/fileadmin/MEN-Deutschland/emobility/01_documents/04_installer/AMTRON-4You500-4Business700-Modbus-TCP-Register-v1.5.pdf

The document names the 500 and 700 series; the 400 and 600 series and the Kostal and
Viessmann variants use the same registers according to evcc (charger/bender.go).

This module has NO Home Assistant imports. It only needs an object that
implements the ``modbus_connection.ModbusUnit`` protocol (async
``read_holding_registers`` / ``write_register``), so it can be tested with a
fake unit and later be extracted into a standalone PyPI library.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

# --- Enumerations (value -> HA enum-sensor option key) -----------------------

OCPP_STATUS = {
    0: "undefined",
    1: "available",
    2: "preparing",
    3: "charging",
    4: "suspended_evse",
    5: "suspended_ev",
    6: "finishing",
    7: "reserved",
    8: "out_of_service",  # OCPP "Unavailable"; "unavailable" is reserved by HA
    9: "faulted",
}
VEHICLE_STATE = {1: "a", 2: "b", 3: "c", 4: "d", 5: "e"}
PLUG_LOCK_STATUS = {0: "undefined", 1: "open", 2: "closed", 3: "not_used", 4: "not_read"}
HEMS_CONFIG = {0: "inactive", 1: "read_only", 2: "read_write"}
PHASE_SWITCH_MODE = {0: "one_phase", 1: "three_phases", 2: "dynamic", 3: "only_if_no_ev"}
ASSIGNED_PHASES = {0: "none", 1: "one", 2: "three"}
AUTH_STATUS = {0: "autostart", 1: "authorized", 2: "not_authorized"}

# --- Writable registers (FC06/FC16) -------------------------------------------

MIN_CURRENT = 6  # A; lower values are turned into 0 A by the device
MAX_CURRENT = 16  # A; documented maximum for registers 131 and 2000
MAX_CURRENT_32A = 32  # A; hardware limit of the 7.4 kW (1 phase) and 22 kW (3 phases) models

REG_DEVICE_ID = 141  # 2 ASCII chars, see MANUFACTURERS; followed by the model (142-151)
# The document only knows "AM"; the other two come from evcc (charger/bender.go).
MANUFACTURERS = {"AM": "MENNEKES", "LK": "KOSTAL", "VI": "Viessmann"}
REG_HEMS_CURRENT_LIMIT = 2000  # uint16 [A]; 0 = pause, else 6..max_current() (protocol >= 1.5)
REG_HEMS_CURRENT_LIMIT_TENTH = 2001  # uint16 [0.1 A]
REG_HEMS_POWER_LIMIT = 2002  # uint16 [W]
REG_SAFE_CURRENT = 131  # uint16 [A]; 0 or 6..max_current()
REG_COMM_TIMEOUT = 132  # uint16 [s]

# --- Decoders (Modbus words are big-endian; 32-bit values hi-word first) ------
# NOTE: 32-bit word order is not stated in the PDF. High word first matches evcc and
# other projects tested on this hardware; not yet verified by this project.


def u16(w: list[int]) -> int:
    return w[0]


def u32(w: list[int]) -> int:
    return (w[0] << 16) | w[1]


def ascii_(w: list[int]) -> str:
    raw = b"".join(x.to_bytes(2, "big") for x in w)
    return raw.split(b"\0", 1)[0].decode("ascii", "replace").strip()


def u16_valid(w: list[int]) -> int | None:
    """uint16 where 0xFFFF means "not available"."""
    return None if w[0] == 0xFFFF else w[0]


def u31(w: list[int]) -> int | None:
    """32-bit reading; None if the sign bit is set.

    0xFFFFFFFF marks unavailable data and other values with the sign bit set were
    seen while the charger restarts (evcc, charger/bender.go). None of these
    readings is ever negative on a charger, and passing them on would corrupt the
    long-term energy statistics.
    """
    v = u32(w)
    return None if v & 0x80000000 else v


def error_bits(w: list[int]) -> int | None:
    """Bit-coded error word; all bits set means "not available"."""
    v = u32(w)
    return None if v == 0xFFFFFFFF else v


def supports_v15(protocol_version: str) -> bool:
    """True if register 120 reports protocol 1.5 or newer ("1.5", "1.50", "1.6", ...)."""
    match = re.match(r"(\d+)\.(\d+)", protocol_version)
    return bool(match) and (int(match[1]), int(match[2])) >= (1, 5)


def max_current(data: Mapping[str, Any]) -> int:
    """Highest current limit [A] to offer, derived from what the wallbox reports.

    The document allows 6..16 A, but also covers 7.4 and 22 kW models (32 A). Those
    show in register 2013, the maximum power for the hardware, the installation and
    the phases in use: 22080 W on three phases, about 7360 W on one, against 11040 W
    and 3680 W for 16 A. Anything that does not fit keeps the documented 16 A.
    """
    if (power := data.get("hems_power_max")) is None:
        return MAX_CURRENT
    phases = 1 if data.get("phase_switch_mode") == "one_phase" else 3
    amps = round(power / (phases * 230))
    return amps if MAX_CURRENT <= amps <= MAX_CURRENT_32A else MAX_CURRENT


def _enum(table: Mapping[int, str]) -> Callable[[list[int]], str | None]:
    return lambda w: table.get(w[0])


# --- Read blocks ----------------------------------------------------------------
# One block == one FC03 request. Blocks follow the documented ranges exactly:
# reading an unsupported register returns IllegalDataAddress and the firmware then also
# closes the connection, so protocol 1.5 blocks are gated by the reported version.


@dataclass(frozen=True, slots=True)
class Field:
    key: str
    offset: int  # register offset inside the block
    count: int
    decode: Callable[[list[int]], Any]


@dataclass(frozen=True, slots=True)
class Block:
    name: str
    address: int
    count: int
    fields: tuple[Field, ...]
    required: bool = False  # a rejected block fails the poll instead of being disabled
    v15: bool = False  # added in protocol 1.5: never requested from older firmware


def _f(key: str, offset: int, count: int, decode: Callable[[list[int]], Any]) -> Field:
    return Field(key, offset, count, decode)


POLL_BLOCKS: tuple[Block, ...] = (
    Block("ocpp", 104, 1, (_f("ocpp_status", 0, 1, _enum(OCPP_STATUS)),), required=True),
    Block("errors", 105, 8, (
        _f("error_code_1", 0, 2, error_bits), _f("error_code_2", 2, 2, error_bits),
        _f("error_code_3", 4, 2, error_bits), _f("error_code_4", 6, 2, error_bits),
    )),
    Block("vehicle", 122, 1, (_f("vehicle_state", 0, 1, _enum(VEHICLE_STATE)),), required=True),
    Block("safe", 131, 2, (_f("safe_current", 0, 1, u16_valid), _f("comm_timeout", 1, 1, u16))),
    Block("operator", 134, 1, (_f("operator_current_limit", 0, 1, u16_valid),)),
    Block("relay", 140, 1, (_f("relay_state", 0, 1, u16),)),
    Block("plug", 152, 1, (_f("plug_lock_status", 0, 1, _enum(PLUG_LOCK_STATUS)),)),
    Block("meter", 200, 28, (
        _f("energy_l1", 0, 2, u31), _f("energy_l2", 2, 2, u31), _f("energy_l3", 4, 2, u31),
        _f("power_l1", 6, 2, u31), _f("power_l2", 8, 2, u31), _f("power_l3", 10, 2, u31),
        _f("current_l1", 12, 2, u31), _f("current_l2", 14, 2, u31), _f("current_l3", 16, 2, u31),
        _f("energy_total", 18, 2, u31), _f("power_total", 20, 2, u31),
        _f("voltage_l1", 22, 2, u31), _f("voltage_l2", 24, 2, u31), _f("voltage_l3", 26, 2, u31),
    ), required=True),
    Block("signaled", 706, 1, (_f("signaled_current", 0, 1, u16_valid),)),
    Block("session", 712, 1, (_f("min_charging_current", 0, 1, u16_valid),)),
    Block("session2", 715, 5, (
        _f("max_charging_current", 0, 1, u16_valid),
        _f("charged_energy", 1, 2, u31),
        _f("charging_duration", 3, 2, u31),
    )),
    # --- protocol 1.5 -------------------------------------------------------
    Block("hems_cfg", 2010, 4, (
        _f("hems_config", 0, 1, _enum(HEMS_CONFIG)),
        _f("hems_comm_timeout_active", 1, 1, u16),
        _f("hems_power_min", 2, 1, u16_valid),
        _f("hems_power_max", 3, 1, u16_valid),
    ), v15=True),
    Block("hems_set", 2000, 3, (
        _f("hems_current_limit", 0, 1, u16_valid),
        _f("hems_current_limit_tenth", 1, 1, u16_valid),
        _f("hems_power_limit", 2, 1, u16_valid),
    ), v15=True),
    Block("phases", 2020, 4, (
        _f("phase_switch_mode", 0, 1, _enum(PHASE_SWITCH_MODE)),
        _f("phase_switch_pause", 1, 1, u16),
        _f("phase_switch_running", 2, 1, u16),
        _f("assigned_phases", 3, 1, _enum(ASSIGNED_PHASES)),
    ), v15=True),
    Block("auth", 2030, 1, (_f("authorization_status", 0, 1, _enum(AUTH_STATUS)),), v15=True),
)

# TODO(phase 1.3): charging point network blocks 600, 610, 620-621, 630-635,
# 2622-2623, 2636 - only meaningful when register 600 reports master (1).


class ModbusUnitLike(Protocol):
    async def read_holding_registers(self, address: int, count: int) -> list[int]: ...
    async def write_register(self, address: int, value: int) -> None: ...


class InvalidCurrentError(ValueError):
    """A current the device would not accept as-is: only 0 A or 6 A..maximum."""

    def __init__(self, maximum: int) -> None:
        super().__init__(f"current must be 0 (pause) or {MIN_CURRENT}..{maximum} A")
        self.maximum = maximum


class InvalidPowerError(ValueError):
    """A power limit the device would silently turn into 0 W or its maximum."""

    def __init__(self, minimum: int, maximum: int) -> None:
        super().__init__(f"power limit must be 0 (pause) or {minimum}..{maximum} W")
        self.minimum = minimum
        self.maximum = maximum


@dataclass(frozen=True, slots=True)
class Identity:
    device_id: str  # register 141, a key of MANUFACTURERS
    model: str
    device_name: str
    firmware: str
    protocol_version: str


def _is_unsupported(err: Exception) -> bool:
    """True for Modbus exception 1 (illegal function) / 2 (illegal data address)."""
    return getattr(err, "exception_code", None) in (1, 2)


@dataclass(slots=True)
class Wallbox:
    """Async client for one wallbox."""

    unit: ModbusUnitLike
    v15: bool = True  # set from the protocol version by async_read_identity()
    unsupported: set[str] = field(default_factory=set)
    # Registers of the last poll by block address, for diagnostics.
    raw: dict[int, list[int]] = field(default_factory=dict)

    async def async_read_device_id(self) -> str:
        """Read register 141, the manufacturer."""
        return ascii_(await self.unit.read_holding_registers(REG_DEVICE_ID, 1))

    async def async_read_identity(self) -> Identity:
        """Read the static data points once (setup / config flow).

        Look up ``Identity.device_id`` in ``MANUFACTURERS`` to tell a wallbox from
        any other Modbus device that happens to answer these registers; nothing
        else is read from a foreign device.
        """
        # 141 (device id) and 142-151 (model) are contiguous: one request.
        id_model = await self.unit.read_holding_registers(REG_DEVICE_ID, 11)
        device_id = ascii_(id_model[:1])
        if device_id not in MANUFACTURERS:
            return Identity(device_id, model="", device_name="", firmware="", protocol_version="")
        fw = await self.unit.read_holding_registers(100, 2)
        proto = await self.unit.read_holding_registers(120, 2)
        protocol_version = ascii_(proto)
        self.v15 = supports_v15(protocol_version)
        # 158 is the deprecated location of the device name.
        name_words = await self.unit.read_holding_registers(2158 if self.v15 else 158, 16)
        return Identity(
            device_id=device_id,
            model=ascii_(id_model[1:]),
            device_name=ascii_(name_words),
            firmware=ascii_(fw),
            protocol_version=protocol_version,
        )

    async def async_poll(self) -> dict[str, Any]:
        """Read every supported block and return a flat key -> value dict.

        Transport errors propagate (the coordinator maps them to UpdateFailed).
        A block that is not required and rejected with IllegalFunction or
        IllegalDataAddress is disabled for the lifetime of this object, unless it
        was readable before (then it is a temporary fault, not a missing register).
        """
        data: dict[str, Any] = {}
        for block in POLL_BLOCKS:
            if block.name in self.unsupported or (block.v15 and not self.v15):
                continue
            try:
                words = await self.unit.read_holding_registers(block.address, block.count)
            except Exception as err:
                if block.required or block.address in self.raw or not _is_unsupported(err):
                    raise
                self.unsupported.add(block.name)
                continue
            self.raw[block.address] = list(words)
            for fld in block.fields:
                data[fld.key] = fld.decode(words[fld.offset : fld.offset + fld.count])
        return data

    # --- Control (phase 2) ---------------------------------------------------

    @staticmethod
    def _check_current(amps: int, maximum: int) -> None:
        # The device silently turns 1..5 A into 0 A; refuse instead of surprising the user.
        if amps != 0 and not MIN_CURRENT <= amps <= maximum:
            raise InvalidCurrentError(maximum)

    async def async_set_current_limit(self, amps: int, maximum: int = MAX_CURRENT) -> None:
        """Set the HEMS current limit: 0 (pause) or 6 A..maximum (register 2000).

        Pass ``max_current(data)`` as maximum.
        """
        self._check_current(amps, maximum)
        await self.unit.write_register(REG_HEMS_CURRENT_LIMIT, amps)

    async def async_set_power_limit(self, watts: int, minimum: int, maximum: int) -> None:
        """Set the HEMS power limit in W (register 2002): 0 (pause) or minimum..maximum.

        The bounds are registers 2012/2013. The device silently turns lower values
        into 0 W and higher ones into the maximum; refuse both instead.
        """
        if watts != 0 and not minimum <= watts <= maximum:
            raise InvalidPowerError(minimum, maximum)
        await self.unit.write_register(REG_HEMS_POWER_LIMIT, watts)

    async def async_set_safe_current(self, amps: int, maximum: int = MAX_CURRENT) -> None:
        """Set the fallback current used when HEMS communication is lost (register 131)."""
        self._check_current(amps, maximum)
        await self.unit.write_register(REG_SAFE_CURRENT, amps)

    async def async_set_comm_timeout(self, seconds: int) -> None:
        """Set the HEMS communication timeout in seconds (register 132)."""
        if not 1 <= seconds <= 0xFFFF:
            raise ValueError("timeout out of range")
        await self.unit.write_register(REG_COMM_TIMEOUT, seconds)
