# MENNEKES AMTRON Home Assistant integration – plan

Source of truth for registers: [*AMTRON 4You 500 / 4Business 700 – Modbus TCP Server – Data Points*,
protocol v1.5](https://www.mennekes.de/fileadmin/MEN-Deutschland/emobility/01_documents/04_installer/AMTRON-4You500-4Business700-Modbus-TCP-Register-v1.5.pdf) (firmware 1.5.21, release date 2025-12-12). Port 502, unit id 1, **all holding registers**.

## Scope
- **Responsible for:** AMTRON 4You 500 and 4Business 700 (the models named in the v1.5 Modbus TCP document); same-protocol variants are expected to work, 4You 400 / 4Business 600 are unverified (only claimed by other projects).
- **Not responsible for:** 4You 100/300 (4You 310), Compact 2.0s, Start 2.0s – these use a different **Modbus RTU** specification (rev. 2.5, register layout v01.03, 16-bit addresses like `0x001B`), see memphi2/ha-mennekes-amtron; also Xtra/Premium, Charge Control (ECU), Professional/AMEDIO (different maps).
- Core functions only: monitoring and current/pause control via the documented Modbus TCP register map.
- **No REST/HTTP API, no installer password, no credentials of any kind.** Not planned: charging history/costs, system events, RFID/vehicle assignment, bundled dashboard (these need the authenticated REST API, which is not officially documented).
- Consequence: Modbus has no authentication, so network isolation of the wallbox is the user's responsibility; documented in the README safety notes.

### Checked against the PDF
- HEMS current limit (2000/1000) and Safe Current (131): only **0 A or 6–16 A**; 1–5 A become 0 A. The 16 A cap applies to both models, so the 6–16 A range in `device.py` and the number entity is correct.
- Communication Timeout (132) is "time without a **read or write** process": the 10 s polling keeps the HEMS watchdog satisfied as long as the timeout is longer than the poll interval. Pausing via 0 A therefore does not fall back to Safe Current while HA is polling.
- Every polled block outside 2000–2030 is protocol 1.0, so only the 2xxx blocks need to be optional.
- Register 141 always returns `"AM"`; the config flow uses it to reject non-AMTRON devices.
- Register 1000–1002 (protocol 1.0, deprecated) mirror 2000–2002: possible control path for pre-1.5 firmware.

## Architecture decisions

| Topic | Decision | Why |
|---|---|---|
| Modbus access | Core `modbus` integration via `dependencies: ["modbus"]`, `async_get_unit` / `async_get_temporary_unit` + `modbus_connection` types | The 2026 "Modernizing Modbus" rework: shared connection per host (requests serialized, auto-reconnect, no own socket/lock code), backend-neutral (pymodbus/tmodbus). No `requirements` needed – `modbus` pins `modbus-connection`. Same pattern as core `sofar`. |
| Layering | `device.py` has **no HA imports**; takes anything with `read_holding_registers`/`write_register` | Unit-testable with a fake unit, extractable to a PyPI lib later (what core integrations expect). |
| Polling | One `DataUpdateCoordinator`, 10 s, one FC03 request per documented block | Never reads undocumented gaps (709, 713–714 …). |
| Version tolerance | v1.5-only blocks are `optional`; Illegal Function/Address disables them | Old firmware still works for the 1.0 subset. |
| Setup | UI config flow (host, port, unit id), probe via temporary unit, `runtime_data`, translated errors | Quality-scale basics. |
| Min. HA | **2026.9.0** (first release with `async_get_unit`; verified, see Testing) | No legacy support needed. |

## Phase 1 – read-only (scaffolded in this repo)

1. **1.1 Scaffold + device layer + unit tests** – done (`tests/`, fake unit).
2. **1.2 Core entities** – status, vehicle state, relay, meter (energy/power/current/voltage, 3-phase), session, HEMS config/limits (read back), errors, availability.
3. **1.3 Charging point network** (regs 600–633, 2622–2636): only if register 600 = master. Not yet implemented.
4. **1.4 Hardware verification** (needs the real wallbox) – must confirm: 32-bit word order of meter values, BCD time layout (707/710), `Meter Energy` per-phase semantics (only L1 = total), which v1.5 blocks the firmware accepts, that read polling does not disturb HEMS watchdog (regs 131/132).
5. **1.5 Diagnostics + repair/reauth-free polish**: `diagnostics.py` (raw register dump), `entity_registry_enabled_default` tuning, icons, German translation.
6. **1.6 HA integration tests** (`pytest-homeassistant-custom-component`) for config flow + setup/unload, ruff/hassfest/HACS CI.

## Phase 2 – full control (implemented, untested on hardware)

Prerequisite: register 2010 must be **2 (Read and Write)** – check it, expose a Repairs issue if it is 1.

| Entity | Register | Notes |
|---|---|---|
| `number` HEMS current limit | 2000 (A) / 2001 (0.1 A) | 0 or 6–16 A. Values 1–5 are silently set to 0 by the device, so the UI must not offer them. |
| `switch` Charging allowed | 2000 | off = write 0, on = restore last non-zero limit (or max). |
| `number` HEMS power limit | 2002 (W) | bounded by 2012/2013; mutually exclusive with current limit in the UI. |
| `number` Safe current / comm. timeout | 131 / 132 (A / s) | Failsafe config: what the wallbox does if HA stops talking. Default-disabled. |
| Services | – | None needed: `number.set_value` / `switch.turn_on/off` cover it. PV-surplus/load-management is left to HA automations and blueprints. |

Safety rules for phase 2: write only on user action; validate ranges in `device.py` (already done for 2000);
document that on HA/network loss the wallbox falls back to *Safe Current* after the timeout; read-after-write
via coordinator refresh (no optimistic state); never write phase-switch registers (documented read-only).

## Open points
- No serial number/MAC in the register map → new entries have no unique id (entities use the entry id); duplicates are detected by host + port + unit id in the user and reconfigure steps. Entries from 0.1.0 keep their `host_unitid` unique id. IP changes are handled by the reconfigure flow (entities keep their unique id).
- Package `homeassistant` is not installed in the dev venv; `__init__`/platform modules are compile-checked only until step 1.6.

## Phase 2 behaviour (as built)
- Entities are created if the device speaks protocol 1.5, and are **unavailable unless register 2010 = 2** (read and write). If HEMS is *inactive* (0) a Repairs issue explains how to enable it; it clears itself and is removed when the entry unloads. *Read only* (1) is treated as a deliberate monitoring setup and raises no issue.
- `switch.charging_allowed`: off writes 0 A, on writes the last non-zero limit (kept in memory; defaults to 16 A after an HA restart while paused).
- `number.charging_current_limit` 6–16 A. While paused, changing it only stores the limit and does not resume charging.
- Disabled by default: power limit (2002; unclear how it interacts with 2000 – test before enabling both), safe current, communication timeout (config category).
- Every write is followed by a coordinator refresh; displayed state is always read back from the device. Invalid values (1–5 A) raise a validation error instead of being silently turned into 0 A.
- Hardware checks to add to step 1.4: does writing 2000 persist across a wallbox restart; interplay of 2000/2001/2002. (Reads satisfying `Communication Timeout` is documented in the PDF, see above.)

## Discovery (researched, not implemented)
- No documented mDNS service, DHCP hostname or MAC OUI for AMTRON 4You/4Business was found, so `dhcp:`/`zeroconf:` matchers in `manifest.json` cannot be written blind. To enable them: read hostname + MAC from the router's lease table or the wallbox web UI, then add a `dhcp` matcher (hostname pattern / OUI) and an `async_step_dhcp` that reuses the probe.
- Fallback that needs no vendor info: a "Search network" config-flow step that scans the adapters' subnets (HA `network` helper) for TCP 502 and confirms with register 141 = `"AM"` (documented as always returning "AM"), then reads model/name for the picker.

## Testing (implemented)
- Dev env: Python 3.14 (HA 2026.10 requires it), `pytest-homeassistant-custom-component`, `pytest-asyncio`; modbus deps from HA's `modbus` manifest. `uv venv --python 3.14 .venv && uv pip install -p .venv/bin/python pytest-homeassistant-custom-component ruff pytest-asyncio "pymodbus==3.13.1" "modbus-connection[tmodbus]==4.12.4" "tmodbus==0.6.2"`.
- `tests/test_device.py`: pure device layer (decoders, optional-block fallback, write validation) with a tiny fake unit.
- `tests/conftest.py`: `seed_wallbox()` fills `modbus_connection`'s `mock_modbus_unit` (auto-registered pytest plugin) with a charging AMTRON; `async_get_unit` / `async_get_temporary_unit` are patched to return it.
- `tests/test_init.py`: setup/unload, retry when unreachable, entity values + device info, v1.0-style firmware (no 1.5 blocks), switch pause/resume, number set/limits, paused-number semantics, write errors, read-only mode (unavailable + Repairs issue).
- `tests/test_config_flow.py`: success, cannot_connect → recovery, duplicate, reconfigure.
- Found by tests: `async_request_refresh()` is debounced, so a quick second write showed stale state; now `async_refresh()`.
- Still to add: diagnostics + `load_raw()` regression fixtures, hassfest/HACS validation in CI, real-hardware checks (1.4).

### Minimum HA version (verified)
- `async_get_unit` / `async_get_temporary_unit` are absent from the `modbus` integration at tags 2026.6.0–2026.8.3 (modbus there only requires `pymodbus`) and present from **2026.9.0** (requires `modbus-connection[tmodbus]==4.10.0`); signatures are identical in 2026.9.0 and 2026.10.x.
- Full suite (19 tests) passes on 2026.9.0 (plugin 0.13.363) and 2026.10.4 (plugin 0.13.375).
- Plugin ↔ HA mapping: `pytest-homeassistant-custom-component==0.13.363` = HA 2026.9.0. Suggested CI matrix: that pin (minimum) and the latest plugin.
- Not checked: 2026.9.0 betas, and whether a 2026.8.x release already had these helpers behind a different name.

## Other integrations (reviewed 2026-11-29)
Documented in the README under *Alternatives*. Findings used here: nobelp and willeja (hardware-tested on 4Business 730/710, fw 1.5.41/1.5.21) read 32-bit values high word first, matching our decoders; nobelp requires the installer password for its REST features; alsFC (Professional) uses the same shared `modbus_connection` approach with different registers; memphi2 covers a different generation over Modbus RTU and explicitly excludes 4You 100/400/500 and all Modbus TCP products. Follow-ups: guard `0xFFFFFFFF` invalid values, drop the 707/710 reads until the BCD layout is verified, and check on hardware whether the HEMS timeout status (2011) only clears after a write.
