"""Binärsensoren: Störung, Hinweis aktiv, Monitoring erreichbar."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ZuhauseConfigEntry
from .coordinator import ZuhauseCoordinator, ZuhauseData
from .entity import ZuhauseEntity
from .sensor import notice_attributes

PARALLEL_UPDATES = 0


def _problem_attributes(data: ZuhauseData) -> dict[str, Any]:
    return {
        "affected": [
            k.get("name") or cid
            for cid, k in data.categories.items()
            if k.get("status") in ("gelb", "rot")
        ]
    }


@dataclass(frozen=True, kw_only=True)
class ZuhauseBinarySensorDescription(BinarySensorEntityDescription):
    is_on_fn: Callable[[ZuhauseData], bool]
    attributes_fn: Callable[[ZuhauseData], dict[str, Any]] | None = None


BINARY_SENSORS: tuple[ZuhauseBinarySensorDescription, ...] = (
    ZuhauseBinarySensorDescription(
        key="problem",
        translation_key="problem",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=lambda data: data.status.get("gesamt") in ("gelb", "rot"),
        attributes_fn=_problem_attributes,
    ),
    ZuhauseBinarySensorDescription(
        key="notice_active",
        translation_key="notice_active",
        is_on_fn=lambda data: data.notice is not None,
        attributes_fn=notice_attributes,
    ),
    ZuhauseBinarySensorDescription(
        key="monitoring",
        translation_key="monitoring",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        is_on_fn=lambda data: bool(data.status.get("quelle_erreichbar")),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ZuhauseConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(ZuhauseBinarySensor(coordinator, entry, d) for d in BINARY_SENSORS)


class ZuhauseBinarySensor(ZuhauseEntity, BinarySensorEntity):
    entity_description: ZuhauseBinarySensorDescription

    def __init__(
        self,
        coordinator: ZuhauseCoordinator,
        entry: ZuhauseConfigEntry,
        description: ZuhauseBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        return self.entity_description.is_on_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data)
