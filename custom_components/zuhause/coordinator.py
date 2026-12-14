"""DataUpdateCoordinator für die Haus-API."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ZuhauseAuthError, ZuhauseClient, ZuhauseError, ZuhauseNotFoundError
from .const import DOMAIN, EVENT_REPORT_CREATED, EVENT_REPORT_RESOLVED

if TYPE_CHECKING:
    from . import ZuhauseConfigEntry

_LOGGER = logging.getLogger(__name__)


def timestamp(value: Any) -> datetime | None:
    """Die Haus-API liefert Unix-Sekunden."""
    if not isinstance(value, int | float) or isinstance(value, bool) or value <= 0:
        return None
    return datetime.fromtimestamp(value, UTC)


def report_summary(report: dict[str, Any]) -> dict[str, Any]:
    """Was von einer Meldung in Attributen und Ereignissen steht – ohne Diagnose."""
    created = timestamp(report.get("erstellt"))
    return {
        "report_id": report.get("id"),
        "category": report.get("kategorie"),
        "category_name": report.get("kategorie_name"),
        "reported_by": report.get("name"),
        "text": report.get("text") or "",
        "created": created.isoformat() if created else None,
    }


@dataclass(slots=True)
class ZuhauseData:
    status: dict[str, Any]
    open_reports: dict[int, dict[str, Any]]
    tips: list[dict[str, Any]] | None = None
    version: str | None = None
    fetched_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def categories(self) -> dict[str, dict[str, Any]]:
        return {
            k["id"]: k
            for k in self.status.get("kategorien") or []
            if isinstance(k, dict) and k.get("id")
        }

    @property
    def notice(self) -> dict[str, Any] | None:
        notice = self.status.get("hinweis")
        return notice if isinstance(notice, dict) and notice.get("text") else None


class ZuhauseCoordinator(DataUpdateCoordinator[ZuhauseData]):
    config_entry: ZuhauseConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ZuhauseConfigEntry,
        client: ZuhauseClient,
        scan_interval: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client

    async def _async_update_data(self) -> ZuhauseData:
        try:
            status = await self.client.status()
            reports = await self.client.open_reports()
            try:
                tips: list[dict[str, Any]] | None = await self.client.tips()
            except ZuhauseNotFoundError:
                tips = None  # Haus-API vor 0.1.1
            version = (await self.client.health()).get("version")
        except ZuhauseAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="session_ended"
            ) from err
        except ZuhauseError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        data = ZuhauseData(
            status=status,
            open_reports={
                r["id"]: r for r in reports if isinstance(r, dict) and isinstance(r.get("id"), int)
            },
            tips=tips,
            version=version if isinstance(version, str) else None,
        )
        self._fire_events(self.data, data)
        return data

    def _fire_events(self, old: ZuhauseData | None, new: ZuhauseData) -> None:
        """Neue und erledigte Meldungen als Ereignisse; beim Start nicht."""
        if old is None:
            return
        for report_id in new.open_reports.keys() - old.open_reports.keys():
            self.hass.bus.async_fire(
                EVENT_REPORT_CREATED, report_summary(new.open_reports[report_id])
            )
        for report_id in old.open_reports.keys() - new.open_reports.keys():
            self.hass.bus.async_fire(
                EVENT_REPORT_RESOLVED, report_summary(old.open_reports[report_id])
            )
