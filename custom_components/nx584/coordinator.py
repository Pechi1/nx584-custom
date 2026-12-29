"""Data coordinators and event listener for the NX584 integration."""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from email.utils import parsedate_to_datetime
from typing import Any, override

import requests
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from nx584 import client as nx584_client

_LOGGER = logging.getLogger(__name__)

# Whatever the server or the connection can throw at us: connection errors and
# timeouts, but also truncated answers, invalid JSON and missing keys.
CLIENT_ERRORS = (requests.exceptions.RequestException, ValueError, KeyError)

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


def fix_zone_name(name: str) -> str:
    """Translate Aritech CS575 LCD character codes into proper UTF-8 umlauts."""
    return name.translate(ARITECH_CHAR_MAP)


# The server's list of zone condition flags lacks "Tampered" (bit 1), so it reports
# each of the following bits under the name of the one before. Checked with a
# CS575 and against the openHAB binding for the same protocol.
ZONE_FLAG_CORRECTIONS = {
    "Trouble": "Tamper",
    "Bypass": "Trouble",
    "Inhibit": "Bypass",
    "Low battery": "Inhibit",
    "Loss of supervision": "Low battery",
    "Reserved": "Loss of supervision",
}

BYPASS_ZONE_FLAGS = {"Bypass", "Inhibit"}

PROBLEM_ZONE_FLAGS = {"Tamper", "Trouble", "Low battery", "Loss of supervision"}

SYSTEM_SCAN_INTERVAL = timedelta(seconds=30)
# The server asks the panel for its status after two minutes of silence, so a
# longer silence means that the serial connection to the panel is interrupted.
PANEL_TIMEOUT = 300

PARTITION_SCAN_INTERVAL = timedelta(seconds=3)
# Zone changes arrive as events; polling only corrects anything that was missed.
ZONE_SCAN_INTERVAL = timedelta(seconds=60)

# How long the server holds an event request open when there is nothing new.
EVENTS_POLL_TIMEOUT = 60
RETRY_DELAY = 10


def correct_zone_flags(server_flags: list[str]) -> dict[str, Any]:
    """Return the zone data that follows from the server's condition flags."""
    flags = [ZONE_FLAG_CORRECTIONS.get(flag, flag) for flag in server_flags]
    return {
        "condition_flags": flags,
        "bypassed": not BYPASS_ZONE_FLAGS.isdisjoint(flags),
    }


def fetch_zones(client: nx584_client.Client) -> list[dict[str, Any]]:
    """Return the zones with corrected condition flags."""
    return [
        {**zone, **correct_zone_flags(zone.get("condition_flags", []))}
        for zone in client.list_zones()
    ]


def zone_problems(zone_flags: list[str]) -> list[str]:
    """Return the condition flags of a zone that indicate a problem."""
    return [flag for flag in zone_flags if flag in PROBLEM_ZONE_FLAGS]


def log_signal(entry_id: str) -> str:
    """Return the dispatcher signal for entries of the panel's log."""
    return f"nx584_log_{entry_id}"


@dataclass(frozen=True)
class NX584System:
    """State of the panel as a whole."""

    flags: list[str] | None  # None: the server is too old to tell
    panel_connected: bool


class NX584SystemCoordinator(DataUpdateCoordinator[NX584System]):
    """Poll the panel's system status and the server's connection to the panel."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, url: str, timeout: int
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{entry.title} system",
            update_interval=SYSTEM_SCAN_INTERVAL,
        )
        self._url = url.rstrip("/")
        self._timeout = timeout

    def _fetch(self) -> NX584System:
        """Read the status; the client library has no method for it."""
        response = requests.get(f"{self._url}/version", timeout=self._timeout)
        connected = True
        if response.ok and (last_active := response.json().get("last_active")):
            # Both times are the server's, so its clock may differ from ours.
            now = parsedate_to_datetime(response.headers["Date"]).timestamp()
            connected = now - last_active < PANEL_TIMEOUT
        elif response.ok and last_active == 0:
            connected = False

        response = requests.get(f"{self._url}/system", timeout=self._timeout)
        if response.status_code == 404:
            return NX584System(None, connected)
        response.raise_for_status()
        return NX584System(response.json()["status_flags"], connected)

    @override
    async def _async_update_data(self) -> NX584System:
        """Fetch the status."""
        try:
            return await self.hass.async_add_executor_job(self._fetch)
        except CLIENT_ERRORS as err:
            raise UpdateFailed(f"Error communicating with NX584: {err}") from err


class NX584Coordinator(DataUpdateCoordinator[dict[int, dict[str, Any]]]):
    """Poll a list of numbered items and merge in changes pushed as events."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        name: str,
        fetch: Callable[[], list[dict[str, Any]]],
        update_interval: timedelta,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{entry.title} {name}",
            update_interval=update_interval,
        )
        self._fetch = fetch
        self._changed_during_fetch: dict[int, dict[str, Any]] = {}

    @override
    async def _async_update_data(self) -> dict[int, dict[str, Any]]:
        """Fetch all items."""
        self._changed_during_fetch = {}
        try:
            items = await self.hass.async_add_executor_job(self._fetch)
            data = {int(item["number"]): item for item in items}
        except CLIENT_ERRORS as err:
            raise UpdateFailed(f"Error communicating with NX584: {err}") from err
        # An event received during the request may be newer than its answer.
        for number, changes in self._changed_during_fetch.items():
            if number in data:
                data[number] = {**data[number], **changes}
        return data

    @callback
    def async_apply_change(self, number: int, changes: dict[str, Any]) -> None:
        """Merge the change reported by an event."""
        self._changed_during_fetch.setdefault(number, {}).update(changes)
        if self.data and number in self.data:
            self.data[number] = {**self.data[number], **changes}
            self.async_update_listeners()


