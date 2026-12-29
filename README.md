# NX584 Extended – Home Assistant Custom Integration

Extended Home Assistant custom integration for **NX584 / Aritech CS575** alarm panels (communicating via [`pynx584`](https://github.com/kk7ds/pynx584)).

> **Notice:** This repository is based on the official [Home Assistant NX584 integration](https://github.com/home-assistant/core/tree/dev/homeassistant/components/nx584) (licensed under Apache License 2.0). All enhancements have been developed and tested exclusively with an **Aritech CS575** alarm panel; compatibility with other NX584-compatible panels (such as Caddx/GE NX-4/6/8) is untested.

## Requirements
- **Home Assistant:** Tested with 2026.12.
- **A running `pynx584` server** connected to the panel. The system status sensors need version 0.10 or later; everything else also works with older servers.
- **Recommended server:** [Pechi1/pynx584](https://github.com/Pechi1/pynx584/tree/feature/refresh-open-zones), a fork that includes a [Docker Compose setup for the CS575](https://github.com/Pechi1/pynx584/tree/feature/refresh-open-zones/deploy/aritech-cs575). It regularly requests the status of open zones. With the original server, a zone stays open until the server is restarted if the panel's message about closing it is lost.

## Installation

### Option 1: Via HACS (Recommended)
1. Open **HACS** in Home Assistant.
2. Click the three dots in the top right corner and select **Custom repositories**.
3. Add the URL of this GitHub repository and select **Integration** as the category.
4. Search for **NX584 Extended** in HACS, install it, and restart Home Assistant.

### Option 2: Manual Installation
1. Copy the `custom_components/nx584` folder into your Home Assistant `/config/custom_components/` directory.
2. Restart Home Assistant.

## Configuration
1. Go to **Settings → Devices & services → Add integration**, select **NX584**, and enter the host and port of the server (default port: `5007`). This custom component automatically overrides the built-in `nx584` integration, so an existing entry keeps working.
2. Open **Configure** on the integration to choose the partitions and zones in use.
3. In the second step, assign the zones to the partitions as programmed in the panel. The server does not provide this assignment. Nothing is changed in the panel.

To set the type of a zone (door, motion, smoke, ...), open the settings of its entity and choose *Show as*.

## Entities
`N` is the number of the partition.

| Entity | Description |
|---|---|
| Alarm panel per partition | State, arm home, arm away and disarm |
| `Partition N Ready to arm` | On if the panel reports the partition as ready |
| `Partition N Open zones` | Number of open zones, names in the attribute `zones` |
| `Partition N Zones with problems` | Number of zones with a problem, names and causes in the attribute `zones` |
| One binary sensor per zone | Open or closed; attributes `zone_number`, `partitions`, `bypassed`, `problem`, `condition_flags` and `type_flags` |
| `Panel connection` | Off if the server has not heard from the panel for 5 minutes |
| `AC failure`, `Battery`, `Box tamper`, `Siren trouble`, `Fuse or ground fault`, `Expander trouble`, `Communication trouble`, `Phone line fault`, `Clock not set` | System status; the exact faults are in the attribute `status_flags` |
| `Log` | Event entity for the panel's log, e.g. alarms and who armed or disarmed |

The two zone lists only exist for partitions that have zones assigned.

## Enhancements over the Built-in Integration
- **Multi-Partition Support:** Automatically creates individual `alarm_control_panel` entities for all partitions reported by the panel (using the proper partition bitmask for arm/disarm commands).
- **Accurate Armed States:** Distinguishes between **Armed Home (`Stay`)** via the `"Entryguard (stay mode)"` condition flag and **Armed Away (`Exit`)**, displays **Arming** during active `"Exit 1"` / `"Exit 2"` delays and **Pending** during the entry delay (`"Entry"`), and **Triggered** for burglary and fire sirens as well as for alarms of zones that are programmed to sound only the keypad.
- **Extended Diagnostics:** Exposes `partition` and `condition_flags` directly as entity attributes.
- **Responsive UI Updates:** Applies partition and zone events immediately; polling (partitions every 3 s, zones every 60 s) corrects anything missed.
- **Robust Reconnects:** Reads the full state again after the NX584 server restarts, and marks entities unavailable while it cannot be reached.
- **Partition Selection:** Choose the partitions in use via *Configure*; the entities of unused partitions are removed.
- **Zone Selection:** Choose the zones in use in the same dialog; the entities of the others are disabled and keep their settings.
- **Zones per Partition:** Assign the zones to partitions in the same dialog. Each partition then gets the sensors `Open zones` and `Zones with problems`, which list the zone names in the attribute `zones`.
- **Corrected Zone Flags:** `pynx584` lacks the flag for tampering and therefore reports e.g. a tampered zone as `Trouble` and a low battery as `Loss of supervision`. The integration shows the correct names.
- **System Status:** Diagnostic sensors for mains, battery, tamper, siren, expanders, communication, phone line and clock, and whether the server still hears from the panel.
- **Panel Log:** An event entity for the entries of the panel's log, such as alarms and who armed or disarmed.
- **Fast Development Reloading:** Includes `hot_reload.py` (MIT License, by David Coulson) to reload Python changes via the `nx584.reload_code` action without restarting Home Assistant.
- **Partition Ready-to-Arm Sensors:** Creates a dedicated `Ready to arm` binary sensor per partition so you can see at a glance whether all zones in that area are closed.
- **Zone Trouble & Flag Attributes:** Exposes `problem`, `condition_flags`, and `type_flags` directly as live attributes on every zone binary sensor.
- **Aritech LCD Umlaut Support:** Automatically decodes Aritech CS575 LCD character codes (such as `ü` and `ö`) into proper UTF-8 zone names.

## Known Limitations
- **Phone line fault:** The panel reports this fault if it monitors its phone line but none is connected, for example because it uses a GSM module. In that case, disable the entity or the line monitoring in the panel.
- **Clock not set:** The server sets the panel's clock only when it starts. Restart the server to set it again, and make sure that it runs in the correct time zone.
- **Zone flags:** The integration corrects the wrong flag names of `pynx584` (see *Corrected Zone Flags*). If a later server version fixes them itself, this correction has to be removed from the integration.
- **Commands:** The panel only accepts the commands that are enabled for its serial interface, such as arming or bypassing zones.
