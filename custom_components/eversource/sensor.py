"""Sensors for the Eversource integration."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import EversourceConfigEntry, EversourceCoordinator, EversourceData

PARALLEL_UPDATES = 0

RATE_UNIT = "USD/kWh"


@dataclass(frozen=True, kw_only=True)
class EversourceSensorDescription(SensorEntityDescription):
    """A sensor and the way to read its value."""

    value_fn: Callable[[EversourceData], float | date | None]


def _rate(key: str, value_fn: Callable[[EversourceData], float]) -> EversourceSensorDescription:
    return EversourceSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=RATE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=5,
        value_fn=value_fn,
    )


# A float makes 0.2399000 and 0.2399 the same state.
SENSORS = (
    _rate("supply_rate", lambda d: float(d.summary.supply_rate)),
    _rate("delivery_rate", lambda d: float(d.summary.delivery_rate)),
    _rate("total_rate", lambda d: float(d.summary.total_rate)),
    EversourceSensorDescription(
        key="delivery_rates_end",
        translation_key="delivery_rates_end",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda d: d.summary.effective_to,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EversourceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of one entry."""
    coordinator = entry.runtime_data
    async_add_entities(EversourceSensor(coordinator, d) for d in SENSORS)


class EversourceSensor(CoordinatorEntity[EversourceCoordinator], SensorEntity):
    """One value of the coordinator."""

    entity_description: EversourceSensorDescription
    _attr_has_entity_name = True

    def __init__(
        self, coordinator: EversourceCoordinator, description: EversourceSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        account = coordinator.account_number
        self._attr_unique_id = f"{account}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(account))},
            entry_type=DeviceEntryType.SERVICE,
            manufacturer="Eversource",
            name=f"Eversource {account}",
        )

    @property
    def available(self) -> bool:
        """Keep the last value after a failed update."""
        return self.coordinator.data is not None

    @property
    def native_value(self) -> float | date | None:
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.state_class is None or self.coordinator.data is None:
            return None
        stale = self.coordinator.data.summary.stale or not self.coordinator.last_update_success
        return {"stale": stale}
