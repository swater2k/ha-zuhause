"""Entitäten, Token-Erneuerung, Ereignisse, Aktionen, Entfernen."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.zuhause.const import DOMAIN, EVENT_REPORT_CREATED, EVENT_REPORT_RESOLVED
from custom_components.zuhause.diagnostics import async_get_config_entry_diagnostics

from .conftest import meldung


async def aktualisieren(hass, entry):
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_entitaeten(hass, api, loaded):
    assert hass.states.get("sensor.zuhause_status").state == "gruen"
    assert hass.states.get("sensor.zuhause_filme_und_serien").state == "gruen"
    assert hass.states.get("sensor.zuhause_filme_und_serien").attributes["text"] == "Filme laufen"
    assert hass.states.get("sensor.zuhause_musik").state == "gruen"
    assert hass.states.get("binary_sensor.zuhause_problem").state == "off"
    assert hass.states.get("binary_sensor.zuhause_monitoring").state == "on"
    assert hass.states.get("binary_sensor.zuhause_notice_active").state == "off"
    assert hass.states.get("sensor.zuhause_notice").state == "unknown"
    assert hass.states.get("sensor.zuhause_open_reports").state == "0"
    assert hass.states.get("sensor.zuhause_tips_helped").state == "4"
    assert hass.states.get("sensor.zuhause_tips_did_not_help").state == "1"
    assert hass.states.get("sensor.zuhause_tips_helped").attributes["categories"]["Musik"] == {"helped": 3, "not_helped": 1}
    assert hass.states.get("sensor.zuhause_house_api_version").state == "0.1.3"


async def test_stoerung_und_neue_kategorie(hass, api, loaded):
    api.status["gesamt"] = "rot"
    api.status["kategorien"][1]["status"] = "rot"
    api.status["kategorien"].append(
        {"id": "internet", "name": "Internet und WLAN", "icon": "wifi", "status": "gelb", "text": "langsam", "tipps": []}
    )
    await aktualisieren(hass, loaded)

    assert hass.states.get("sensor.zuhause_status").state == "rot"
    problem = hass.states.get("binary_sensor.zuhause_problem")
    assert problem.state == "on"
    assert problem.attributes["affected"] == ["Musik", "Internet und WLAN"]
    assert hass.states.get("sensor.zuhause_internet_und_wlan").state == "gelb"

    api.status["kategorien"].pop()
    await aktualisieren(hass, loaded)
    assert hass.states.get("sensor.zuhause_internet_und_wlan").state == "unavailable"


async def test_hinweis(hass, api, loaded):
    api.status["hinweis"] = {"text": "Filme gehen gerade nicht.", "von": "automatisch", "gesetzt": 1765450000, "bis": None, "quelle": "auto"}
    await aktualisieren(hass, loaded)
    assert hass.states.get("sensor.zuhause_notice").state == "Filme gehen gerade nicht."
    aktiv = hass.states.get("binary_sensor.zuhause_notice_active")
    assert aktiv.state == "on"
    assert aktiv.attributes["automatic"] is True
    assert aktiv.attributes["until"] is None


async def test_meldungen_und_ereignisse(hass, api, loaded):
    neu = async_capture_events(hass, EVENT_REPORT_CREATED)
    erledigt = async_capture_events(hass, EVENT_REPORT_RESOLVED)

    api.reports.append(meldung(7))
    await aktualisieren(hass, loaded)
    sensor = hass.states.get("sensor.zuhause_open_reports")
    assert sensor.state == "1"
    assert sensor.attributes["reports"][0]["reported_by"] == "Ria"
    assert "diagnose" not in sensor.attributes["reports"][0]
    assert [e.data["report_id"] for e in neu] == [7]
    assert neu[0].data["category_name"] == "Musik"

    api.reports[0]["status"] = "erledigt"
    await aktualisieren(hass, loaded)
    assert hass.states.get("sensor.zuhause_open_reports").state == "0"
    assert [e.data["report_id"] for e in erledigt] == [7]


async def test_keine_ereignisse_beim_start(hass, api, entry):
    api.reports.append(meldung(3))
    neu = async_capture_events(hass, EVENT_REPORT_CREATED)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert neu == []
    assert hass.states.get("sensor.zuhause_open_reports").state == "1"


async def test_neues_erneuerungs_token_wird_gespeichert(hass, api, loaded):
    erstes = loaded.data["refresh_token"]
    assert erstes == api.refresh != "erneuerung-0"

    api.invalidate_access()
    await aktualisieren(hass, loaded)
    assert loaded.runtime_data.coordinator.last_update_success
    assert loaded.data["refresh_token"] == api.refresh != erstes


async def test_beendete_sitzung_startet_neu_koppeln(hass, api, loaded):
    api.revoked = True
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_haus_api_weg(hass, api, loaded):
    api.down = True
    await aktualisieren(hass, loaded)
    assert hass.states.get("sensor.zuhause_status").state == "unavailable"


async def test_alte_haus_api_ohne_tipps(hass, api, entry):
    api.tips = None
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.zuhause_tips_helped").state == "unavailable"
    assert hass.states.get("sensor.zuhause_status").state == "gruen"


async def test_aktionen_hinweis(hass, api, loaded):
    await hass.services.async_call(DOMAIN, "set_notice", {"text": " Router startet neu ", "hours": 2}, blocking=True)
    await hass.async_block_till_done()
    assert ("PUT", "/api/v1/admin/hinweis", {"text": "Router startet neu", "gueltig_stunden": 2}) in api.calls
    assert hass.states.get("sensor.zuhause_notice").state == "Router startet neu"

    await hass.services.async_call(DOMAIN, "clear_notice", {}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.zuhause_notice_active").state == "off"


async def test_aktionen_meldung(hass, api, loaded):
    api.reports.append(meldung(5))
    await hass.services.async_call(DOMAIN, "resolve_report", {"report_id": 5, "note": "Echo neu gestartet"}, blocking=True)
    assert api.reports[0]["status"] == "erledigt"
    assert api.reports[0]["notiz"] == "Echo neu gestartet"

    await hass.services.async_call(DOMAIN, "reopen_report", {"report_id": 5}, blocking=True)
    assert api.reports[0]["status"] == "offen"

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "resolve_report", {"report_id": 99}, blocking=True)


async def test_aktion_ohne_recht(hass, api, loaded):
    api.rolle = "familie"
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "clear_notice", {}, blocking=True)


async def test_entfernen_meldet_ab(hass, api, loaded):
    token = loaded.data["refresh_token"]
    await hass.config_entries.async_remove(loaded.entry_id)
    await hass.async_block_till_done()
    assert api.logouts == [f"Bearer {token}"]


async def test_entladen(hass, api, loaded):
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert loaded.state is ConfigEntryState.NOT_LOADED


async def test_diagnose_ohne_namen(hass, api, loaded):
    api.reports.append(meldung(1, text="geheim"))
    await aktualisieren(hass, loaded)
    diag = await async_get_config_entry_diagnostics(hass, loaded)
    text = str(diag)
    assert "geheim" not in text and "Ria" not in text and api.refresh not in text
    assert diag["status"]["kategorien"] == {"filme": "gruen", "musik": "gruen"}
