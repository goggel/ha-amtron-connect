# AMTRON Connect – plan

Source of truth for registers: [*AMTRON 4You 500 / 4Business 700 – Modbus TCP Server – Data Points*,
protocol v1.5](https://www.mennekes.de/fileadmin/MEN-Deutschland/emobility/01_documents/04_installer/AMTRON-4You500-4Business700-Modbus-TCP-Register-v1.5.pdf) (firmware 1.5.21, release date 2025-12-12). Port 502, unit id 1, **all holding registers**.

## Scope
- **Responsible for:** AMTRON 4You 400/500 and 4Business 600/700, KOSTAL ENECTOR G2 and Viessmann Charging Station. The v1.5 document names only the 500 and 700 series; the rest is based on evcc. None is tested yet, see the README table.
- **Not responsible for:** 4You 100/300 (4You 310), Compact 2.0s, Start 2.0s – these use a different **Modbus RTU** specification (rev. 2.5, register layout v01.03, 16-bit addresses like `0x001B`), see memphi2/ha-mennekes-amtron; also Xtra/Premium, Charge Control (ECU), Professional/AMEDIO (different maps).
- Core functions only: monitoring and current/pause control via the documented Modbus TCP register map.
- **No REST/HTTP API, no installer password, no credentials of any kind.** Not planned: charging history/costs, system events, RFID/vehicle assignment, bundled dashboard (these need the authenticated REST API, which is not officially documented).
- Consequence: Modbus has no authentication, so network isolation of the wallbox is the user's responsibility; documented in the README safety notes.

### Checked against the PDF
- HEMS current limit (2000/1000) and Safe Current (131): only **0 A or 6–16 A**; 1–5 A become 0 A. The document names no other maximum although it covers 7.4 and 22 kW models; see *Current above 16 A*.
- Communication Timeout (132) is "time without a **read or write** process": the 10 s polling keeps the HEMS watchdog satisfied as long as the timeout is longer than the poll interval. Pausing via 0 A therefore does not fall back to Safe Current while HA is polling.
- Every polled block outside 2000–2030 is protocol 1.0, so only the 2xxx blocks need to be optional.
- Register 141 returns `"AM"` (KOSTAL `"LK"` and Viessmann `"VI"` according to evcc); setup, the config flow and every write use it to reject other devices.
- Register 1000–1002 (protocol 1.0, deprecated) mirror 2000–2002: possible control path for pre-1.5 firmware.

## Architecture decisions

| Topic | Decision | Why |
|---|---|---|
| Modbus access | Core `modbus` integration via `dependencies: ["modbus"]`, `async_get_unit` / `async_get_temporary_unit` + `modbus_connection` types | The 2026 "Modernizing Modbus" rework: shared connection per host (requests serialized, auto-reconnect, no own socket/lock code), backend-neutral (pymodbus/tmodbus). No `requirements` needed – `modbus` pins `modbus-connection`. Same pattern as core `sofar`. |
| Layering | `device.py` has **no HA imports**; takes anything with `read_holding_registers`/`write_register` | Unit-testable with a fake unit, extractable to a PyPI lib later (what core integrations expect). |
| Polling | One `DataUpdateCoordinator`, 10 s, one FC03 request per documented block | Never reads undocumented gaps (713–714 …) or registers without an entity (124, 707, 710). |
| Version tolerance | v1.5 blocks are read only if register 120 reports ≥ 1.5; other non-essential blocks are disabled if rejected on first read | The firmware closes the connection on unsupported registers (evcc #32560, #34472), so probing is not safe. |
| Setup | UI config flow (host, port, unit id), probe via temporary unit, `runtime_data`, translated errors | Quality-scale basics. |
| Min. HA | **2026.9.0** (first release with `async_get_unit`; verified, see Testing) | No legacy support needed. |

## Phase 1 – read-only (scaffolded in this repo)

1. **1.1 Scaffold + device layer + unit tests** – done (`tests/`, fake unit).
2. **1.2 Core entities** – status, vehicle state, relay, meter (energy/power/current/voltage, 3-phase), session, HEMS config/limits (read back), errors, availability.
3. **1.3 Charging point network** (regs 600–633, 2622–2636): only if register 600 = master. Not yet implemented.
4. **1.4 Hardware verification** (needs the real wallbox) – must confirm: 32-bit word order of meter values, `Meter Energy` per-phase semantics (only L1 = total), which v1.5 blocks the firmware accepts, that read polling does not disturb HEMS watchdog (regs 131/132).
5. **1.5 Polish**: `diagnostics.py` (raw register dump, done), `entity_registry_enabled_default` tuning, icons, German translation.
6. **1.6 HA integration tests** (`pytest-homeassistant-custom-component`) for config flow + setup/unload, ruff/hassfest/HACS CI.

## Phase 2 – full control (implemented, untested on hardware)

Prerequisite: register 2010 must be **2 (Read and Write)**; control entities are unavailable otherwise.

| Entity | Register | Notes |
|---|---|---|
| `number` HEMS current limit | 2000 (A) / 2001 (0.1 A) | 0 or 6 A up to the derived maximum (16–32 A). Values 1–5 are silently set to 0 by the device, so the UI must not offer them. |
| `switch` Charging allowed | 2000 | off = write 0, on = restore last non-zero limit. |
| `number` HEMS power limit | 2002 (W) | 0 or within 2012/2013 (validated); mutually exclusive with current limit in the UI. |
| `number` Safe current / comm. timeout | 131 / 132 (A / s) | Failsafe config: what the wallbox does if HA stops talking. Default-disabled. |
| Services | – | None needed: `number.set_value` / `switch.turn_on/off` cover it. PV-surplus/load-management is left to HA automations and blueprints. |

Safety rules for phase 2: write only on user action; validate ranges in `device.py` (already done for 2000);
document that on HA/network loss the wallbox falls back to *Safe Current* after the timeout; read-after-write
via coordinator refresh (no optimistic state); never write phase-switch registers (documented read-only).

## Open points
- No serial number/MAC in the register map → entities use the entry id (the unique id is only the MAC from DHCP, see Discovery); duplicates are detected by host + port + unit id, and by MAC if it is known. IP changes are handled by DHCP discovery if the MAC is known, otherwise by the reconfigure flow (entities keep their unique id).
- **Current above 16 A:** the maximum is derived from register 2013 (`max_current()` in `device.py`): 22 080 W / 3 phases = 32 A. An earlier MENNEKES document, quoted in evcc #29359, gives 11 040 W for 11 kW and 22 080 W for 22 kW devices. To check on a 22 kW device: that 2013 reports this, that 2000 and 131 accept 17–32 A, and that 706 follows.

## Phase 2 behaviour (as built)
- Entities are created if the device speaks protocol 1.5, and are **unavailable unless register 2010 = 2** (read and write). If HEMS is *inactive* (0) a Repairs issue explains how to enable it; it clears itself and is removed when the entry unloads. *Read only* (1) is treated as a deliberate monitoring setup and raises no issue.
- `switch.charging_allowed`: off writes 0 A, on writes the last non-zero limit (persisted in `.storage`, capped to the derived maximum; 6 A if none is known yet).
- `number.charging_current_limit` from 6 A to the derived maximum. While paused, changing it only stores the limit and does not resume charging.
- Disabled by default: power limit (2002; unclear how it interacts with 2000 – test before enabling both), safe current, communication timeout (config category).
- Register 141 is checked before every write, so nothing is written to another Modbus device that took over the IP address.
- Communication timeout is limited to ≥ 30 s (3 polls); shorter values would trigger *Safe Current* between polls.
- Every write is followed by a coordinator refresh; displayed state is always read back from the device. Invalid values (1–5 A) raise a validation error instead of being silently turned into 0 A.
- Hardware checks to add to step 1.4: does writing 2000 persist across a wallbox restart; interplay of 2000/2001/2002. (Reads satisfying `Communication Timeout` is documented in the PDF, see above.)

## Discovery (DHCP, implemented, untested on hardware)
- `manifest.json` matches the MAC prefixes `E0AEB2` and `7C70BC8` (from evcc's `omcci-mennekes` template). No documented mDNS service or DHCP hostname was found, so there is no `zeroconf:` or hostname matcher.
- Home Assistant only compares the first six digits of a MAC matcher, and `7C70BC` is shared by several manufacturers, so `async_step_dhcp` checks the full prefix (`MAC_PREFIXES`) before it contacts the device.
- The prefixes also match other MENNEKES models: `async_step_dhcp` offers a device only if register 141 identifies a supported wallbox (port 502, unit id 1).
- The MAC becomes the entry's unique id, so a new IP address updates the entry (a host name is kept). Entries added by hand get it too: `async_step_dhcp` matches them by resolved IP.
- The `dhcp` integration reports a device again only when its IP or host name changes or after a restart. The user and reconfigure steps therefore look the MAC up in what `dhcp` has already seen (`async_discovered_service_info`; `after_dependencies`, so it stays optional). A reconfigure to a host with unknown MAC clears it.
- For the same reason a wallbox whose Modbus server is enabled later is offered only after a restart or an IP change.
- To check on hardware: the wallbox's MAC prefix and that discovery fires.
- Fallback that needs no vendor info: a "Search network" config-flow step that scans the adapters' subnets (HA `network` helper) for TCP 502 and confirms with register 141, then reads model/name for the picker.

## Testing (implemented)
- Dev env: Python 3.14 (HA 2026.10 requires it), `pytest-homeassistant-custom-component`, `pytest-asyncio`; modbus and dhcp deps from HA's `modbus` and `dhcp` manifests. `uv venv --python 3.14 .venv && uv pip install -p .venv/bin/python pytest-homeassistant-custom-component ruff pytest-asyncio "pymodbus==3.13.1" "modbus-connection[tmodbus]==4.12.4" "tmodbus==0.6.2" aiodhcpwatcher aiodiscover cached-ipaddress`. Then repeat the install with `-c <homeassistant>/package_constraints.txt` (see `ci.yml`): without it a too new `habluetooth` breaks every test.
- `tests/test_device.py`: pure device layer (decoders, protocol gating, rejected blocks, write validation) with a tiny fake unit.
- `tests/conftest.py`: `seed_wallbox()` fills `modbus_connection`'s `mock_modbus_unit` (auto-registered pytest plugin) with a charging AMTRON; `async_get_unit` / `async_get_temporary_unit` are patched to return it.
- `tests/test_init.py`: setup/unload, retry when unreachable, entity values + device info, v1.0-style firmware (no 1.5 blocks), switch pause/resume, number set/limits, paused-number semantics, write errors, read-only mode (unavailable + Repairs issue).
- `tests/test_config_flow.py`: success, cannot_connect → recovery, duplicate, reconfigure, DHCP discovery and MAC handling.
- Found by tests: `async_request_refresh()` is debounced, so a quick second write showed stale state; now `async_refresh()`.
- Still to add: regression fixtures from real diagnostics (`load_raw()`), real-hardware checks (1.4).

### Minimum HA version (verified)
- `async_get_unit` / `async_get_temporary_unit` are absent from the `modbus` integration at tags 2026.6.0–2026.8.3 (modbus there only requires `pymodbus`) and present from **2026.9.0** (requires `modbus-connection[tmodbus]==4.10.0`); signatures are identical in 2026.9.0 and 2026.10.x.
- The full suite passes on 2026.9.0 (plugin 0.13.363) and 2026.10.4 (plugin 0.13.375).
- Plugin ↔ HA mapping: `pytest-homeassistant-custom-component==0.13.363` = HA 2026.9.0. Suggested CI matrix: that pin (minimum) and the latest plugin.
- Not checked: 2026.9.0 betas, and whether a 2026.8.x release already had these helpers behind a different name.

## Other integrations (reviewed 2026-11-29)
Documented in the README under *Alternatives*. Findings used here: nobelp and willeja (hardware-tested on 4Business 730/710, fw 1.5.41/1.5.21) read 32-bit values high word first, matching our decoders; nobelp requires the installer password for its REST features; alsFC (Professional) uses the same shared `modbus_connection` approach with different registers; memphi2 covers a different generation over Modbus RTU and explicitly excludes 4You 100/400/500 and all Modbus TCP products. Follow-up: check on hardware whether the HEMS timeout status (2011) only clears after a write.
