# NX584 Extended – Home Assistant Custom Integration

Extended Home Assistant custom integration for **NX584 / Aritech CS575** alarm panels (communicating via [`pynx584`](https://github.com/kk7ds/pynx584)).

> **Notice:** This repository is a modified fork based on the official [Home Assistant NX584 integration](https://home-assistant.io) (licensed under Apache License 2.0).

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
