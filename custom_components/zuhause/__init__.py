"""Läuft’s?-Integration für Home Assistant: die Familien-Ampel aus der Haus-API."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_URL, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import ZuhauseClient, ZuhauseError
from .const import CONF_REFRESH_TOKEN, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN
from .coordinator import ZuhauseCoordinator
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass(slots=True)
class ZuhauseRuntimeData:
    coordinator: ZuhauseCoordinator


type ZuhauseConfigEntry = ConfigEntry[ZuhauseRuntimeData]


def build_client(
    hass: HomeAssistant, entry: ZuhauseConfigEntry | None, data: dict[str, Any]
) -> ZuhauseClient:
    """Client zu den gespeicherten Daten; neue Erneuerungs-Tokens werden sofort gespeichert."""
    verify_ssl = data.get(CONF_VERIFY_SSL, True)

    @callback
    def store(token: str) -> None:
        if entry is not None:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_REFRESH_TOKEN: token}
            )

    return ZuhauseClient(
        async_get_clientsession(hass, verify_ssl=verify_ssl),
        data[CONF_URL],
        data[CONF_REFRESH_TOKEN],
        on_refresh_token=store,
        verify_ssl=verify_ssl,
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ZuhauseConfigEntry) -> bool:
    client = build_client(hass, entry, dict(entry.data))
    coordinator = ZuhauseCoordinator(
        hass, entry, client, entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    )
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = ZuhauseRuntimeData(coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ZuhauseConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ZuhauseConfigEntry) -> None:
    """Sitzung bei der Haus-API beenden, damit sie aus „Geräte (Admin)“ verschwindet."""
    try:
        await build_client(hass, None, dict(entry.data)).logout()
    except ZuhauseError as err:
        _LOGGER.warning(
            "Abmelden bei der Haus-API fehlgeschlagen (%s); die Sitzung kann in der App "
            "unter „Geräte (Admin)“ entfernt werden",
            err,
        )
