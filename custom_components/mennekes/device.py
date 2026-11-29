"""MENNEKES AMTRON 4You 500 / 4Business 700 Modbus TCP device layer.

Register map: "AMTRON 4You 500 / 4Business 700 - Modbus TCP Server - Data
Points", protocol version 1.5, firmware 1.5.21 (all holding registers, port 502,
unit id 1):
https://www.mennekes.de/fileadmin/MEN-Deutschland/emobility/01_documents/04_installer/AMTRON-4You500-4Business700-Modbus-TCP-Register-v1.5.pdf

This module has NO Home Assistant imports. It only needs an object that
implements the ``modbus_connection.ModbusUnit`` protocol (async
``read_holding_registers`` / ``write_register``), so it can be tested with a
fake unit and later be extracted into a standalone PyPI library.
"""

from __future__ import annotations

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
    8: "unavailable",
    9: "faulted",
}
VEHICLE_STATE = {1: "a", 2: "b", 3: "c", 4: "d", 5: "e"}
PLUG_LOCK_STATUS = {0: "undefined", 1: "open", 2: "closed", 3: "not_used", 4: "not_read"}
HEMS_CONFIG = {0: "inactive", 1: "read_only", 2: "read_write"}
PHASE_SWITCH_MODE = {0: "one_phase", 1: "three_phases", 2: "dynamic", 3: "only_if_no_ev"}
ASSIGNED_PHASES = {0: "none", 1: "one", 2: "three"}
AUTH_STATUS = {0: "autostart", 1: "authorized", 2: "not_authorized"}

# --- Writable registers (FC06/FC16) -------------------------------------------

REG_DEVICE_ID = 141  # 2 ASCII chars, always "AM"; followed by the model (142-151)
DEVICE_ID = "AM"
REG_HEMS_CURRENT_LIMIT = 2000  # uint16 [A]; 0 = pause, else 6..16 (protocol >= 1.5)
REG_HEMS_CURRENT_LIMIT_TENTH = 2001  # uint16 [0.1 A]
REG_HEMS_POWER_LIMIT = 2002  # uint16 [W]
REG_SAFE_CURRENT = 131  # uint16 [A]; 0 or 6..16
REG_COMM_TIMEOUT = 132  # uint16 [s]

# --- Decoders (Modbus words are big-endian; 32-bit values hi-word first) ------
# NOTE: 32-bit word order is the Modbus default and NOT stated in the PDF.
# Verify on real hardware (phase 1, step 1.4) before trusting energy values.


def u16(w: list[int]) -> int:
    return w[0]


def i16(w: list[int]) -> int:
    return w[0] - 0x10000 if w[0] & 0x8000 else w[0]


def u32(w: list[int]) -> int:
    return (w[0] << 16) | w[1]


def i32(w: list[int]) -> int:
    v = u32(w)
    return v - (1 << 32) if v & 0x80000000 else v


def ascii_(w: list[int]) -> str:
    raw = b"".join(x.to_bytes(2, "big") for x in w)
    return raw.split(b"\0", 1)[0].decode("ascii", "replace").strip()


def bcd_time(w: list[int]) -> str | None:
    """hhmmss as big-endian packed BCD in 2 registers (4 bytes: 00 hh mm ss?).

    The PDF only says "hhmmss, Big-Endian packed BCD with left zero padding".
    We take the last 6 hex digits of the 32-bit value. VERIFY on hardware.
    """
    digits = f"{u32(w):08x}"[-6:]
    if not digits.isdigit():
        return None
    hh, mm, ss = digits[0:2], digits[2:4], digits[4:6]
    if (hh, mm, ss) == ("00", "00", "00"):
        return None
    return f"{hh}:{mm}:{ss}"


def _enum(table: Mapping[int, str]) -> Callable[[list[int]], str | None]:
    return lambda w: table.get(w[0])


# --- Read blocks ----------------------------------------------------------------
# One block == one FC03 request. Blocks follow the documented ranges exactly:
# reading undocumented gaps (e.g. 709, 713-714) may return IllegalDataAddress.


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
    optional: bool = False  # v1.5 additions: disabled if the device rejects them


