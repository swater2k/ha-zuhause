"""Asynchroner Client für die Haus-API von Läuft’s?.

Die Integration meldet sich mit einem Kopplungscode an und bekommt dafür ein
Zugriffs-Token (15 Minuten) und ein Erneuerungs-Token ohne Ablauf. Das
Erneuerungs-Token rotiert bei jeder Erneuerung; das neue muss sofort
gespeichert werden, weil die Haus-API die Sitzung beendet, sobald ein schon
verbrauchtes Token noch einmal auftaucht.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import aiohttp

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=20)
# Zugriffs-Token kurz vor Ablauf erneuern, nicht erst nach einer 401.
TOKEN_MARGIN = 60


class ZuhauseError(Exception):
    """Basisfehler."""


class ZuhauseConnectionError(ZuhauseError):
    """Haus-API nicht erreichbar oder Antwort unbrauchbar."""


class ZuhauseAuthError(ZuhauseError):
    """Sitzung beendet oder Erneuerungs-Token ungültig – neu koppeln."""


class ZuhausePermissionError(ZuhauseError):
    """Angemeldet, aber die Rolle darf das nicht (HTTP 403)."""


class ZuhauseNotFoundError(ZuhauseError):
    """Objekt oder Endpunkt existiert nicht (HTTP 404)."""


class ZuhauseRequestError(ZuhauseError):
    """Die Haus-API lehnt die Anfrage ab (HTTP 4xx/5xx)."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class ZuhauseCodeError(ZuhauseError):
    """Kopplungscode falsch oder abgelaufen."""


class ZuhauseTooManyAttemptsError(ZuhauseError):
    """Kopplung nach zu vielen Fehlversuchen gesperrt."""


@dataclass(slots=True)
class Tokens:
    access_token: str
    refresh_token: str
    expires_in: int


def normalize_url(url: str) -> str:
    """``zuhause.example.com/`` → ``https://zuhause.example.com``."""
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


async def _detail(resp: aiohttp.ClientResponse) -> str:
    try:
        data = await resp.json(content_type=None)
    except (aiohttp.ContentTypeError, ValueError):
        return resp.reason or ""
    if isinstance(data, dict) and isinstance(data.get("detail"), str):
        return data["detail"]
    return resp.reason or ""


async def pair(
    session: aiohttp.ClientSession, url: str, code: str, verify_ssl: bool = True
) -> Tokens:
    """Löst einen Kopplungscode ein."""
    try:
        async with session.post(
            f"{normalize_url(url)}/api/v1/kopplung",
            json={"code": code.strip()},
            ssl=None if verify_ssl else False,
            timeout=REQUEST_TIMEOUT,
        ) as resp:
            if resp.status == 429:
                raise ZuhauseTooManyAttemptsError(await _detail(resp))
            if resp.status in (400, 422):
                raise ZuhauseCodeError(await _detail(resp))
            if resp.status != 200:
                raise ZuhauseConnectionError(f"HTTP {resp.status}")
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise ZuhauseConnectionError(str(err)) from err
    except ValueError as err:
        raise ZuhauseConnectionError("Antwort ist kein JSON") from err
    return _tokens(data)


def _tokens(data: Any) -> Tokens:
    try:
        return Tokens(
            access_token=str(data["access_token"]),
            refresh_token=str(data["refresh_token"]),
            expires_in=int(data.get("expires_in", 900)),
        )
    except (KeyError, TypeError, ValueError) as err:
        raise ZuhauseConnectionError("Antwort enthält keine Tokens") from err


