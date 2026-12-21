"""Support for NX584 alarm control panels."""

from datetime import timedelta
import logging
from typing import Any, override

from nx584 import client
import probatio
import requests

from homeassistant.components.alarm_control_panel import (
    PLATFORM_SCHEMA as ALARM_CONTROL_PANEL_PLATFORM_SCHEMA,
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import PlatformNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_platform import (
    AddConfigEntryEntitiesCallback,
    AddEntitiesCallback,
)
from homeassistant.helpers.typing import ConfigType, DiscoveryInfoType
from homeassistant.helpers.event import async_call_later

from . import NX584ConfigEntry, async_import_yaml
from .const import DEFAULT_HOST, DEFAULT_NAME, DEFAULT_PORT

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(seconds=10)

PLATFORM_SCHEMA = ALARM_CONTROL_PANEL_PLATFORM_SCHEMA.extend(
    {
        probatio.Optional(CONF_HOST, default=DEFAULT_HOST): cv.string,
        probatio.Optional(CONF_NAME, default=DEFAULT_NAME): cv.string,
        probatio.Optional(CONF_PORT, default=DEFAULT_PORT): probatio.Port(),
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
            CONF_NAME: config[CONF_NAME],
        },
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NX584ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up NX584 alarm panels for all reported partitions."""
    alarm_client = entry.runtime_data.client
    try:
        partitions = await hass.async_add_executor_job(alarm_client.list_partitions)
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as ex:
        raise PlatformNotReady(f"Unable to connect to NX584: {ex}") from ex

    entities = []
    for part in partitions:
        part_num = int(part["number"])
        part_name = f"{entry.title} Partition {part_num}"
        entities.append(
            NX584Alarm(part_name, alarm_client, entry.entry_id, part_num)
        )

    async_add_entities(entities)


class NX584Alarm(AlarmControlPanelEntity):
    """Representation of a NX584-based alarm panel."""

    _attr_code_format = CodeFormat.NUMBER
    _attr_supported_features = (
        AlarmControlPanelEntityFeature.ARM_HOME
        | AlarmControlPanelEntityFeature.ARM_AWAY
    )
    _attr_code_arm_required = False

    def __init__(
        self,
        name: str,
        alarm_client: client.Client,
        entry_id: str,
        partition: int = 1,
    ) -> None:
        """Init the nx584 alarm panel."""
        self._attr_name = name
        self._partition = partition
        self._partition_mask = 1 << (partition - 1)
        self._attr_unique_id = (
            f"{entry_id}_alarm"
            if partition == 1
            else f"{entry_id}_alarm_{partition}"
        )
        self._alarm = alarm_client
        self._condition_flags: list[str] = []
        self._ready_to_arm: bool = False
        self._last_user: int | None = None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return partition-specific state attributes."""
        return {
            "partition": self._partition,
            "ready_to_arm": self._ready_to_arm,
            "last_user": self._last_user,
            "condition_flags": self._condition_flags,
        }

    def update(self) -> None:
        """Process new events from panel."""
        try:
            partitions = self._alarm.list_partitions()
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as ex:
            _LOGGER.error("Unable to connect to NX584: %s", ex)
            self._attr_available = False
            return

        part = next(
            (p for p in partitions if int(p["number"]) == self._partition),
            None,
        )
        if part is None:
            _LOGGER.error("NX584 reports no partition %s", self._partition)
            self._attr_available = False
            return

        self._attr_available = True
        self._condition_flags = list(part.get("condition_flags", []))
        self._ready_to_arm = "Ready to arm" in self._condition_flags
        self._last_user = part.get("last_user")
        stay_mode = "Entryguard (stay mode)" in self._condition_flags
        is_exiting = any(
            flag in self._condition_flags for flag in ("Exit 1", "Exit 2")
        )

        if not part["armed"]:
            self._attr_alarm_state = AlarmControlPanelState.DISARMED
        elif is_exiting:
            self._attr_alarm_state = AlarmControlPanelState.ARMING
        elif stay_mode:
            self._attr_alarm_state = AlarmControlPanelState.ARMED_HOME
        else:
            self._attr_alarm_state = AlarmControlPanelState.ARMED_AWAY

        if "Siren on" in self._condition_flags:
            self._attr_alarm_state = AlarmControlPanelState.TRIGGERED

    def _schedule_delayed_refresh(self, delay: float = 1.5) -> None:
        """Schedule a single non-blocking state refresh after the panel responds."""
        async_call_later(
            self.hass,
            delay,
            lambda _now: self.async_schedule_update_ha_state(force_refresh=True),
        )

    @callback
    def _async_delayed_refresh(self, _now: Any) -> None:
        """Refresh state from the event loop."""
        self.async_schedule_update_ha_state(force_refresh=True)

    @override
    async def async_alarm_disarm(self, code: str | None = None) -> None:
        """Send disarm command."""
        await self.hass.async_add_executor_job(
            lambda: self._alarm.disarm(code, partition=self._partition_mask)
        )
        async_call_later(self.hass, 1.5, self._async_delayed_refresh)

    @override
    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        """Send arm home command."""
        await self.hass.async_add_executor_job(
            lambda: self._alarm.arm("stay", partition=self._partition_mask)
        )
        async_call_later(self.hass, 1.5, self._async_delayed_refresh)

    @override
    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        """Send arm away command."""
        await self.hass.async_add_executor_job(
            lambda: self._alarm.arm("exit", partition=self._partition_mask)
        )
        async_call_later(self.hass, 1.5, self._async_delayed_refresh)

    def alarm_bypass(self, zone: int) -> None:
        """Send bypass command."""
        self._alarm.set_bypass(zone, True)

    def alarm_unbypass(self, zone: int) -> None:
        """Send bypass command."""
        self._alarm.set_bypass(zone, False)