def _f(key: str, offset: int, count: int, decode: Callable[[list[int]], Any]) -> Field:
    return Field(key, offset, count, decode)


POLL_BLOCKS: tuple[Block, ...] = (
    Block("ocpp", 104, 1, (_f("ocpp_status", 0, 1, _enum(OCPP_STATUS)),)),
    Block("errors", 105, 8, (
        _f("error_code_1", 0, 2, u32), _f("error_code_2", 2, 2, u32),
        _f("error_code_3", 4, 2, u32), _f("error_code_4", 6, 2, u32),
    )),
    Block("vehicle", 122, 1, (_f("vehicle_state", 0, 1, _enum(VEHICLE_STATE)),)),
    Block("availability", 124, 1, (_f("availability", 0, 1, u16),)),
    Block("safe", 131, 2, (_f("safe_current", 0, 1, u16), _f("comm_timeout", 1, 1, u16))),
    Block("operator", 134, 1, (_f("operator_current_limit", 0, 1, u16),)),
    Block("relay", 140, 1, (_f("relay_state", 0, 1, u16),)),
    Block("plug", 152, 1, (_f("plug_lock_status", 0, 1, _enum(PLUG_LOCK_STATUS)),)),
    Block("meter", 200, 28, (
        _f("energy_l1", 0, 2, i32), _f("energy_l2", 2, 2, i32), _f("energy_l3", 4, 2, i32),
        _f("power_l1", 6, 2, i32), _f("power_l2", 8, 2, i32), _f("power_l3", 10, 2, i32),
        _f("current_l1", 12, 2, i32), _f("current_l2", 14, 2, i32), _f("current_l3", 16, 2, i32),
        _f("energy_total", 18, 2, i32), _f("power_total", 20, 2, i32),
        _f("voltage_l1", 22, 2, i32), _f("voltage_l2", 24, 2, i32), _f("voltage_l3", 26, 2, i32),
    )),
    Block("signaled", 706, 1, (_f("signaled_current", 0, 1, u16),)),
    Block("start", 707, 2, (_f("charging_start_time", 0, 2, bcd_time),)),
    Block("end", 710, 2, (_f("charging_end_time", 0, 2, bcd_time),)),
    Block("session", 712, 1, (_f("min_charging_current", 0, 1, u16),)),
    Block("session2", 715, 5, (
        _f("max_charging_current", 0, 1, u16),
        _f("charged_energy", 1, 2, u32),
        _f("charging_duration", 3, 2, u32),
    )),
    # --- protocol 1.5 -------------------------------------------------------
    Block("hems_cfg", 2010, 4, (
        _f("hems_config", 0, 1, _enum(HEMS_CONFIG)),
        _f("hems_comm_timeout_active", 1, 1, u16),
        _f("hems_power_min", 2, 1, u16),
        _f("hems_power_max", 3, 1, u16),
    ), optional=True),
    Block("hems_set", 2000, 3, (
        _f("hems_current_limit", 0, 1, u16),
        _f("hems_current_limit_tenth", 1, 1, u16),
        _f("hems_power_limit", 2, 1, u16),
    ), optional=True),
    Block("phases", 2020, 4, (
        _f("phase_switch_mode", 0, 1, _enum(PHASE_SWITCH_MODE)),
        _f("phase_switch_pause", 1, 1, u16),
        _f("phase_switch_running", 2, 1, u16),
        _f("assigned_phases", 3, 1, _enum(ASSIGNED_PHASES)),
    ), optional=True),
    Block("auth", 2030, 1, (_f("authorization_status", 0, 1, _enum(AUTH_STATUS)),), optional=True),
)

# TODO(phase 1.3): charging point network blocks 600, 610, 620-621, 630-635,
# 2622-2623, 2636 - only meaningful when register 600 reports master (1).


