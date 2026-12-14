"""Einrichtung mit Kopplungscode, neu koppeln, ändern, Optionen."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType

from custom_components.zuhause.const import DOMAIN

from .conftest import URL

EINGABE = {"url": "zuhause.example.com/", "code": "abc-234", "verify_ssl": True}


async def test_koppeln(hass, api):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(result["flow_id"], EINGABE)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Läuft’s?"
    # Das Token aus der Kopplung; die Einrichtung danach erneuert es schon wieder.
    assert result["data"] == {"url": URL, "verify_ssl": True, "refresh_token": "erneuerung-1"}
    assert result["result"].unique_id == URL
    await hass.async_block_till_done()


async def test_falscher_code(hass, api):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**EINGABE, "code": "ZZZ-999"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"code": "invalid_code"}


async def test_gesperrt(hass, api):
    api.too_many = True
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], EINGABE)
    assert result["errors"] == {"base": "too_many_attempts"}


async def test_geraete_code_wird_abgelehnt_und_abgemeldet(hass, api):
    api.rolle = "familie"
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], EINGABE)
    assert result["errors"] == {"base": "wrong_role"}
    assert api.logouts == [f"Bearer {api.refresh}"]


async def test_nicht_erreichbar(hass, api):
    api.down = True
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], EINGABE)
    assert result["errors"] == {"base": "cannot_connect"}


async def test_schon_eingerichtet(hass, api, entry):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], EINGABE)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_neu_koppeln(hass, api, loaded):
    alt = loaded.data["refresh_token"]
    result = await loaded.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "XYZ"})
    assert result["errors"] == {"code": "invalid_code"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "abc234"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert f"Bearer {alt}" in api.logouts
    await hass.async_block_till_done()
    assert loaded.data["refresh_token"] == api.refresh


async def test_adresse_aendern_andere_instanz(hass, api, loaded):
    result = await loaded.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**EINGABE, "url": "https://anderes.example.com"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "different_instance"


async def test_optionen(hass, api, loaded):
    result = await hass.config_entries.options.async_init(loaded.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"scan_interval": 60})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert loaded.options == {"scan_interval": 60}
    assert loaded.runtime_data.coordinator.update_interval.total_seconds() == 60
