"""Device-layer tests: no Home Assistant required (run with the dev venv)."""

import pytest

from custom_components.amtron_connect.device import (
    InvalidCurrentError,
    InvalidPowerError,
    Wallbox,
    ascii_,
    max_current,
    supports_v15,
    u31,
)


class FakeError(Exception):
    def __init__(self, code):
        self.exception_code = code


class FakeUnit:
    """Serves register values; addresses in `reject` raise IllegalDataAddress."""

    def __init__(self, regs, reject=()):
        self.regs, self.reject, self.writes, self.reads = regs, set(reject), [], []

    async def read_holding_registers(self, address, count):
        self.reads.append(address)
        if address in self.reject:
            raise FakeError(2)
        return [self.regs.get(address + i, 0) for i in range(count)]

    async def write_register(self, address, value):
        self.writes.append((address, value))


def test_decoders():
    assert ascii_([0x312E, 0x3231]) == "1.21"
    assert u31([0x0001, 0x0002]) == 0x10002  # high word first
    assert u31([0xFFFF, 0xFFFF]) is None
    assert u31([0x8000, 0x0000]) is None


@pytest.mark.parametrize(
    ("version", "expected"),
    [("1.5", True), ("1.50", True), ("1.6", True), ("2.0", True),
     ("1.0", False), ("1.00", False), ("", False), ("x", False)],
)
def test_supports_v15(version, expected):
    assert supports_v15(version) is expected


@pytest.mark.parametrize(
    ("power_max", "phases", "expected"),
    [
        (11_040, "three_phases", 16),
        (22_080, "three_phases", 32),
        (22_000, "dynamic", 32),
        (13_800, "three_phases", 20),  # 22 kW model on a 20 A installation
        (3_680, "one_phase", 16),
        (7_360, "one_phase", 32),
        (6_900, "three_phases", 16),  # never below the documented maximum
        (22_080, "one_phase", 16),  # contradictory
        (22_080, None, 32),
        (None, "three_phases", 16),
        (0, "three_phases", 16),
    ],
)
def test_max_current(power_max, phases, expected):
    assert max_current({"hems_power_max": power_max, "phase_switch_mode": phases}) == expected


async def test_poll_decodes_meter_and_enums():
    regs = {104: 3, 122: 3, 140: 1, 206: 0, 207: 3680, 220: 0, 221: 3680, 222: 0, 223: 230}
    data = await Wallbox(FakeUnit(regs)).async_poll()
    assert data["ocpp_status"] == "charging"
    assert data["vehicle_state"] == "c"
    assert data["power_l1"] == 3680 and data["power_total"] == 3680
    assert data["voltage_l1"] == 230


async def test_optional_block_disabled_on_illegal_address():
    wb = Wallbox(FakeUnit({}, reject={2010}))
    data = await wb.async_poll()
    assert "hems_config" not in data and "hems_cfg" in wb.unsupported
    assert "ocpp_status" in data  # others unaffected


async def test_block_that_was_readable_is_not_disabled():
    unit = FakeUnit({})
    wb = Wallbox(unit)
    await wb.async_poll()
    unit.reject = {2010}
    with pytest.raises(FakeError):
        await wb.async_poll()
    assert not wb.unsupported


async def test_old_protocol_never_reads_v15_registers():
    """The firmware closes the connection on unsupported registers: do not even ask."""
    unit = FakeUnit({141: 0x414D, 120: 0x312E, 121: 0x3030})  # "AM", "1.00"
    wb = Wallbox(unit)
    await wb.async_read_identity()
    await wb.async_poll()
    assert 158 in unit.reads
    assert max(unit.reads) < 2000


async def test_foreign_device_is_not_read_further():
    unit = FakeUnit({141: 0x5859})  # "XY"
    identity = await Wallbox(unit).async_read_identity()
    assert identity.device_id == "XY"
    assert unit.reads == [141]


async def test_mandatory_block_error_propagates():
    with pytest.raises(FakeError):
        await Wallbox(FakeUnit({}, reject={104})).async_poll()


async def test_current_limit_validation():
    unit = FakeUnit({})
    wb = Wallbox(unit)
    await wb.async_set_current_limit(0)
    await wb.async_set_current_limit(16)
    for bad in (1, 5, 17):
        with pytest.raises(InvalidCurrentError):
            await wb.async_set_current_limit(bad)
    assert unit.writes == [(2000, 0), (2000, 16)]
    await wb.async_set_current_limit(32, maximum=32)
    await wb.async_set_safe_current(32, maximum=32)
    assert unit.writes[2:] == [(2000, 32), (131, 32)]
    with pytest.raises(InvalidCurrentError):
        await wb.async_set_current_limit(33, maximum=32)


async def test_safe_current_power_timeout_writes():
    unit = FakeUnit({})
    wb = Wallbox(unit)
    await wb.async_set_safe_current(6)
    await wb.async_set_power_limit(4140, 1380, 11040)
    await wb.async_set_comm_timeout(60)
    assert unit.writes == [(131, 6), (2002, 4140), (132, 60)]
    for bad in (-1, 1000, 12000):
        with pytest.raises(InvalidPowerError):
            await wb.async_set_power_limit(bad, 1380, 11040)
    for call, bad in ((wb.async_set_safe_current, 3), (wb.async_set_comm_timeout, 0)):
        with pytest.raises(ValueError):
            await call(bad)
    assert len(unit.writes) == 3


async def test_identity_reads_device_id_and_model_in_one_request():
    am, model = 0x414D, [0x414D, 0x5452, 0x4F4E]  # "AM", "AMTRON"
    regs = {141: am, **{142 + i: w for i, w in enumerate(model)}}
    identity = await Wallbox(FakeUnit(regs)).async_read_identity()
    assert identity.device_id == "AM"
    assert identity.model == "AMTRON"
