"""Event entity for the panel's log."""

import re
from typing import override

from nx584.model import LogEvent

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import slugify

from . import NX584ConfigEntry
from .coordinator import NX584Coordinator, fix_zone_name, log_signal

UNKNOWN = "unknown_event"
EVENT_TYPES = sorted(
    {
        slugify(name)
        for codes in (
            LogEvent.ZONE_EVENT_CODES,
            LogEvent.USER_EVENT_CODES,
            LogEvent.DEVICE_EVENT_CODES,
            LogEvent.NONE_EVENT_CODES,
        )
        for name in codes.values()
    }
    | {UNKNOWN}
)
LOG_TEXT = re.compile(r"(?:(Zone|User|Device) (\d+) )?(.+)")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NX584ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the log event entity."""
    async_add_entities(
        [NX584LogEvent(entry.runtime_data.zones, entry.title, entry.entry_id)]
    )


class NX584LogEvent(EventEntity):
    """The latest entry of the panel's log."""

    _attr_event_types = EVENT_TYPES
    _attr_icon = "mdi:clipboard-text-clock-outline"
    _attr_should_poll = False

    def __init__(self, zones: NX584Coordinator, title: str, entry_id: str) -> None:
        """Initialize the event entity."""
        self._zones = zones
        self._entry_id = entry_id
        self._attr_name = f"{title} Log"
        self._attr_unique_id = f"{entry_id}_log"

    @override
    async def async_added_to_hass(self) -> None:
        """Listen for log entries."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, log_signal(self._entry_id), self._async_log
            )
        )

    @callback
    def _async_log(self, text: str) -> None:
        """Handle an entry such as "Zone 13 Alarm"."""
        match = LOG_TEXT.fullmatch(text)
        source, number, what = match.groups() if match else (None, None, text)
        event_type = slugify(what)
        attributes: dict[str, str | int] = {"text": text}
        if source and number:
            attributes[source.lower()] = int(number)
            if source == "Zone" and (zone := self._zones.data.get(int(number))):
                attributes["zone_name"] = fix_zone_name(zone["name"])
        self._trigger_event(
            event_type if event_type in EVENT_TYPES else UNKNOWN, attributes
        )
        self.async_write_ha_state()
