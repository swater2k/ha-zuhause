"""Client für die Haus-API von Läuft’s?.

Ein Kopplungscode liefert ein Zugriffs-Token (15 Minuten) und ein Erneuerungs-Token ohne Ablauf.
Bei jeder Erneuerung gibt es ein neues Erneuerungs-Token. Die Integration muss es sofort
speichern. Die Haus-API beendet die Sitzung, wenn sie ein altes Token noch einmal erhält.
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
# Sekunden vor dem Ablauf, in denen der Client das Zugriffs-Token erneuert.
TOKEN_MARGIN = 60


class ZuhauseError(Exception):
    pass


class ZuhauseConnectionError(ZuhauseError):
    pass


class ZuhauseAuthError(ZuhauseError):
    """Die Sitzung ist beendet oder das Token ist ungültig. Eine neue Kopplung ist nötig."""


class ZuhausePermissionError(ZuhauseError):
    """Die Rolle hat dieses Recht nicht (HTTP 403)."""


class ZuhauseNotFoundError(ZuhauseError):
    pass


class ZuhauseRequestError(ZuhauseError):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class ZuhauseCodeError(ZuhauseError):
    pass


class ZuhauseTooManyAttemptsError(ZuhauseError):
    pass


@dataclass(slots=True)
class Tokens:
    access_token: str
    refresh_token: str
    expires_in: int


def normalize_url(url: str) -> str:
    """``zuhause.example.com/`` → ``https://zuhause.example.com``"""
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
        raise ZuhauseConnectionError("Die Antwort ist kein JSON") from err
    return _tokens(data)


def _tokens(data: Any) -> Tokens:
    try:
        return Tokens(
            access_token=str(data["access_token"]),
            refresh_token=str(data["refresh_token"]),
            expires_in=int(data.get("expires_in", 900)),
        )
    except (KeyError, TypeError, ValueError) as err:
        raise ZuhauseConnectionError("Die Antwort enthält keine Tokens") from err


class ZuhauseClient:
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
        """``abgelehnt`` ist das Token, das die Haus-API mit 401 abgelehnt hat. Wenn ein anderer
        Aufruf das Token schon erneuert hat, erneuert diese Funktion es nicht noch einmal.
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
                        raise ZuhauseAuthError("Die Haus-API akzeptiert das "
                                               "Erneuerungs-Token nicht")
                    if resp.status != 200:
                        raise ZuhauseConnectionError(f"Erneuerung: HTTP {resp.status}")
                    tokens = _tokens(await resp.json(content_type=None))
            except (aiohttp.ClientError, TimeoutError) as err:
                raise ZuhauseConnectionError(str(err)) from err
            except ValueError as err:
                raise ZuhauseConnectionError("Die Antwort ist kein JSON") from err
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
                        raise ZuhauseAuthError("Die Haus-API akzeptiert das Zugriffs-Token "
                                               "nicht")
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
                raise ZuhauseConnectionError("Die Antwort ist kein JSON") from err
        raise ZuhauseAuthError("Das Zugriffs-Token ist nicht gültig")  # pragma: no cover

    async def health(self) -> dict[str, Any]:
        """Braucht keine Anmeldung."""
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
            raise ZuhauseConnectionError("Die Antwort ist kein JSON") from err

    async def me(self) -> dict[str, Any]:
        return await self._request("GET", "/api/v1/me")

    async def status(self) -> dict[str, Any]:
        return await self._request("GET", "/api/v1/status")

    async def open_reports(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/api/v1/admin/meldungen", params={"status": "offen"})

    async def tips(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/api/v1/admin/tipps")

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