class ZuhauseClient:
    """Dünne Hülle um die Endpunkte, die die Integration braucht."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        refresh_token: str,
        on_refresh_token: Callable[[str], None] | None = None,
        verify_ssl: bool = True,
        access_token: str | None = None,
        expires_in: int = 0,
    ) -> None:
        self._session = session
        self.url = normalize_url(url)
        self._refresh_token = refresh_token
        self._on_refresh_token = on_refresh_token
        self._ssl = None if verify_ssl else False
        self._access_token = access_token
        self._expires_at = time.monotonic() + expires_in if access_token else 0.0
        self._lock = asyncio.Lock()

    @property
    def refresh_token(self) -> str:
        return self._refresh_token

    async def _refresh(self, abgelehnt: str | None = None) -> None:
        """Holt ein neues Zugriffs-Token; nur einer gleichzeitig.

        ``abgelehnt``: das Token, das gerade mit 401 abgewiesen wurde. Hat ein
        anderer Aufruf inzwischen schon erneuert, wird nicht noch einmal erneuert.
        """
        async with self._lock:
            if abgelehnt is not None and self._access_token != abgelehnt:
                return
            if abgelehnt is None and self._token_valid():
                return
            try:
                async with self._session.post(
                    f"{self.url}/auth/token",
                    data={"grant_type": "refresh_token", "refresh_token": self._refresh_token},
                    ssl=self._ssl,
                    timeout=REQUEST_TIMEOUT,
                ) as resp:
                    if resp.status in (400, 401):
                        self._access_token = None
                        raise ZuhauseAuthError("Erneuerungs-Token abgelehnt")
                    if resp.status != 200:
                        raise ZuhauseConnectionError(f"Erneuerung: HTTP {resp.status}")
                    tokens = _tokens(await resp.json(content_type=None))
            except (aiohttp.ClientError, TimeoutError) as err:
                raise ZuhauseConnectionError(str(err)) from err
            except ValueError as err:
                raise ZuhauseConnectionError("Antwort ist kein JSON") from err
            self._access_token = tokens.access_token
            self._expires_at = time.monotonic() + tokens.expires_in
            self._refresh_token = tokens.refresh_token
            if self._on_refresh_token is not None:
                self._on_refresh_token(tokens.refresh_token)

    def _token_valid(self) -> bool:
        return self._access_token is not None and time.monotonic() < self._expires_at - TOKEN_MARGIN

    async def _request(
        self,
        method: str,
        path: str,
        payload: Any | None = None,
        params: dict[str, str] | None = None,
    ) -> Any:
        if not self._token_valid():
            await self._refresh()
        for versuch in range(2):
            token = self._access_token
            try:
                async with self._session.request(
                    method,
                    f"{self.url}{path}",
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                    json=payload,
                    params=params,
                    ssl=self._ssl,
                    timeout=REQUEST_TIMEOUT,
                ) as resp:
                    if resp.status == 401:
                        if versuch == 0:
                            await self._refresh(abgelehnt=token)
                            continue
                        raise ZuhauseAuthError("Zugriffs-Token abgelehnt")
                    if resp.status == 403:
                        raise ZuhausePermissionError(await _detail(resp))
                    if resp.status == 404:
                        raise ZuhauseNotFoundError(await _detail(resp))
                    if resp.status >= 400:
                        raise ZuhauseRequestError(resp.status, await _detail(resp))
                    if resp.status == 204:
                        return None
                    return await resp.json(content_type=None)
            except (aiohttp.ClientError, TimeoutError) as err:
                raise ZuhauseConnectionError(str(err)) from err
            except ValueError as err:
                raise ZuhauseConnectionError("Antwort ist kein JSON") from err
        raise ZuhauseAuthError("Zugriffs-Token abgelehnt")  # pragma: no cover

    # --- Lesen ----------------------------------------------------------

    async def health(self) -> dict[str, Any]:
        """Lebenszeichen mit Version, ohne Anmeldung."""
        try:
            async with self._session.get(
                f"{self.url}/healthz", ssl=self._ssl, timeout=REQUEST_TIMEOUT
            ) as resp:
                if resp.status != 200:
                    raise ZuhauseConnectionError(f"healthz: HTTP {resp.status}")
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ZuhauseConnectionError(str(err)) from err
        except ValueError as err:
            raise ZuhauseConnectionError("Antwort ist kein JSON") from err

    async def me(self) -> dict[str, Any]:
        return await self._request("GET", "/api/v1/me")

    async def status(self) -> dict[str, Any]:
        return await self._request("GET", "/api/v1/status")

    async def open_reports(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/api/v1/admin/meldungen", params={"status": "offen"})

    async def tips(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/api/v1/admin/tipps")

    # --- Schreiben ------------------------------------------------------

    async def set_notice(self, text: str, hours: int | None) -> dict[str, Any]:
        return await self._request(
            "PUT", "/api/v1/admin/hinweis", {"text": text, "gueltig_stunden": hours}
        )

    async def clear_notice(self) -> None:
        await self._request("DELETE", "/api/v1/admin/hinweis")

    async def set_report_status(
        self, report_id: int, status: str, note: str | None = None
    ) -> dict[str, Any]:
        return await self._request(
            "PATCH", f"/api/v1/admin/meldungen/{report_id}", {"status": status, "notiz": note}
        )

    async def logout(self) -> None:
        """Beendet die Sitzung; sie verschwindet dann aus „Geräte (Admin)“."""
        try:
            async with self._session.post(
                f"{self.url}/auth/logout",
                headers={"Authorization": f"Bearer {self._refresh_token}"},
                ssl=self._ssl,
                timeout=REQUEST_TIMEOUT,
            ):
                pass
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ZuhauseConnectionError(str(err)) from err
