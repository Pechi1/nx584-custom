"""Support for exposing NX584 elements as sensors."""

from datetime import timedelta
import logging
import threading
from typing import Any, override

import probatio
import requests

from homeassistant.components.binary_sensor import (
    DEVICE_CLASSES_SCHEMA as BINARY_SENSOR_DEVICE_CLASSES_SCHEMA,
    PLATFORM_SCHEMA as BINARY_SENSOR_PLATFORM_SCHEMA,
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_platform import (
    AddConfigEntryEntitiesCallback,
    AddEntitiesCallback,
)
from homeassistant.helpers.typing import ConfigType, DiscoveryInfoType
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from . import NX584ConfigEntry, async_import_yaml, create_client
from .const import CONF_EXCLUDE_ZONES, CONF_ZONE_TYPES, DEFAULT_HOST, DEFAULT_PORT

ARITECH_CHAR_MAP = str.maketrans(
    {
        "\x9c": "ü",
        "\x81": "ü",
        "\xfc": "ü",
        "\x96": "ö",
        "\x94": "ö",
        "\xf6": "ö",
        "\x84": "ä",
        "\xe4": "ä",
        "\x8e": "Ä",
        "\xc4": "Ä",
        "\x99": "Ö",
        "\xd6": "Ö",
        "\x9a": "Ü",
        "\xdc": "Ü",
        "\xe1": "ß",
        "\xdf": "ß",
    }
)


def _fix_zone_name(name: str) -> str:
    """Translate Aritech CS575 LCD character codes into proper UTF-8 umlauts."""
    return name.translate(ARITECH_CHAR_MAP)

_LOGGER = logging.getLogger(__name__)

BYPASS_ZONE_FLAGS = {"Bypass", "Inhibit"}
PROBLEM_ZONE_FLAGS = {
    "Trouble",
    "Low battery",
    "Tamper",
    "Loss of supervision",
    "Alarm memory",
}

# How long the server holds an event request open when there is nothing new.
EVENTS_POLL_TIMEOUT = 60
PARTITION_SCAN_INTERVAL = timedelta(seconds=3)

ZONE_TYPES_SCHEMA = probatio.Schema(
    {cv.positive_int: BINARY_SENSOR_DEVICE_CLASSES_SCHEMA}
)

PLATFORM_SCHEMA = BINARY_SENSOR_PLATFORM_SCHEMA.extend(
    {
        probatio.Optional(CONF_EXCLUDE_ZONES, default=[]): probatio.All(
            probatio.EnsureList(), [cv.positive_int]
        ),
        probatio.Optional(CONF_HOST, default=DEFAULT_HOST): cv.string,
        probatio.Optional(CONF_PORT, default=DEFAULT_PORT): probatio.Port(),
        probatio.Optional(CONF_ZONE_TYPES, default={}): ZONE_TYPES_SCHEMA,
    }
)


def _zone_flags_indicate_bypass(zone_flags: list[str]) -> bool:
    """Return if NX584 zone condition flags indicate bypass."""
    return not BYPASS_ZONE_FLAGS.isdisjoint(zone_flags)


def _zone_flags_indicate_problem(zone_flags: list[str]) -> bool:
    """Return if NX584 zone condition flags indicate a trouble/problem state."""
    return not PROBLEM_ZONE_FLAGS.isdisjoint(zone_flags)


async def async_setup_platform(
    hass: HomeAssistant,
    config: ConfigType,
    async_add_entities: AddEntitiesCallback,
    discovery_info: DiscoveryInfoType | None = None,
) -> None:
    """Import the YAML platform into a config entry."""
    await async_import_yaml(
        hass,
        {
            CONF_HOST: config[CONF_HOST],
            CONF_PORT: config[CONF_PORT],
            CONF_EXCLUDE_ZONES: config[CONF_EXCLUDE_ZONES],
            CONF_ZONE_TYPES: config[CONF_ZONE_TYPES],
        },
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NX584ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the NX584 zone and partition sensors from a config entry."""
    data = entry.runtime_data
    exclude: list[int] = entry.options.get(CONF_EXCLUDE_ZONES, [])
    zone_types: dict[str, str] = entry.options.get(CONF_ZONE_TYPES, {})

    if tuple(int(v) for v in data.version.split(".")) < (0, 2):
        _LOGGER.error("NX584 is too old to use for sensors (>=0.2 required)")
        return

    entities: list[BinarySensorEntity] = []

    async def _async_update_partitions() -> dict[int, dict[str, Any]]:
        try:
            partitions = await hass.async_add_executor_job(
                data.client.list_partitions
            )
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as err:
            raise UpdateFailed(f"Error communicating with NX584: {err}") from err
        return {int(part["number"]): part for part in partitions}

    partition_coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name=f"{entry.title} partitions",
        update_method=_async_update_partitions,
        update_interval=PARTITION_SCAN_INTERVAL,
    )
    await partition_coordinator.async_config_entry_first_refresh()

    for part_num in sorted(partition_coordinator.data):
        entities.append(
            NX584PartitionReadySensor(
                partition_coordinator,
                entry.title,
                entry.entry_id,
                part_num,
            )
        )

    if data.zones:
        zone_sensors: dict[int, NX584ZoneSensor] = {}

        for zone in sorted(data.zones, key=lambda zone: zone["number"] in exclude):
            enabled = zone["number"] not in exclude
            entities.append(
                NX584ZoneSensor(
                    zone,
                    BinarySensorDeviceClass(
                        zone_types.get(
                            str(zone["number"]), BinarySensorDeviceClass.OPENING
                        )
                    ),
                    entry.entry_id,
                    zone_sensors,
                    enabled,
                )
            )

        async_add_entities(entities)

        watcher = NX584Watcher(
            create_client(entry.data[CONF_HOST], entry.data[CONF_PORT]),
            zone_sensors,
        )
        entry.async_on_unload(watcher.stop)
        watcher.start()
    else:
        _LOGGER.warning("No zones found on NX584")
        async_add_entities(entities)


class NX584PartitionReadySensor(
    CoordinatorEntity[DataUpdateCoordinator[dict[int, dict[str, Any]]]],
    BinarySensorEntity,
):
    """Representation of a partition's 'Ready to arm' status."""

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[dict[int, dict[str, Any]]],
        title: str,
        entry_id: str,
        partition: int,
    ) -> None:
        """Initialize the partition ready binary sensor."""
        super().__init__(coordinator)
        self._partition = partition
        self._attr_name = f"{title} Partition {partition} Ready to arm"
        self._attr_unique_id = f"{entry_id}_partition_{partition}_ready"

    @property
    def _partition_data(self) -> dict[str, Any]:
        """Return current data dict for this partition."""
        return self.coordinator.data.get(self._partition, {})

    @property
    @override
    def available(self) -> bool:
        """Return if entity is available."""
        return super().available and self._partition in self.coordinator.data

    @property
    @override
    def is_on(self) -> bool:
        """Return true if the partition is ready to arm."""
        flags = self._partition_data.get("condition_flags", [])
        return "Ready to arm" in flags

    @property
    @override
    def icon(self) -> str:
        """Return dynamic icon based on ready state."""
        return "mdi:shield-check" if self.is_on else "mdi:shield-alert"

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return partition attributes."""
        return {
            "partition": self._partition,
            "condition_flags": self._partition_data.get("condition_flags", []),
        }
class NX584ZoneSensor(BinarySensorEntity):
    """Representation of a NX584 zone as a sensor."""

    _attr_should_poll = False

    def __init__(
        self,
        zone: dict[str, Any],
        zone_type: BinarySensorDeviceClass,
        entry_id: str,
        zone_sensors: dict[int, NX584ZoneSensor],
        enabled_default: bool = True,
    ) -> None:
        """Initialize the nx584 binary sensor."""
        self._zone = zone
        self._zone_sensors = zone_sensors
        self._attr_device_class = zone_type
        self._attr_unique_id = f"{entry_id}_{zone['number']}"
        self._attr_entity_registry_enabled_default = enabled_default

    @override
    async def async_added_to_hass(self) -> None:
        """Start receiving zone events."""
        self._zone_sensors[self._zone["number"]] = self

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Stop receiving zone events."""
        self._zone_sensors.pop(self._zone["number"], None)

    @property
    @override
    def name(self) -> str:
        """Return the name of the binary sensor."""
        return _fix_zone_name(self._zone["name"])

    @property
    @override
    def is_on(self) -> bool:
        """Return true if the binary sensor is on."""
        return self._zone["state"]

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the state attributes."""
        flags = self._zone.get("condition_flags", [])
        return {
            "zone_number": self._zone["number"],
            "bypassed": self._zone.get("bypassed", False),
            "problem": _zone_flags_indicate_problem(flags),
            "condition_flags": flags,
            "type_flags": self._zone.get("type_flags", []),
        }


class NX584Watcher(threading.Thread):
    """Event listener thread to process NX584 events."""

    def __init__(
        self,
        client,
        zone_sensors: dict[int, NX584ZoneSensor],
    ) -> None:
        """Initialize NX584 watcher thread."""
        super().__init__()
        self.daemon = True
        self._client = client
        self._zone_sensors = zone_sensors
        self._stop_event = threading.Event()

    def stop(self) -> None:
        """Ask the watcher to stop once the pending request returns."""
        self._stop_event.set()

    def _process_zone_event(self, event):
        zone = event["zone"]
        if zone_sensor := self._zone_sensors.get(zone):
            zone_sensor._zone["state"] = event["zone_state"]  # noqa: SLF001
            if "zone_flags" in event:
                zone_sensor._zone["condition_flags"] = list(event["zone_flags"])  # noqa: SLF001
                zone_sensor._zone["bypassed"] = _zone_flags_indicate_bypass(  # noqa: SLF001
                    event["zone_flags"]
                )
            zone_sensor.schedule_update_ha_state()

    def _process_events(self, events):
        for event in events:
            if event.get("type") == "zone_status":
                self._process_zone_event(event)

    def _run(self):
        """Throw away any existing events so we don't replay history."""
        self._client.get_events(timeout=EVENTS_POLL_TIMEOUT)
        while not self._stop_event.is_set():
            events = self._client.get_events(timeout=EVENTS_POLL_TIMEOUT)
            if events and not self._stop_event.is_set():
                self._process_events(events)

    @override
    def run(self):
        """Run the watcher."""
        while not self._stop_event.is_set():
            try:
                self._run()
            except (
                requests.exceptions.ConnectionError,
                requests.exceptions.Timeout,
            ):
                if self._stop_event.is_set():
                    return
                _LOGGER.error("Failed to reach NX584 server")
                self._stop_event.wait(10)
