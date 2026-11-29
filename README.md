# MENNEKES AMTRON wallbox – Home Assistant integration

Local Modbus TCP integration for the MENNEKES AMTRON 4You 500 / 4Business 700 (protocol v1.5),
built on Home Assistant's shared `modbus` connection. No cloud, no extra Python packages.

Register map: [MENNEKES *Modbus TCP Server – Data Points*, protocol v1.5](https://www.mennekes.de/fileadmin/MEN-Deutschland/emobility/01_documents/04_installer/AMTRON-4You500-4Business700-Modbus-TCP-Register-v1.5.pdf)
(firmware 1.5.21). Architecture, decisions and roadmap: [PLAN.md](PLAN.md).

> **Status: not yet verified on real hardware.** The logic is covered by 29 automated tests against a
> simulated wallbox. Details the PDF leaves open (32-bit word order, BCD time layout) are listed in
> PLAN.md and need confirmation. Use at your own risk, especially the control entities.

## Features
- **Sensors:** OCPP and vehicle state, charging relay, 3-phase power/current/voltage, total and session energy, session duration, signaled/min/max current, HEMS limits, faults.
- **Control** (needs HEMS *Read and Write*): pause/resume switch, charging current limit (6–16 A); power limit, safe current and communication timeout are disabled by default.
- UI setup and reconfigure flow (e.g. after an IP change).

## Scope
This integration deliberately sticks to the documented **Modbus TCP register map** and does the core things well:
monitor the charging state and meter values, and control the charging current. It does **not** use the wallbox's
HTTP/REST API, so it needs **no installer password or any other credentials**, and it does not provide
charging history/costs, system event logs, RFID/vehicle assignment or a bundled dashboard.
Those features need the REST API; see *Alternatives* below if you want them.

## Supported wallboxes
Built for the register map of the MENNEKES document
[*AMTRON 4You 500 / 4Business 700 – Modbus TCP Server – Data Points*, protocol v1.5](https://www.mennekes.de/fileadmin/MEN-Deutschland/emobility/01_documents/04_installer/AMTRON-4You500-4Business700-Modbus-TCP-Register-v1.5.pdf):

| Model | Status |
|---|---|
| AMTRON 4You 500 | In scope (named in the document) |
| AMTRON 4Business 700 | In scope (named in the document) |
| Variants of these (e.g. 4Business 730) | Expected to work (same protocol); not tested by this project |
| AMTRON 4You 400, 4Business 600 | Unverified: not named in the document. Other projects report the same register map; if yours answers with protocol version 1.5 on port 502 it should work. |

The integration checks the wallbox on setup (device id `AM` in register 141, protocol version 1.5 features); older
firmware without the protocol 1.5 registers still gets the basic read-only sensors.

**Not supported** (different protocol or register map): AMTRON 4You 100/300 (4You 310), Compact 2.0s, Start 2.0s
(Modbus **RTU**), AMTRON Xtra/Premium, AMTRON Charge Control, AMTRON Professional and AMEDIO.

## Alternatives
| If you have… | Use |
|---|---|
| AMTRON 4You 300/310, Compact 2.0s, Start 2.0s (Modbus RTU over RS-485 or a LAN adapter) | [memphi2/ha-mennekes-amtron](https://github.com/memphi2/ha-mennekes-amtron) |
| 4You 500 / 4Business 700 and you also want charging history, system events, RFID assignment or a dashboard (needs the installer password for the wallbox REST API) | [nobelp/mennekes-amtron-ha](https://github.com/nobelp/mennekes-amtron-ha) |
| AMTRON Professional | [alsFC/home-assistant-mennekes-amtron](https://github.com/alsFC/home-assistant-mennekes-amtron) |
| AMTRON Charge Control | [TenOfNine/Mennekes-HA-Integration](https://github.com/TenOfNine/Mennekes-HA-Integration), [cruxwerk/ha-mennekes-charge-control](https://github.com/cruxwerk/ha-mennekes-charge-control) |

These are independent community projects; they are listed for orientation and not tested or endorsed here.

## Requirements
- Home Assistant **2026.9.0 or newer** (first release with the shared modbus helpers).
- Modbus TCP server enabled in the wallbox web interface (*HEMS: read only* or *read and write*; control entities need the latter).
- A fixed IP / DHCP reservation for the wallbox.

## Installation
**HACS:** add `https://github.com/goggel/ha-mennekes` as a custom repository (type *Integration*), install, restart Home Assistant.
**Manual:** copy `custom_components/mennekes` into your `config/custom_components/`, restart.
Then *Settings → Devices & services → Add integration → MENNEKES AMTRON Wallbox* (host, port 502, unit id 1).

## Safety notes
- **Modbus TCP has no authentication or encryption.** Anyone who can reach port 502 can read the wallbox and, if HEMS is set to *Read and write*, change charging limits. Keep the wallbox in a trusted network or VLAN, do not expose port 502 to the internet, and prefer *Read only* if you do not need control.
- Writing a limit takes effect immediately on the real charger. Values 1–5 A are rejected (the device would treat them as 0 A).
- If Home Assistant or the network goes down while HEMS read/write is active, the wallbox falls back to its configured *Safe Current* after the communication timeout.

## Development
Python 3.14 (required by current Home Assistant). See *Testing* in [PLAN.md](PLAN.md) for the setup, then `.venv/bin/python -m pytest`.
CI runs the tests on the minimum and the latest HA, plus hassfest and HACS validation.

MIT licensed. Not affiliated with MENNEKES.
