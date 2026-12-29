"""Config flow for the NX584 integration."""

import logging
from typing import Any, override

import probatio
import requests
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.helpers.typing import Undefined

from . import NX584ConfigEntry, create_client
from .const import (
    CONF_EXCLUDE_ZONES,
    CONF_PARTITIONS,
    CONF_ZONE_PARTITIONS,
    CONF_ZONE_TYPES,
    CONF_ZONES,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DOMAIN,
)
from .coordinator import fix_zone_name

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST, default=DEFAULT_HOST): str,
        probatio.Required(CONF_PORT, default=DEFAULT_PORT): probatio.Port(),
    }
)


class NX584ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for NX584."""

    VERSION = 1

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> NX584OptionsFlow:
        """Return the options flow."""
        return NX584OptionsFlow()

    def _async_entry_for_server(self, host: str, port: int) -> NX584ConfigEntry | None:
        """Return the entry of the server, if it is set up."""
        return next(
            (
                entry
                for entry in self._async_current_entries(include_ignore=False)
                if entry.data[CONF_HOST] == host and entry.data[CONF_PORT] == port
            ),
            None,
        )

    async def _async_validate(self, host: str, port: int) -> None:
        """Connect to the server; raise if it cannot be reached."""
        client = create_client(host, port)
        await self.hass.async_add_executor_job(client.list_zones)

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            host: str = user_input[CONF_HOST]
            port: int = user_input[CONF_PORT]
            self._async_abort_entries_match({CONF_HOST: host, CONF_PORT: port})

            try:
                await self._async_validate(host, port)
            except requests.exceptions.ConnectionError, requests.exceptions.Timeout:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"
            else:
                # Another flow may have set up the server during the validation.
                self._async_abort_entries_match({CONF_HOST: host, CONF_PORT: port})
                return self.async_create_entry(
                    title=f"{host}:{port}", data={CONF_HOST: host, CONF_PORT: port}
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_DATA_SCHEMA, user_input
            ),
            errors=errors,
        )

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """Import the YAML configuration of one platform."""
        host: str = import_data[CONF_HOST]
        port: int = import_data[CONF_PORT]
        # Only the alarm platform has a name; it names the entry and the alarm.
        name: str | None = import_data.get(CONF_NAME)
        options: dict[str, Any] = {}
        if CONF_EXCLUDE_ZONES in import_data:
            options[CONF_EXCLUDE_ZONES] = list(import_data[CONF_EXCLUDE_ZONES])
        if CONF_ZONE_TYPES in import_data:
            # Entry options are stored as JSON, so zone numbers become strings.
            options[CONF_ZONE_TYPES] = {
                str(zone): str(zone_type)
                for zone, zone_type in import_data[CONF_ZONE_TYPES].items()
            }

        if not self._async_entry_for_server(host, port):
            try:
                await self._async_validate(host, port)
            except requests.exceptions.ConnectionError, requests.exceptions.Timeout:
                return self.async_abort(reason="cannot_connect")
            except Exception:
                _LOGGER.exception("Unexpected exception")
                return self.async_abort(reason="unknown")

        # Checked after the validation, as a user flow may set up the server meanwhile.
        if entry := self._async_entry_for_server(host, port):
            # Each platform owns its keys; the other platform's keys are kept.
            return self.async_update_reload_and_abort(
                entry,
                title=name or Undefined,
                options={**entry.options, **options},
                reason="already_configured",
                reload_even_if_entry_is_unchanged=False,
            )

        return self.async_create_entry(
            title=name or f"{host}:{port}",
            data={CONF_HOST: host, CONF_PORT: port},
            options=options,
        )


def _multi_select(options: list[SelectOptionDict]) -> SelectSelector:
    """Return a list of check boxes."""
    return SelectSelector(
        SelectSelectorConfig(
            options=options, multiple=True, mode=SelectSelectorMode.LIST
        )
    )


class NX584OptionsFlow(OptionsFlowWithReload):
    """Choose the partitions and zones in use and assign them to each other."""

    def __init__(self) -> None:
        """Initialize the options flow."""
        self._partitions: list[int] = []
        self._used_zones: set[int] = set()

    def _zone_options(self, numbers: set[int]) -> list[SelectOptionDict]:
        """Return the zones as options."""
        zones = self.config_entry.runtime_data.zones.data
        return [
            SelectOptionDict(
                value=str(number),
                label=f"{number}: {fix_zone_name(zones[number]['name'])}",
            )
            for number in sorted(numbers & zones.keys())
        ]

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the partitions and zones."""
        entry = self.config_entry
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")

        if user_input is not None:
            self._partitions = sorted(int(n) for n in user_input[CONF_PARTITIONS])
            self._used_zones = {int(n) for n in user_input[CONF_ZONES]}
            return await self.async_step_assign()

        selected: list[int] = entry.options.get(CONF_PARTITIONS, [])
        available = self._available_partitions()
        zones = set(entry.runtime_data.zones.data)
        used = zones - set(entry.options.get(CONF_EXCLUDE_ZONES, []))
        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_PARTITIONS,
                        default=[str(number) for number in selected or available],
                    ): _multi_select(
                        [
                            SelectOptionDict(value=str(number), label=str(number))
                            for number in available
                        ]
                    ),
                    probatio.Required(
                        CONF_ZONES, default=[str(number) for number in sorted(used)]
                    ): _multi_select(self._zone_options(zones)),
                }
            ),
            last_step=False,
        )

    async def async_step_assign(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Assign the zones to the partitions; the server doesn't tell."""
        entry = self.config_entry
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")

        partitions = self._partitions or self._available_partitions()
        assigned: dict[str, list[int]] = entry.options.get(CONF_ZONE_PARTITIONS, {})

        if user_input is None:
            return self.async_show_form(
                step_id="assign",
                data_schema=probatio.Schema(
                    {
                        probatio.Required(
                            f"partition_{partition}",
                            default=[
                                str(zone)
                                for zone in sorted(self._used_zones)
                                if partition in assigned.get(str(zone), [])
                            ],
                        ): _multi_select(self._zone_options(self._used_zones))
                        for partition in partitions
                    }
                ),
                last_step=True,
            )

        # Zones and partitions that were not offered keep their assignment.
        new = {
            zone: [
                n
                for n in numbers
                if int(zone) not in self._used_zones or n not in partitions
            ]
            for zone, numbers in assigned.items()
        }
        for partition in partitions:
            for zone in user_input[f"partition_{partition}"]:
                new.setdefault(zone, []).append(partition)

        zones = entry.runtime_data.zones.data
        excluded = set(entry.options.get(CONF_EXCLUDE_ZONES, []))
        # Zones the server doesn't report at the moment stay as they are.
        excluded = (excluded - zones.keys()) | (zones.keys() - self._used_zones)
        if self._partitions:
            self._async_remove_entities(
                set(self._available_partitions()) - set(self._partitions)
            )
        self._async_update_zone_entities(excluded, self._used_zones)
        return self.async_create_entry(
            data={
                **entry.options,
                CONF_PARTITIONS: self._partitions,
                CONF_EXCLUDE_ZONES: sorted(excluded),
                CONF_ZONE_PARTITIONS: {
                    zone: sorted(numbers) for zone, numbers in new.items() if numbers
                },
            }
        )

    def _available_partitions(self) -> list[int]:
        """Return the partitions that the server reports or that are selected."""
        entry = self.config_entry
        return sorted(
            {
                *entry.runtime_data.partitions.data,
                *entry.options.get(CONF_PARTITIONS, []),
            }
        )

    @callback
    def _async_remove_entities(self, partitions: set[int]) -> None:
        """Remove the entities of partitions that are no longer selected."""
        entry_id = self.config_entry.entry_id
        unique_ids = {
            f"{entry_id}_partition_{number}_{key}"
            for number in partitions
            for key in ("ready", "open_zones", "problem_zones")
        }
        unique_ids |= {
            f"{entry_id}_alarm" if number == 1 else f"{entry_id}_alarm_{number}"
            for number in partitions
        }
        registry = er.async_get(self.hass)
        for entity in er.async_entries_for_config_entry(registry, entry_id):
            if entity.unique_id in unique_ids:
                registry.async_remove(entity.entity_id)

    @callback
    def _async_update_zone_entities(self, excluded: set[int], used: set[int]) -> None:
        """Disable the entities of excluded zones and enable those in use again.

        They are not removed, so a zone keeps its entity ID and settings. Entities
        that the user disabled stay disabled.
        """
        entry_id = self.config_entry.entry_id
        excluded_ids = {f"{entry_id}_{number}" for number in excluded}
        used_ids = {f"{entry_id}_{number}" for number in used}
        registry = er.async_get(self.hass)
        for entity in er.async_entries_for_config_entry(registry, entry_id):
            if entity.unique_id in excluded_ids and entity.disabled_by is None:
                registry.async_update_entity(
                    entity.entity_id,
                    disabled_by=er.RegistryEntryDisabler.INTEGRATION,
                )
            elif (
                entity.unique_id in used_ids
                and entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            ):
                registry.async_update_entity(entity.entity_id, disabled_by=None)
