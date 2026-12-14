"""Pytest-Setup mit einer nachgebauten Haus-API."""

from __future__ import annotations

from http import HTTPStatus
from pathlib import Path
import re
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL as YURL

from custom_components.zuhause.const import DOMAIN

URL = "https://zuhause.example.com"
ENTRY_DATA = {"url": URL, "verify_ssl": True, "refresh_token": "erneuerung-0"}


def status_gruen() -> dict[str, Any]:
    return {
        "gesamt": "gruen",
        "quelle_erreichbar": True,
        "kategorien": [
            {"id": "filme", "name": "Filme und Serien", "icon": "movie", "status": "gruen", "text": "Filme laufen", "tipps": []},
            {"id": "musik", "name": "Musik", "icon": "music_note", "status": "gruen", "text": "Musik läuft", "tipps": []},
        ],
        "hinweis": None,
        "sonstiges_tipps": [],
    }


def meldung(mid: int, kategorie: str = "musik", text: str = "leise") -> dict[str, Any]:
    return {
        "id": mid, "benutzer": "ria", "name": "Ria", "kategorie": kategorie,
        "kategorie_name": "Musik" if kategorie == "musik" else kategorie, "text": text,
        "status": "offen", "erstellt": 1765450000, "diagnose": {"netz": "wlan"}, "schnappschuss": {},
    }


class FakeHausApi:
    """Zustand und Regeln der Haus-API, soweit die Integration sie braucht."""

    def __init__(self, aioclient_mock: AiohttpClientMocker) -> None:
        self.mock = aioclient_mock
        self.status = status_gruen()
        self.reports: list[dict[str, Any]] = []
        self.tips: list[dict[str, Any]] | None = [
            {"kategorie": "musik", "kategorie_name": "Musik", "geholfen": 3, "nicht_geholfen": 1},
            {"kategorie": "filme", "kategorie_name": "Filme und Serien", "geholfen": 1, "nicht_geholfen": 0},
        ]
        self.rolle = "integration"
        self.valid_codes = {"ABC234"}
        self.refresh = "erneuerung-0"
        self.access = "zugriff-0"
        self.counter = 0
        self.revoked = False
        self.logouts: list[str] = []
        self.too_many = False
        self.down = False
        self.calls: list[tuple[str, str, Any]] = []
        for method in ("get", "post", "put", "patch", "delete"):
            aioclient_mock.request(method, re.compile(r"https://zuhause\.example\.com/.*"), side_effect=self.handle)

    def _new_tokens(self) -> dict[str, Any]:
        self.counter += 1
        self.access = f"zugriff-{self.counter}"
        self.refresh = f"erneuerung-{self.counter}"
        return {"access_token": self.access, "refresh_token": self.refresh, "token_type": "Bearer", "expires_in": 900}

    @staticmethod
    def _antwort(method: str, url: YURL, status: int = 200, json: Any = None) -> AiohttpClientMockResponse:
        return AiohttpClientMockResponse(method, url, status=HTTPStatus(status), json=json)

    def invalidate_access(self) -> None:
        """Simuliert ein abgelaufenes Zugriffs-Token."""
        self.access = "abgelaufen"

    async def handle(self, method: str, url: YURL, data: Any) -> AiohttpClientMockResponse:
        method = method.upper()
        headers = self.mock.mock_calls[-1][3] or {}
        path = url.path
        self.calls.append((method, path, data))
        if self.down:
            return self._antwort(method, url, 502)

        if path == "/healthz":
            return self._antwort(method, url, json={"status": "ok", "version": "0.1.3"})
        if path == "/api/v1/kopplung":
            if self.too_many:
                return self._antwort(method, url, 429, {"detail": "gesperrt"})
            code = re.sub(r"[^A-Z0-9]", "", str((data or {}).get("code", "")).upper())
            if code not in self.valid_codes:
                return self._antwort(method, url, 400, {"detail": "ungültig"})
            self.valid_codes.discard(code)
            self.revoked = False
            return self._antwort(method, url, json=self._new_tokens())
        if path == "/auth/token":
            if self.revoked or (data or {}).get("refresh_token") != self.refresh:
                self.revoked = True
                return self._antwort(method, url, 400, {"detail": "invalid_grant"})
            return self._antwort(method, url, json=self._new_tokens())
        if path == "/auth/logout":
            self.logouts.append(headers.get("Authorization", ""))
            return self._antwort(method, url, 204)

        if self.revoked or headers.get("Authorization") != f"Bearer {self.access}":
            return self._antwort(method, url, 401, {"detail": "nicht angemeldet"})

        if path == "/api/v1/me":
            return self._antwort(method, url, json={"benutzer": "integration-1", "name": "Home Assistant", "rolle": self.rolle, "sitzung": "s1"})
        if path == "/api/v1/status":
            return self._antwort(method, url, json=self.status)
        if self.rolle != "integration":
            return self._antwort(method, url, 403, {"detail": "nur für Admins"})
        if path == "/api/v1/admin/meldungen" and method == "GET":
            return self._antwort(method, url, json=[r for r in self.reports if r["status"] == "offen"])
        if path == "/api/v1/admin/tipps":
            if self.tips is None:
                return self._antwort(method, url, 404, {"detail": "Not Found"})
            return self._antwort(method, url, json=self.tips)
        if path == "/api/v1/admin/hinweis":
            if method == "PUT":
                self.status["hinweis"] = {"text": data["text"], "von": "Home Assistant", "gesetzt": 1765450000,
                                          "bis": None if data.get("gueltig_stunden") is None else 1765450000 + 3600 * data["gueltig_stunden"],
                                          "quelle": "admin"}
                return self._antwort(method, url, json=self.status["hinweis"])
            self.status["hinweis"] = None
            return self._antwort(method, url, 204)
        if m := re.fullmatch(r"/api/v1/admin/meldungen/(\d+)", path):
            report = next((r for r in self.reports if r["id"] == int(m.group(1))), None)
            if report is None:
                return self._antwort(method, url, 404, {"detail": "Meldung nicht gefunden"})
            report["status"] = data["status"]
            report["notiz"] = data.get("notiz") or ""
            return self._antwort(method, url, json=report)
        return self._antwort(method, url, 404, {"detail": "Not Found"})


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def api(aioclient_mock: AiohttpClientMocker) -> FakeHausApi:
    return FakeHausApi(aioclient_mock)


@pytest.fixture
def entry(hass) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="Läuft’s?", data=dict(ENTRY_DATA), unique_id=URL)
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def loaded(hass, api, entry) -> MockConfigEntry:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
