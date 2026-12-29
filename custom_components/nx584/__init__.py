"""Support for NX584 alarm control panels."""

import asyncio
from dataclasses import dataclass
from functools import partial
from typing import Any

from nx584 import client as nx584_client
from yarl import URL

from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import DOMAIN as HOMEASSISTANT_DOMAIN, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, issue_registry as ir
from homeassistant.helpers.typing import ConfigType
from homeassistant.util.hass_dict import HassKey

from . import hot_reload
from .const import DEFAULT_NAME, DOMAIN, REQUEST_TIMEOUT
from .coordinator import (
    CLIENT_ERRORS,
    PARTITION_SCAN_INTERVAL,
    ZONE_SCAN_INTERVAL,
    NX584Coordinator,
    NX584SystemCoordinator,
    NX584Watcher,
    fetch_zones,
)
from .services import async_setup_services

CONFIG_SCHEMA = cv.platform_only_config_schema(DOMAIN)

PLATFORMS = [
    Platform.ALARM_CONTROL_PANEL,
    Platform.BINARY_SENSOR,
    Platform.EVENT,
    Platform.SENSOR,
]

DATA_IMPORT_LOCK: HassKey[asyncio.Lock] = HassKey(f"{DOMAIN}_import_lock")


@dataclass
class NX584Data:
    """Runtime data of an NX584 config entry."""

    client: nx584_client.Client
    partitions: NX584Coordinator
    zones: NX584Coordinator
    system: NX584SystemCoordinator
    version: str


type NX584ConfigEntry = ConfigEntry[NX584Data]


def server_url(host: str, port: int) -> str:
    """Return the URL of the NX584 server."""
    return str(URL.build(scheme="http", host=host, port=port))


def create_client(host: str, port: int) -> nx584_client.Client:
    """Create a client for the NX584 server."""
    return nx584_client.Client(server_url(host, port), timeout=REQUEST_TIMEOUT)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the NX584 component."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: NX584ConfigEntry) -> None:
    """Set up NX584 from a config entry."""
    hot_reload.async_register(hass)
    client = create_client(entry.data[CONF_HOST], entry.data[CONF_PORT])
    try:
        version = await hass.async_add_executor_job(client.get_version)
    except CLIENT_ERRORS as err:
        raise ConfigEntryNotReady(
            f"Unable to connect to the NX584 server at {entry.data[CONF_HOST]}"
        ) from err

    partitions = NX584Coordinator(
        hass, entry, "partitions", client.list_partitions, PARTITION_SCAN_INTERVAL
    )
    zones = NX584Coordinator(
        hass, entry, "zones", partial(fetch_zones, client), ZONE_SCAN_INTERVAL
    )
    system = NX584SystemCoordinator(
        hass,
        entry,
        server_url(entry.data[CONF_HOST], entry.data[CONF_PORT]),
        REQUEST_TIMEOUT,
    )
    # Before the platforms are set up, so that a failure retries the whole entry.
    await partitions.async_config_entry_first_refresh()
    await zones.async_config_entry_first_refresh()
    await system.async_config_entry_first_refresh()

    entry.runtime_data = NX584Data(client, partitions, zones, system, version)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Its own client: the event requests stay open for up to a minute.
    watcher = NX584Watcher(
        hass,
        create_client(entry.data[CONF_HOST], entry.data[CONF_PORT]),
        partitions,
        zones,
    )
    entry.async_on_unload(watcher.stop)
    watcher.start()
    await hot_reload.async_setup_entry_done(hass)


async def async_unload_entry(hass: HomeAssistant, entry: NX584ConfigEntry) -> None:
    """Unload a config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
    hot_reload.unload_entry_done(hass, entry)


async def async_import_yaml(hass: HomeAssistant, import_data: dict[str, Any]) -> None:
    """Import a YAML platform into the config entry of its server."""
    # The alarm and binary sensor platforms of one server import one at a time,
    # so the second one merges into the entry the first one created.
    async with hass.data.setdefault(DATA_IMPORT_LOCK, asyncio.Lock()):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_IMPORT},
            data=import_data,
        )

    if (
        result["type"] is FlowResultType.ABORT
        and result["reason"] != "already_configured"
    ):
        ir.async_create_issue(
            hass,
            DOMAIN,
            f"deprecated_yaml_import_issue_{result['reason']}",
            breaks_in_ha_version="2027.5.0",
            is_fixable=False,
            issue_domain=DOMAIN,
            severity=ir.IssueSeverity.WARNING,
            translation_key=f"deprecated_yaml_import_issue_{result['reason']}",
            translation_placeholders={
                "domain": DOMAIN,
                "integration_title": DEFAULT_NAME,
            },
        )
        return

    ir.async_create_issue(
        hass,
        HOMEASSISTANT_DOMAIN,
        f"deprecated_yaml_{DOMAIN}",
        breaks_in_ha_version="2027.5.0",
        is_fixable=False,
        issue_domain=DOMAIN,
        severity=ir.IssueSeverity.WARNING,
        translation_key="deprecated_yaml",
        translation_placeholders={
            "domain": DOMAIN,
            "integration_title": DEFAULT_NAME,
        },
    )
