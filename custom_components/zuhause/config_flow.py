"""Config- und Options-Flow: Anmeldung mit einem Kopplungscode aus der App."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .api import (
    ZuhauseClient,
    ZuhauseCodeError,
    ZuhauseConnectionError,
    ZuhauseError,
    ZuhauseTooManyAttemptsError,
    normalize_url,
    pair,
)
from .const import (
    CONF_CODE,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    NAME,
    ROLE_INTEGRATION,
)

_LOGGER = logging.getLogger(__name__)

_URL = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))
_CODE = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))

# Hassfest verbietet URLs in Übersetzungen – das Beispiel kommt als Platzhalter.
PLACEHOLDERS = {"example_url": "https://zuhause.example.com"}


def _schema(defaults: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_URL, default=defaults.get(CONF_URL, "")): _URL,
            vol.Required(CONF_CODE): _CODE,
            vol.Required(CONF_VERIFY_SSL, default=defaults.get(CONF_VERIFY_SSL, True)): (
                BooleanSelector()
            ),
        }
    )


async def connect(
    hass: HomeAssistant, url: str, code: str, verify_ssl: bool
) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """Code einlösen und Rolle prüfen. Liefert (Eintragsdaten, Fehler)."""
    session = async_get_clientsession(hass, verify_ssl=verify_ssl)
    try:
        tokens = await pair(session, url, code, verify_ssl)
        client = ZuhauseClient(
            session,
            url,
            tokens.refresh_token,
            verify_ssl=verify_ssl,
            access_token=tokens.access_token,
            expires_in=tokens.expires_in,
        )
        me = await client.me()
        if me.get("rolle") != ROLE_INTEGRATION:
            # Code für ein Gerät statt für Home Assistant: Sitzung gleich wieder beenden.
            await client.logout()
            return None, {"base": "wrong_role"}
    except ZuhauseTooManyAttemptsError:
        return None, {"base": "too_many_attempts"}
    except ZuhauseCodeError:
        return None, {CONF_CODE: "invalid_code"}
    except ZuhauseConnectionError:
        return None, {"base": "cannot_connect"}
    except ZuhauseError:
        return None, {"base": "invalid_response"}
    except Exception:
        _LOGGER.exception("Unerwarteter Fehler beim Koppeln")
        return None, {"base": "unknown"}
    return {
        CONF_URL: normalize_url(url),
        CONF_VERIFY_SSL: verify_ssl,
        CONF_REFRESH_TOKEN: client.refresh_token,
    }, {}


async def logout_old(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Die bisherige Sitzung beenden, damit in der App keine Leiche stehen bleibt."""
    verify_ssl = entry.data.get(CONF_VERIFY_SSL, True)
    client = ZuhauseClient(
        async_get_clientsession(hass, verify_ssl=verify_ssl),
        entry.data[CONF_URL],
        entry.data[CONF_REFRESH_TOKEN],
        verify_ssl=verify_ssl,
    )
    try:
        await client.logout()
    except ZuhauseError:
        _LOGGER.debug("Alte Sitzung ließ sich nicht abmelden", exc_info=True)


class ZuhauseConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            url = normalize_url(user_input[CONF_URL])
            await self.async_set_unique_id(url)
            self._abort_if_unique_id_configured()
            data, errors = await connect(
                self.hass, url, user_input[CONF_CODE], user_input[CONF_VERIFY_SSL]
            )
            if data is not None:
                return self.async_create_entry(title=NAME, data=data)
        return self.async_show_form(
            step_id="user",
            data_schema=_schema(user_input or {}),
            errors=errors,
            description_placeholders=PLACEHOLDERS,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await connect(
                self.hass,
                entry.data[CONF_URL],
                user_input[CONF_CODE],
                entry.data.get(CONF_VERIFY_SSL, True),
            )
            if data is not None:
                await logout_old(self.hass, entry)
                return self.async_update_reload_and_abort(entry, data_updates=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_CODE): _CODE}),
            description_placeholders={"url": entry.data[CONF_URL]},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            url = normalize_url(user_input[CONF_URL])
            await self.async_set_unique_id(url)
            self._abort_if_unique_id_mismatch(reason="different_instance")
            data, errors = await connect(
                self.hass, url, user_input[CONF_CODE], user_input[CONF_VERIFY_SSL]
            )
            if data is not None:
                await logout_old(self.hass, entry)
                return self.async_update_reload_and_abort(entry, data_updates=data)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_schema(user_input or dict(entry.data)),
            errors=errors,
            description_placeholders=PLACEHOLDERS,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ZuhauseOptionsFlow:
        return ZuhauseOptionsFlow()


class ZuhauseOptionsFlow(OptionsFlowWithReload):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL])}
            )
        current = self.config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=current): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL,
                            max=MAX_SCAN_INTERVAL,
                            step=5,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    )
                }
            ),
        )
