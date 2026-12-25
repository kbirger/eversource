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
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import EversourceConfigEntry, EversourceData
from .entity import EversourceEntity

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
    EversourceSensorDescription(
        key="last_bill_amount",
        translation_key="last_bill_amount",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="USD",
        suggested_display_precision=2,
        value_fn=lambda d: float(d.history.latest.charge) if d.history.latest else None,
    ),
    # The usage data has the meter read date, not the date of the bill itself.
    EversourceSensorDescription(
        key="last_bill_date",
        translation_key="last_bill_date",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda d: d.history.latest.end if d.history.latest else None,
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


class EversourceSensor(EversourceEntity, SensorEntity):
    """One value of the coordinator."""

    entity_description: EversourceSensorDescription

    @property
    def native_value(self) -> float | date | None:
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"stale": self.coordinator.stale}
