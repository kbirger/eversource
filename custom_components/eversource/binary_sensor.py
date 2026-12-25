"""The stale sensor of the Eversource integration."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import EversourceConfigEntry
from .entity import EversourceEntity

PARALLEL_UPDATES = 0

STALE = BinarySensorEntityDescription(
    key="stale",
    translation_key="stale",
    device_class=BinarySensorDeviceClass.PROBLEM,
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EversourceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the stale sensor of one entry."""
    async_add_entities([EversourceStaleSensor(entry.runtime_data, STALE)])


class EversourceStaleSensor(EversourceEntity, BinarySensorEntity):
    """On if the sensors show old data."""

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.stale
