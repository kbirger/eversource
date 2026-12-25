"""The base of all Eversource entities."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import EversourceCoordinator


class EversourceEntity(CoordinatorEntity[EversourceCoordinator]):
    """An entity on the device of one account."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: EversourceCoordinator, description: EntityDescription) -> None:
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
