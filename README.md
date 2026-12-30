# AMTRON Connect – Home Assistant integration

Unofficial, local Modbus TCP integration for MENNEKES AMTRON 4You 400/500 and 4Business 600/700 wallboxes,
built on Home Assistant's shared `modbus` connection. No cloud, no extra Python packages.

**No installer password needed:** the integration only uses Modbus TCP. The Modbus TCP server has to be enabled
in the wallbox once (see *Requirements*).

Register map: [MENNEKES *Modbus TCP Server – Data Points*, protocol v1.5](https://www.mennekes.de/fileadmin/MEN-Deutschland/emobility/01_documents/04_installer/AMTRON-4You500-4Business700-Modbus-TCP-Register-v1.5.pdf)
(firmware 1.5.21). Architecture, decisions and roadmap: [PLAN.md](PLAN.md).

> **Status: not yet verified on real hardware.** The logic is covered by automated tests against a
> simulated wallbox. Open questions are listed in PLAN.md. Use at your own risk, especially the control
> entities. Feedback is welcome: *Download diagnostics* on the integration page contains the raw registers
> (host and device name are removed).

## Features
- **Sensors:** OCPP and vehicle state, charging relay, 3-phase power/current/voltage, total and session energy, session duration, signaled/min/max current, HEMS limits, faults.
- **Control** (needs HEMS *Read and Write*): pause/resume switch, charging current limit (6–16 A, up to 32 A on 7.4 and 22 kW models); power limit, safe current and communication timeout are disabled by default. Resuming restores the last limit, also after a restart; if none is known yet it starts with 6 A.
- UI setup and reconfigure flow (e.g. after an IP change).
- Automatic discovery over DHCP, using the MAC prefixes that [evcc](https://github.com/evcc-io/evcc) lists for these
  wallboxes (**untested on hardware**). A wallbox is offered only if it answers over Modbus TCP (port 502, unit id 1)
  as a supported device, so Modbus has to be enabled first; if you enable it later, restart Home Assistant or
  add the wallbox by hand. Once Home Assistant has seen the MAC address, it follows the wallbox to a new IP address
  (a host name you entered is kept). Discovery needs Home Assistant to see the wallbox's DHCP traffic or ARP entry, so
  it usually does not work across subnets or VLANs; add the wallbox by IP address there.

## Scope
This integration deliberately sticks to the documented **Modbus TCP register map** and does the core things well:
monitor the charging state and meter values, and control the charging current. It does **not** use the wallbox's
HTTP/REST API, so it needs **no installer password or any other credentials**, and it does not provide
charging history/costs, system event logs, RFID/vehicle assignment or a bundled dashboard.
Those features need the REST API; see *Alternatives* below if you want them.

## Supported wallboxes
**No model has been tested by this project yet.** *Basis* says why a model is expected to work.

| Series | Models | Power | Basis |
|---|---|---|---|
| AMTRON 4You 400 | 410, 460 | 7.4 / 11 / 22 kW | evcc |
| AMTRON 4You 500 | 510, 560 | 7.4 / 11 / 22 kW | MENNEKES document, evcc |
| AMTRON 4Business 600 | 610, 620, 630 | 22 kW | evcc |
| AMTRON 4Business 700 | 710, 730, 760, 780 | 7.4 / 11 / 22 kW | MENNEKES document, evcc |
| KOSTAL ENECTOR G2 | – | – | evcc |
| Viessmann Charging Station | – | 11 / 22 kW | evcc |

- *MENNEKES document*: named in [*AMTRON 4You 500 / 4Business 700 – Modbus TCP Server – Data Points*](https://www.mennekes.de/fileadmin/MEN-Deutschland/emobility/01_documents/04_installer/AMTRON-4You500-4Business700-Modbus-TCP-Register-v1.5.pdf).
- *evcc*: [evcc](https://github.com/evcc-io/evcc) controls these with the same registers
  ([template](https://github.com/evcc-io/evcc/blob/master/templates/definition/charger/omcci-mennekes.yaml)).
  The KOSTAL and Viessmann variants are not confirmed on a device there either.
- The suffix (`C2` cable, `T2` / `T2S` socket) makes no difference. The model numbers are those listed by
  [Symcon](https://www.symcon.de/en/service/documentation/module-reference/devices/mennekes/device-list/).

The integration reads the manufacturer (register 141) on setup and before every write, so nothing is written to an
unrelated Modbus device. Controlling the wallbox needs protocol 1.5 or newer (register 120); older firmware gets the
basic read-only sensors.

**Current limit above 16 A (7.4 kW and 22 kW models).** The document only mentions 6–16 A although it covers these
models too. The integration offers more, up to 32 A, only if the maximum power reported by the wallbox (register 2013)
requires it, for example 22 080 W on three phases. Otherwise the maximum stays at 16 A. This is **untested**: after
setting more than 16 A, check that *Signaled current* follows.

**Not supported** (different protocol or register map): AMTRON 4You 100/300 (4You 310), Compact 2.0s, Start 2.0s
(Modbus **RTU**), AMTRON Xtra/Premium, AMTRON Charge Control, AMTRON Professional and AMEDIO.

## Alternatives
| If you have… | Use |
|---|---|
| AMTRON 4You 300/310, Compact 2.0s, Start 2.0s (Modbus RTU over RS-485 or a LAN adapter) | [memphi2/ha-mennekes-amtron](https://github.com/memphi2/ha-mennekes-amtron) |
| 4You 400/500 or 4Business 600/700 and you also want charging history, system events, RFID assignment or a dashboard (needs the installer password for the wallbox REST API) | [nobelp/mennekes-amtron-ha](https://github.com/nobelp/mennekes-amtron-ha) |
| Older AMTRON Xtra/Premium with HCC3 | [daneb255/amtron-home-assistant-hacs](https://github.com/daneb255/amtron-home-assistant-hacs) |
| AMTRON Professional | [alsFC/home-assistant-mennekes-amtron](https://github.com/alsFC/home-assistant-mennekes-amtron) |
| AMTRON Charge Control | [TenOfNine/Mennekes-HA-Integration](https://github.com/TenOfNine/Mennekes-HA-Integration), [cruxwerk/ha-mennekes-charge-control](https://github.com/cruxwerk/ha-mennekes-charge-control) |

These are independent community projects; they are listed for orientation and not tested or endorsed here.

## Requirements
- Home Assistant **2026.9.0 or newer** (first release with the shared modbus helpers).
- Modbus TCP server enabled in the wallbox web interface (*HEMS: read only* or *read and write*; control entities need the latter).
  This one-time setting is made in the wallbox itself and may ask for a login there, depending on model and firmware.
  The integration never asks for or stores it. If your installer has already enabled Modbus TCP, you need no login at all.
- A fixed IP / DHCP reservation for the wallbox.
- No other Modbus client on the wallbox: other projects report that it serves only one connection at a time, so evcc, an energy manager or a second integration would conflict.

## Installation
**HACS:** add `https://github.com/goggel/ha-amtron-connect` as a custom repository (type *Integration*), install, restart Home Assistant.
**Manual:** copy `custom_components/amtron_connect` into your `config/custom_components/`, restart.
Then *Settings → Devices & services → Add integration → AMTRON Connect* (host, port 502, unit id 1).

## Safety notes
- **Modbus TCP has no authentication or encryption.** Anyone who can reach port 502 can read the wallbox and, if HEMS is set to *Read and write*, change charging limits. Keep the wallbox in a trusted network or VLAN, do not expose port 502 to the internet, and prefer *Read only* if you do not need control.
- Writing a limit takes effect immediately on the real charger. Values 1–5 A are rejected (the device would treat them as 0 A).
- If Home Assistant or the network goes down while HEMS read/write is active, the wallbox falls back to its configured *Safe Current* after the communication timeout. This also ends a pause, unless *Safe Current* is 0 A.

## Development
Python 3.14 (required by current Home Assistant). See *Testing* in [PLAN.md](PLAN.md) for the setup, then `.venv/bin/python -m pytest`.
CI runs the tests on the minimum HA and the newest one the test plugin supports, plus hassfest and HACS validation.

MIT licensed. Not affiliated with MENNEKES, KOSTAL or Viessmann.
