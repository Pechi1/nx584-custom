"""Support for NX584 alarm control panels."""

from typing import Any, override

from nx584 import client
import probatio

from homeassistant.components.alarm_control_panel import (
    PLATFORM_SCHEMA as ALARM_CONTROL_PANEL_PLATFORM_SCHEMA,
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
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
    CONF_PARTITIONS,
    DEFAULT_HOST,
    DEFAULT_NAME,
    DEFAULT_PORT,
)
from .coordinator import NX584Coordinator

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
    """Set up an alarm panel for each partition, also for those reported later."""
    coordinator = entry.runtime_data.partitions
    selected: list[int] = entry.options.get(CONF_PARTITIONS, [])
    known: set[int] = set()

    @callback
    def _async_add_new_partitions() -> None:
        new = [
            number
            for number in sorted(coordinator.data)
            if number not in known and (not selected or number in selected)
        ]
        known.update(new)
        if new:
            async_add_entities(
                NX584Alarm(
                    coordinator,
                    f"{entry.title} Partition {number}",
                    entry.runtime_data.client,
                    entry.entry_id,
                    number,
                )
                for number in new
            )

    _async_add_new_partitions()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_partitions))


class NX584Alarm(CoordinatorEntity[NX584Coordinator], AlarmControlPanelEntity):
    """Representation of a partition of a NX584-based alarm panel."""

    _attr_code_format = CodeFormat.NUMBER
    _attr_supported_features = (
        AlarmControlPanelEntityFeature.ARM_HOME
        | AlarmControlPanelEntityFeature.ARM_AWAY
    )
    _attr_code_arm_required = False

    def __init__(
        self,
        coordinator: NX584Coordinator,
        name: str,
        alarm_client: client.Client,
        entry_id: str,
        partition: int,
    ) -> None:
        """Init the nx584 alarm panel."""
        super().__init__(coordinator)
        self._attr_name = name
        self._partition = partition
        self._partition_mask = 1 << (partition - 1)
        self._attr_unique_id = (
            f"{entry_id}_alarm" if partition == 1 else f"{entry_id}_alarm_{partition}"
        )
        self._alarm = alarm_client

    @property
    def _partition_data(self) -> dict[str, Any]:
        """Return the current data of this partition."""
        return self.coordinator.data.get(self._partition, {})

    @property
    def _condition_flags(self) -> list[str]:
        """Return the condition flags of this partition."""
        return self._partition_data.get("condition_flags", [])

    @property
    @override
    def available(self) -> bool:
        """Return if the server reports this partition."""
        return super().available and self._partition in self.coordinator.data

    @property
    @override
    def alarm_state(self) -> AlarmControlPanelState | None:
        """Return the state of the partition."""
        flags = self._condition_flags
        if "Siren on" in flags or "Steady siren on" in flags:
            return AlarmControlPanelState.TRIGGERED
        if not self._partition_data.get("armed"):
            return AlarmControlPanelState.DISARMED
        # An alarm of a zone type that is programmed to sound only the keypad: the
        # CS575 sets no siren flag for it.
        if "Alarm memory" in flags and "Pulsing buzzer" in flags:
            return AlarmControlPanelState.TRIGGERED
        if "Entry" in flags:
            return AlarmControlPanelState.PENDING
        if "Exit 1" in flags or "Exit 2" in flags:
            return AlarmControlPanelState.ARMING
        if "Entryguard (stay mode)" in flags:
            return AlarmControlPanelState.ARMED_HOME
        return AlarmControlPanelState.ARMED_AWAY

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return partition-specific state attributes."""
        return {
            "partition": self._partition,
            "ready_to_arm": "Ready to arm" in self._condition_flags,
            "last_user": self._partition_data.get("last_user"),
            "condition_flags": self._condition_flags,
        }

    @override
    async def async_alarm_disarm(self, code: str | None = None) -> None:
        """Send disarm command."""
        await self.hass.async_add_executor_job(
            lambda: self._alarm.disarm(code, partition=self._partition_mask)
        )

    @override
    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        """Send arm home command."""
        await self.hass.async_add_executor_job(
            lambda: self._alarm.arm("stay", partition=self._partition_mask)
        )

    @override
    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        """Send arm away command."""
        await self.hass.async_add_executor_job(
            lambda: self._alarm.arm("exit", partition=self._partition_mask)
        )

    def alarm_bypass(self, zone: int) -> None:
        """Send bypass command."""
        self._alarm.set_bypass(zone, True)

    def alarm_unbypass(self, zone: int) -> None:
        """Send bypass command."""
        self._alarm.set_bypass(zone, False)
