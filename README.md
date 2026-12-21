# NX584 Extended – Home Assistant Custom Integration

Extended Home Assistant custom integration for **NX584 / Aritech CS575** alarm panels (communicating via [`pynx584`](https://github.com/kk7ds/pynx584)).

> **Notice:** This repository is based on the official [Home Assistant NX584 integration](https://github.com) (licensed under Apache License 2.0). All enhancements have been developed and tested exclusively with an **Aritech CS575** alarm panel; compatibility with other NX584-compatible panels (such as Caddx/GE NX-4/6/8) is untested.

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
Configuration works identically to the built-in integration (see the [official Home Assistant NX584 documentation](https://home-assistant.io)). This custom component automatically overrides the built-in `nx584` integration.

## Enhancements over the Built-in Integration
- **Multi-Partition Support:** Automatically creates individual `alarm_control_panel` entities for all partitions reported by the panel (using the proper partition bitmask for arm/disarm commands).
- **Accurate Armed States:** Distinguishes between **Armed Home (`Stay`)** via the `"Entryguard (stay mode)"` condition flag and **Armed Away (`Exit`)**, and displays **Arming** during active `"Exit 1"` / `"Exit 2"` delays.
- **Extended Diagnostics:** Exposes `partition` and `condition_flags` directly as entity attributes.
- **Responsive UI Updates:** Performs an immediate state refresh after arm/disarm commands to avoid polling delays.
- **Fast Development Reloading:** Includes `hot_reload.py` (MIT License, by David Coulson) to reload Python changes via the `nx584.reload_code` action without restarting Home Assistant.
- **Partition Ready-to-Arm Sensors:** Creates a dedicated `Ready to arm` binary sensor per partition so you can see at a glance whether all zones in that area are closed.
- **Zone Trouble & Flag Attributes:** Exposes `problem`, `condition_flags`, and `type_flags` directly as live attributes on every zone binary sensor.
- **Aritech LCD Umlaut Support:** Automatically decodes Aritech CS575 LCD character codes (such as `ü` and `ö`) into proper UTF-8 zone names.