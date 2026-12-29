"""Support for exposing NX584 elements as sensors."""

import logging
from typing import Any, override

import probatio

from homeassistant.components.binary_sensor import (
    DEVICE_CLASSES_SCHEMA as BINARY_SENSOR_DEVICE_CLASSES_SCHEMA,
    PLATFORM_SCHEMA as BINARY_SENSOR_PLATFORM_SCHEMA,
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import CONF_HOST, CONF_PORT, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_platform import (
    AddConfigEntryEntitiesCallback,
    AddEntitiesCallback,
)
from homeassistant.helpers.typing import ConfigType, DiscoveryInfoType
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import NX584ConfigEntry, async_import_yaml
from .const import (
    CONF_EXCLUDE_ZONES,
    CONF_PARTITIONS,
    CONF_ZONE_PARTITIONS,
    CONF_ZONE_TYPES,
    DEFAULT_HOST,
    DEFAULT_PORT,
)
from .coordinator import (
    NX584Coordinator,
    NX584SystemCoordinator,
    fix_zone_name,
    zone_problems,
)

_LOGGER = logging.getLogger(__name__)

# Unique ID suffix: name, device class, flags of the system status
SYSTEM_SENSORS: dict[str, tuple[str, BinarySensorDeviceClass, set[str]]] = {
    "ac_fail": ("AC failure", BinarySensorDeviceClass.PROBLEM, {"AC fail"}),
    "low_battery": ("Battery", BinarySensorDeviceClass.BATTERY, {"Low battery"}),
    "box_tamper": (
        "Box tamper",
        BinarySensorDeviceClass.TAMPER,
        {"Box tamper", "Expander box tamper"},
    ),
    "siren": (
        "Siren trouble",
        BinarySensorDeviceClass.PROBLEM,
        {"Siren tamper/trouble", "Expander bell fault"},
    ),
    "fuse": (
        "Fuse or ground fault",
        BinarySensorDeviceClass.PROBLEM,
        {"Fuse fault", "Ground fault"},
    ),
    "expander": (
        "Expander trouble",
        BinarySensorDeviceClass.PROBLEM,
        {
            "Expander AC failure",
            "Expander low battery",
            "Expander loss of supervision",
            "Expander auxiliary output over current",
        },
    ),
    "communication": (
        "Communication trouble",
        BinarySensorDeviceClass.PROBLEM,
        {
            "Fail to communicate",
            "Auxiliary communication channel failure",
        },
    ),
    "phone_line": (
        "Phone line fault",
        BinarySensorDeviceClass.PROBLEM,
        {"Phone fault", "Phone line faulted"},
    ),
    "clock": (
        "Clock not set",
        BinarySensorDeviceClass.PROBLEM,
        {"Loss of system time"},
    ),
}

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
    selected: list[int] = entry.options.get(CONF_PARTITIONS, [])
    known_partitions: set[int] = set()

    @callback
    def _async_add_new_partitions() -> None:
        new = [
            number
            for number in sorted(data.partitions.data)
            if number not in known_partitions and (not selected or number in selected)
        ]
        known_partitions.update(new)
        if new:
            async_add_entities(
                NX584PartitionReadySensor(
                    data.partitions, entry.title, entry.entry_id, number
                )
                for number in new
            )

    _async_add_new_partitions()
    entry.async_on_unload(data.partitions.async_add_listener(_async_add_new_partitions))

    async_add_entities(
        [NX584PanelConnectionSensor(data.system, entry.title, entry.entry_id)]
    )
    if data.system.data.flags is not None:
        async_add_entities(
            NX584SystemSensor(data.system, entry.title, entry.entry_id, key)
            for key in SYSTEM_SENSORS
        )

    # This is the version of the server's API, not that of the pynx584 package.
    if [int(v) for v in data.version.split(".")] < [1, 1]:
        _LOGGER.error("NX584 is too old to use for sensors (pynx584 >=0.2 required)")
        return

    exclude: list[int] = entry.options.get(CONF_EXCLUDE_ZONES, [])
    zone_types: dict[str, str] = entry.options.get(CONF_ZONE_TYPES, {})
    zone_partitions: dict[str, list[int]] = entry.options.get(CONF_ZONE_PARTITIONS, {})
    known_zones: set[int] = set()

    @callback
    def _async_add_new_zones() -> None:
        # Excluded zones go last, so they don't take the entity ID of a used zone.
        new = sorted(
            data.zones.data.keys() - known_zones,
            key=lambda number: (number in exclude, number),
        )
        known_zones.update(new)
        if new:
            async_add_entities(
                NX584ZoneSensor(
                    data.zones,
                    number,
                    BinarySensorDeviceClass(
                        zone_types.get(str(number), BinarySensorDeviceClass.OPENING)
                    ),
                    entry.entry_id,
                    number not in exclude,
                    zone_partitions.get(str(number), []),
                )
                for number in new
            )

    if not data.zones.data:
        _LOGGER.warning("No zones found on NX584")
    _async_add_new_zones()
    entry.async_on_unload(data.zones.async_add_listener(_async_add_new_zones))


class NX584PartitionReadySensor(
    CoordinatorEntity[NX584Coordinator], BinarySensorEntity
):
    """Representation of a partition's 'Ready to arm' status."""

    def __init__(
        self,
        coordinator: NX584Coordinator,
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


class NX584ZoneSensor(CoordinatorEntity[NX584Coordinator], BinarySensorEntity):
    """Representation of a NX584 zone as a sensor."""

    def __init__(
        self,
        coordinator: NX584Coordinator,
        number: int,
        zone_type: BinarySensorDeviceClass,
        entry_id: str,
        enabled_default: bool,
        partitions: list[int],
    ) -> None:
        """Initialize the nx584 binary sensor."""
        super().__init__(coordinator)
        self._number = number
        self._partitions = partitions
        self._zone = coordinator.data[number]
        self._attr_device_class = zone_type
        self._attr_unique_id = f"{entry_id}_{number}"
        self._attr_entity_registry_enabled_default = enabled_default

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Take over the zone's new data."""
        self._zone = self.coordinator.data.get(self._number, self._zone)
        super()._handle_coordinator_update()

    @property
    @override
    def available(self) -> bool:
        """Return if the server reports this zone."""
        return super().available and self._number in self.coordinator.data

    @property
    @override
    def name(self) -> str:
        """Return the name of the binary sensor."""
        return fix_zone_name(self._zone["name"])

    @property
    @override
    def is_on(self) -> bool | None:
        """Return true if the zone is open, None if its state is not known yet."""
        return self._zone["state"]

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the state attributes."""
        flags = self._zone.get("condition_flags", [])
        return {
            "zone_number": self._number,
            "partitions": self._partitions,
            "bypassed": self._zone.get("bypassed", False),
            "problem": bool(zone_problems(flags)),
            "condition_flags": flags,
            "type_flags": self._zone.get("type_flags", []),
        }


class NX584PanelConnectionSensor(
    CoordinatorEntity[NX584SystemCoordinator], BinarySensorEntity
):
    """Whether the server still hears from the panel."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: NX584SystemCoordinator, title: str, entry_id: str
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_name = f"{title} Panel connection"
        self._attr_unique_id = f"{entry_id}_panel_connection"

    @property
    @override
    def is_on(self) -> bool:
        """Return true if the panel is connected."""
        return self.coordinator.data.panel_connected


class NX584SystemSensor(CoordinatorEntity[NX584SystemCoordinator], BinarySensorEntity):
    """A fault of the panel as a whole."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: NX584SystemCoordinator, title: str, entry_id: str, key: str
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        name, self._attr_device_class, self._flags = SYSTEM_SENSORS[key]
        self._attr_name = f"{title} {name}"
        self._attr_unique_id = f"{entry_id}_system_{key}"

    @property
    def _active(self) -> list[str]:
        """Return the flags that are set."""
        return [f for f in self.coordinator.data.flags or [] if f in self._flags]

    @property
    @override
    def is_on(self) -> bool:
        """Return true if there is a fault."""
        return bool(self._active)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the exact faults."""
        return {"status_flags": self._active}
