"""Diagnose-Download. Namen und Texte der Familie bleiben draußen."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant

from . import ZuhauseConfigEntry
from .const import CONF_REFRESH_TOKEN

TO_REDACT = {CONF_REFRESH_TOKEN, CONF_URL, "text", "von", "name", "benutzer"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ZuhauseConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data.coordinator
    data = coordinator.data
    result: dict[str, Any] = {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "last_update_success": coordinator.last_update_success,
    }
    if data is None:
        return result
    status = data.status
    result.update(
        {
            "fetched_at": data.fetched_at.isoformat(),
            "version": data.version,
            "status": {
                "gesamt": status.get("gesamt"),
                "quelle_erreichbar": status.get("quelle_erreichbar"),
                "kategorien": {cid: k.get("status") for cid, k in data.categories.items()},
                "hinweis_aktiv": data.notice is not None,
                "hinweis_quelle": (data.notice or {}).get("quelle"),
            },
            "open_reports": [
                {"id": r.get("id"), "kategorie": r.get("kategorie"), "erstellt": r.get("erstellt")}
                for r in data.open_reports.values()
            ],
            "tips": data.tips,
        }
    )
    return result