class ModbusUnitLike(Protocol):
    async def read_holding_registers(self, address: int, count: int) -> list[int]: ...
    async def write_register(self, address: int, value: int) -> None: ...


class InvalidCurrentError(ValueError):
    """A current the device would not accept as-is (PDF: only 0 A or 6..16 A)."""


@dataclass(frozen=True, slots=True)
class Identity:
    device_id: str  # register 141, "AM" for every AMTRON
    model: str
    device_name: str
    firmware: str
    protocol_version: str


def _is_unsupported(err: Exception) -> bool:
    """True for Modbus exception 1 (illegal function) / 2 (illegal data address)."""
    return getattr(err, "exception_code", None) in (1, 2)


@dataclass(slots=True)
class Wallbox:
    """Async client for one AMTRON wallbox."""

    unit: ModbusUnitLike
    unsupported: set[str] = field(default_factory=set)

    async def async_read_identity(self) -> Identity:
        """Read the static data points once (setup / config flow).

        Compare ``Identity.device_id`` with ``DEVICE_ID`` to tell an AMTRON from
        any other Modbus device that happens to answer these registers.
        """
        fw = await self.unit.read_holding_registers(100, 2)
        proto = await self.unit.read_holding_registers(120, 2)
        # 141 (device id) and 142-151 (model) are contiguous: one request.
        id_model = await self.unit.read_holding_registers(REG_DEVICE_ID, 11)
        try:
            name_words = await self.unit.read_holding_registers(2158, 16)
        except Exception as err:
            if not _is_unsupported(err):
                raise
            name_words = await self.unit.read_holding_registers(158, 16)
        return Identity(
            device_id=ascii_(id_model[:1]),
            model=ascii_(id_model[1:]),
            device_name=ascii_(name_words),
            firmware=ascii_(fw),
            protocol_version=ascii_(proto),
        )

    async def async_poll(self) -> dict[str, Any]:
        """Read every supported block and return a flat key -> value dict.

        Transport errors propagate (the coordinator maps them to UpdateFailed).
        A block the device rejects with IllegalFunction/IllegalDataAddress is
        disabled for the lifetime of this object if it is marked optional.
        """
        data: dict[str, Any] = {}
        for block in POLL_BLOCKS:
            if block.name in self.unsupported:
                continue
            try:
                words = await self.unit.read_holding_registers(block.address, block.count)
            except Exception as err:
                if block.optional and _is_unsupported(err):
                    self.unsupported.add(block.name)
                    continue
                raise
            for fld in block.fields:
                data[fld.key] = fld.decode(words[fld.offset : fld.offset + fld.count])
        return data

    # --- Control (phase 2) ---------------------------------------------------

    @staticmethod
    def _check_current(amps: int) -> None:
        # The device silently turns 1..5 A into 0 A; refuse instead of surprising the user.
        if amps != 0 and not 6 <= amps <= 16:
            raise InvalidCurrentError("current must be 0 (pause) or 6..16 A")

    async def async_set_current_limit(self, amps: int) -> None:
        """Set the HEMS current limit: 0 (pause) or 6..16 A (register 2000)."""
        self._check_current(amps)
        await self.unit.write_register(REG_HEMS_CURRENT_LIMIT, amps)

    async def async_set_power_limit(self, watts: int) -> None:
        """Set the HEMS power limit in W (register 2002). The device clamps to 2012/2013."""
        if not 0 <= watts <= 0xFFFF:
            raise ValueError("power limit out of range")
        await self.unit.write_register(REG_HEMS_POWER_LIMIT, watts)

    async def async_set_safe_current(self, amps: int) -> None:
        """Set the fallback current used when HEMS communication is lost (register 131)."""
        self._check_current(amps)
        await self.unit.write_register(REG_SAFE_CURRENT, amps)

    async def async_set_comm_timeout(self, seconds: int) -> None:
        """Set the HEMS communication timeout in seconds (register 132)."""
        if not 1 <= seconds <= 0xFFFF:
            raise ValueError("timeout out of range")
        await self.unit.write_register(REG_COMM_TIMEOUT, seconds)
