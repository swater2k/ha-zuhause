"""Aktionen: Hinweis setzen und löschen, Meldungen erledigen oder wieder öffnen."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from .api import (
    ZuhauseAuthError,
    ZuhauseError,
    ZuhauseNotFoundError,
    ZuhausePermissionError,
    ZuhauseRequestError,
)
from .const import DOMAIN

if TYPE_CHECKING:
    from . import ZuhauseConfigEntry
    from .coordinator import ZuhauseCoordinator

ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_TEXT = "text"
ATTR_HOURS = "hours"
ATTR_REPORT_ID = "report_id"
ATTR_NOTE = "note"

SERVICE_SET_NOTICE = "set_notice"
SERVICE_CLEAR_NOTICE = "clear_notice"
SERVICE_RESOLVE_REPORT = "resolve_report"
SERVICE_REOPEN_REPORT = "reopen_report"

ENTRY_FIELD = {vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string}
SET_NOTICE_SCHEMA = vol.Schema(
    {
        **ENTRY_FIELD,
        vol.Required(ATTR_TEXT): vol.All(cv.string, vol.Strip, vol.Length(min=1, max=200)),
        vol.Optional(ATTR_HOURS): vol.All(vol.Coerce(int), vol.Range(min=1, max=168)),
    }
)
CLEAR_NOTICE_SCHEMA = vol.Schema(ENTRY_FIELD)
REPORT_SCHEMA = vol.Schema(
    {
        **ENTRY_FIELD,
        vol.Required(ATTR_REPORT_ID): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Optional(ATTR_NOTE): vol.All(cv.string, vol.Length(max=500)),
    }
)


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> ZuhauseCoordinator:
    """Der Eintrag aus dem Aufruf – oder der einzige, wenn es nur einen gibt."""
    entries: list[ZuhauseConfigEntry] = [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.state is ConfigEntryState.LOADED
    ]
    wanted = call.data.get(ATTR_CONFIG_ENTRY_ID)
    if wanted:
        entries = [e for e in entries if e.entry_id == wanted]
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    if len(entries) > 1:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="choose_entry")
    return entries[0].runtime_data.coordinator


async def _run(
    hass: HomeAssistant, call: ServiceCall, action: Callable[[Any], Awaitable[Any]]
) -> None:
    coordinator = _coordinator(hass, call)
    try:
        await action(coordinator.client)
    except ZuhauseNotFoundError as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="report_not_found",
            translation_placeholders={"report_id": str(call.data.get(ATTR_REPORT_ID))},
        ) from err
    except ZuhausePermissionError as err:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="forbidden") from err
    except ZuhauseAuthError as err:
        coordinator.config_entry.async_start_reauth(hass)
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="session_ended"
        ) from err
    except ZuhauseRequestError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="rejected",
            translation_placeholders={"error": err.detail or str(err.status)},
        ) from err
    except ZuhauseError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="update_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    # Sofort neu laden statt entprellt, damit die Änderung gleich sichtbar ist.
    await coordinator.async_refresh()


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    async def set_notice(call: ServiceCall) -> None:
        await _run(
            hass,
            call,
            lambda client: client.set_notice(call.data[ATTR_TEXT], call.data.get(ATTR_HOURS)),
        )

    async def clear_notice(call: ServiceCall) -> None:
        await _run(hass, call, lambda client: client.clear_notice())

    def report_status(status: str) -> Callable[[ServiceCall], Awaitable[None]]:
        async def handler(call: ServiceCall) -> None:
            await _run(
                hass,
                call,
                lambda client: client.set_report_status(
                    call.data[ATTR_REPORT_ID], status, call.data.get(ATTR_NOTE)
                ),
            )

        return handler

    hass.services.async_register(DOMAIN, SERVICE_SET_NOTICE, set_notice, SET_NOTICE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CLEAR_NOTICE, clear_notice, CLEAR_NOTICE_SCHEMA)
    hass.services.async_register(
        DOMAIN, SERVICE_RESOLVE_REPORT, report_status("erledigt"), REPORT_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_REOPEN_REPORT, report_status("offen"), REPORT_SCHEMA
    )