class NX584Watcher(threading.Thread):
    """Event listener thread to process NX584 events."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: nx584_client.Client,
        partitions: NX584Coordinator,
        zones: NX584Coordinator,
    ) -> None:
        """Initialize NX584 watcher thread."""
        super().__init__(name="nx584-watcher", daemon=True)
        self._hass = hass
        self._client = client
        self._partitions = partitions
        self._zones = zones
        self._stop_event = threading.Event()

    def stop(self) -> None:
        """Ask the watcher to stop once the pending request returns."""
        self._stop_event.set()

    @callback
    def _async_process_events(self, events: list[dict[str, Any]]) -> None:
        """Hand events to the coordinators (runs in the event loop)."""
        if self._stop_event.is_set():
            return
        for event in events:
            try:
                self._async_process_event(event)
            except KeyError, TypeError:
                _LOGGER.warning("Ignoring malformed NX584 event: %s", event)

    @callback
    def _async_process_event(self, event: dict[str, Any]) -> None:
        """Process one event."""
        if event.get("type") == "zone_status":
            changes: dict[str, Any] = {"state": event["zone_state"]}
            if "zone_flags" in event:
                changes |= correct_zone_flags(event["zone_flags"])
            self._zones.async_apply_change(event["zone"], changes)
        elif event.get("type") == "partition":
            self._partitions.async_apply_change(
                event["partition"],
                {
                    "condition_flags": list(event["partition_flags"]),
                    "armed": event["partition_is_armed"],
                },
            )
        elif event.get("type") == "log":
            async_dispatcher_send(
                self._hass,
                log_signal(self._zones.config_entry.entry_id),
                event["event"],
            )

    @callback
    def _async_refresh(self) -> None:
        """Read the full state again (runs in the event loop)."""
        if self._stop_event.is_set():
            return
        for coordinator in (self._partitions, self._zones):
            coordinator.config_entry.async_create_background_task(
                self._hass, coordinator.async_refresh(), f"{coordinator.name} resync"
            )

    def _sync(self) -> None:
        """Take over the server's current event index and state.

        The server counts from zero again after a restart, so an index from
        before must not be reused: it would wait until the count catches up.
        """
        self._client.get_events(index=0, timeout=0)
        self._hass.loop.call_soon_threadsafe(self._async_refresh)

    def _listen(self) -> None:
        """Forward events until stopped or the server stops answering properly."""
        while not self._stop_event.is_set():
            started = time.monotonic()
            events = self._client.get_events(timeout=EVENTS_POLL_TIMEOUT)
            if events:
                self._hass.loop.call_soon_threadsafe(self._async_process_events, events)
            elif time.monotonic() - started < 1:
                # The client returns None for HTTP errors, too. Don't hammer the server.
                raise ValueError("no events and no waiting time")

    @override
    def run(self) -> None:
        """Run the watcher."""
        connected = True
        while not self._stop_event.is_set():
            try:
                self._sync()
                if not connected:
                    _LOGGER.info("Connection to the NX584 server restored")
                    connected = True
                self._listen()
            except CLIENT_ERRORS as err:
                if self._stop_event.is_set():
                    return
                if connected:
                    _LOGGER.error("Lost the NX584 event stream: %s", err)
                    connected = False
                    # Marks the entities unavailable if the server is really gone.
                    self._hass.loop.call_soon_threadsafe(self._async_refresh)
                self._stop_event.wait(RETRY_DELAY)
