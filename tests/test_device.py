"""Device-layer tests: no Home Assistant required (run with the dev venv)."""

import pytest

from custom_components.mennekes.device import (
    InvalidCurrentError,
    Wallbox,
    ascii_,
    bcd_time,
    i32,
)


class FakeError(Exception):
    def __init__(self, code):
        self.exception_code = code


class FakeUnit:
    """Serves register values; addresses in `reject` raise IllegalDataAddress."""

    def __init__(self, regs, reject=()):
        self.regs, self.reject, self.writes = regs, set(reject), []

    async def read_holding_registers(self, address, count):
        if address in self.reject:
            raise FakeError(2)
        return [self.regs.get(address + i, 0) for i in range(count)]

    async def write_register(self, address, value):
        self.writes.append((address, value))


def test_decoders():
    assert ascii_([0x312E, 0x3231]) == "1.21"
    assert i32([0xFFFF, 0xFFFE]) == -2
    assert bcd_time([0x0000, 0x1234]) == "00:12:34"
    assert bcd_time([0x0013, 0x4501]) == "13:45:01"
    assert bcd_time([0, 0]) is None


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


async def test_safe_current_power_timeout_writes():
    unit = FakeUnit({})
    wb = Wallbox(unit)
    await wb.async_set_safe_current(6)
    await wb.async_set_power_limit(4140)
    await wb.async_set_comm_timeout(60)
    assert unit.writes == [(131, 6), (2002, 4140), (132, 60)]
    for call, bad in ((wb.async_set_safe_current, 3), (wb.async_set_power_limit, -1),
                      (wb.async_set_comm_timeout, 0)):
        with pytest.raises(ValueError):
            await call(bad)
    assert len(unit.writes) == 3


async def test_identity_reads_device_id_and_model_in_one_request():
    am, model = 0x414D, [0x414D, 0x5452, 0x4F4E]  # "AM", "AMTRON"
    regs = {141: am, **{142 + i: w for i, w in enumerate(model)}}
    identity = await Wallbox(FakeUnit(regs)).async_read_identity()
    assert identity.device_id == "AM"
    assert identity.model == "AMTRON"
