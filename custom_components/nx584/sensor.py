"""Sensors that summarize the zones of each partition."""

from typing import Any, override

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import NX584ConfigEntry
from .const import CONF_EXCLUDE_ZONES, CONF_PARTITIONS, CONF_ZONE_PARTITIONS
from .coordinator import NX584Coordinator, fix_zone_name, zone_problems


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NX584ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of each partition that has zones assigned to it."""
    excluded: list[int] = entry.options.get(CONF_EXCLUDE_ZONES, [])
    selected: list[int] = entry.options.get(CONF_PARTITIONS, [])
    zones_of: dict[int, set[int]] = {}
    for zone, partitions in entry.options.get(CONF_ZONE_PARTITIONS, {}).items():
        for partition in partitions:
            if int(zone) not in excluded and (not selected or partition in selected):
                zones_of.setdefault(partition, set()).add(int(zone))

    async_add_entities(
        sensor(
            entry.runtime_data.zones, entry.title, entry.entry_id, partition, numbers
        )
        for partition, numbers in sorted(zones_of.items())
        for sensor in (NX584OpenZonesSensor, NX584ProblemZonesSensor)
    )


class NX584ZonesSensor(CoordinatorEntity[NX584Coordinator], SensorEntity):
    """Number of zones of a partition that something applies to."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _key: str
    _label: str

    def __init__(
        self,
        coordinator: NX584Coordinator,
        title: str,
        entry_id: str,
        partition: int,
        numbers: set[int],
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._partition = partition
        self._numbers = sorted(numbers)
        self._attr_name = f"{title} Partition {partition} {self._label}"
        self._attr_unique_id = f"{entry_id}_partition_{partition}_{self._key}"

    def _text(self, zone: dict[str, Any]) -> str | None:
        """Return how to list the zone, None if it is not to be counted."""
        raise NotImplementedError

    @property
    def _texts(self) -> list[str]:
        """Return the texts of the zones that count."""
        data = self.coordinator.data
        texts = (self._text(data[n]) for n in self._numbers if n in data)
        return [text for text in texts if text is not None]

    @property
    @override
    def native_value(self) -> int:
        """Return the number of zones."""
        return len(self._texts)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the zones by name."""
        return {"partition": self._partition, "zones": self._texts}


class NX584OpenZonesSensor(NX584ZonesSensor):
    """Open zones of a partition."""

    _attr_icon = "mdi:door-open"
    _key = "open_zones"
    _label = "Open zones"

    @override
    def _text(self, zone: dict[str, Any]) -> str | None:
        return fix_zone_name(zone["name"]) if zone["state"] else None


class NX584ProblemZonesSensor(NX584ZonesSensor):
    """Zones of a partition with a trouble."""

    _attr_icon = "mdi:alert-circle-outline"
    _key = "problem_zones"
    _label = "Zones with problems"

    @override
    def _text(self, zone: dict[str, Any]) -> str | None:
        problems = zone_problems(zone.get("condition_flags", []))
        if not problems:
            return None
        return f"{fix_zone_name(zone['name'])} ({', '.join(problems)})"
