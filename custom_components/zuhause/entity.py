"""Basis-Entität: alles hängt an einem Dienst-Gerät „Läuft’s?“."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME
from .coordinator import ZuhauseCoordinator
from .stable_id import StableEntityIdMixin

if TYPE_CHECKING:
    from . import ZuhauseConfigEntry


class ZuhauseEntity(StableEntityIdMixin, CoordinatorEntity[ZuhauseCoordinator]):
    _attr_has_entity_name = True

    def __init__(
        self, coordinator: ZuhauseCoordinator, entry: ZuhauseConfigEntry, key: str
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._id_prefix = DOMAIN
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer=NAME,
            model="Haus-API",
            sw_version=coordinator.data.version if coordinator.data else None,
            entry_type=DeviceEntryType.SERVICE,
        )
