"""Sensoren: Ampel, Kategorien, Hinweis, offene Meldungen, Tipps, Version."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ZuhauseConfigEntry
from .const import STATES
from .coordinator import ZuhauseCoordinator, ZuhauseData, report_summary, timestamp
from .entity import ZuhauseEntity

PARALLEL_UPDATES = 0

# Längere Texte stehen vollständig im Attribut „text“.
MAX_STATE_LENGTH = 255


def _status(value: Any) -> str:
    return value if value in STATES else "unbekannt"


def _tip_counts(data: ZuhauseData) -> tuple[int, int] | None:
    if data.tips is None:
        return None
    helped = sum(int(t.get("geholfen") or 0) for t in data.tips)
    not_helped = sum(int(t.get("nicht_geholfen") or 0) for t in data.tips)
    return helped, not_helped


def _tip_attributes(data: ZuhauseData) -> dict[str, Any]:
    return {
        "categories": {
            t.get("kategorie_name") or t.get("kategorie"): {
                "helped": int(t.get("geholfen") or 0),
                "not_helped": int(t.get("nicht_geholfen") or 0),
            }
            for t in data.tips or []
        }
    }


def _notice_text(data: ZuhauseData) -> str | None:
    notice = data.notice
    return None if notice is None else str(notice["text"])[:MAX_STATE_LENGTH]


def notice_attributes(data: ZuhauseData) -> dict[str, Any]:
    notice = data.notice
    if notice is None:
        return {}
    set_at = timestamp(notice.get("gesetzt"))
    until = timestamp(notice.get("bis"))
    return {
        "text": notice.get("text"),
        "set_by": notice.get("von"),
        "automatic": notice.get("quelle") == "auto",
        "set_at": set_at.isoformat() if set_at else None,
        "until": until.isoformat() if until else None,
    }


@dataclass(frozen=True, kw_only=True)
class ZuhauseSensorDescription(SensorEntityDescription):
    value_fn: Callable[[ZuhauseData], str | int | datetime | None]
    attributes_fn: Callable[[ZuhauseData], dict[str, Any]] | None = None
    available_fn: Callable[[ZuhauseData], bool] = lambda data: True


SENSORS: tuple[ZuhauseSensorDescription, ...] = (
    ZuhauseSensorDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=STATES,
        value_fn=lambda data: _status(data.status.get("gesamt")),
    ),
    ZuhauseSensorDescription(
        key="notice",
        translation_key="notice",
        value_fn=_notice_text,
        attributes_fn=notice_attributes,
    ),
    ZuhauseSensorDescription(
        key="open_reports",
        translation_key="open_reports",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: len(data.open_reports),
        attributes_fn=lambda data: {
            "reports": [report_summary(data.open_reports[i]) for i in sorted(data.open_reports)]
        },
    ),
    ZuhauseSensorDescription(
        key="tips_helped",
        translation_key="tips_helped",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda data: (_tip_counts(data) or (None, None))[0],
        attributes_fn=_tip_attributes,
        available_fn=lambda data: data.tips is not None,
    ),
    ZuhauseSensorDescription(
        key="tips_not_helped",
        translation_key="tips_not_helped",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda data: (_tip_counts(data) or (None, None))[1],
        available_fn=lambda data: data.tips is not None,
    ),
    ZuhauseSensorDescription(
        key="version",
        translation_key="version",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.version,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ZuhauseConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(ZuhauseSensor(coordinator, entry, d) for d in SENSORS)

    known: set[str] = set()

    @callback
    def add_categories() -> None:
        new = [cid for cid in coordinator.data.categories if cid not in known]
        known.update(new)
        if new:
            async_add_entities(CategorySensor(coordinator, entry, cid) for cid in new)

    add_categories()
    entry.async_on_unload(coordinator.async_add_listener(add_categories))


class ZuhauseSensor(ZuhauseEntity, SensorEntity):
    entity_description: ZuhauseSensorDescription

    def __init__(
        self,
        coordinator: ZuhauseCoordinator,
        entry: ZuhauseConfigEntry,
        description: ZuhauseSensorDescription,
    ) -> None:
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return super().available and self.entity_description.available_fn(self.coordinator.data)

    @property
    def native_value(self) -> str | int | datetime | None:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data)


class CategorySensor(ZuhauseEntity, SensorEntity):
    """Ampel einer Kategorie; der Name kommt aus der Konfiguration der Haus-API."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATES
    _attr_translation_key = "category"

    def __init__(
        self, coordinator: ZuhauseCoordinator, entry: ZuhauseConfigEntry, category_id: str
    ) -> None:
        super().__init__(coordinator, entry, f"category_{category_id}")
        self.category_id = category_id
        self._attr_name = coordinator.data.categories[category_id].get("name") or category_id

    @property
    def _category(self) -> dict[str, Any] | None:
        return self.coordinator.data.categories.get(self.category_id)

    @property
    def available(self) -> bool:
        # Aus der Konfiguration entfernte Kategorien werden unavailable, nicht gelöscht.
        return super().available and self._category is not None

    @property
    def native_value(self) -> str | None:
        category = self._category
        return None if category is None else _status(category.get("status"))

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        category = self._category
        if category is None:
            return None
        return {"category_id": self.category_id, "text": category.get("text") or ""}
