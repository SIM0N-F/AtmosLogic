"""Sensor platform for AtmosLogic."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import AIRING_ADVICE, DOMAIN, HOME_MODES, LAUNDRY_RECOMMENDATIONS
from .coordinator import AtmosLogicCoordinator
from .rooms import AtmosLogicRoomConfig

MAIN_SENSOR_DESCRIPTIONS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="home",
        translation_key="home",
        device_class=SensorDeviceClass.ENUM,
        options=list(HOME_MODES),
        icon="mdi:home-analytics",
    ),
    SensorEntityDescription(
        key="laundry",
        translation_key="laundry",
        icon="mdi:tshirt-crew-outline",
        device_class=SensorDeviceClass.ENUM,
        options=list(LAUNDRY_RECOMMENDATIONS),
    ),
    SensorEntityDescription(
        key="airing",
        translation_key="airing",
        icon="mdi:air-filter",
        device_class=SensorDeviceClass.ENUM,
        options=list(AIRING_ADVICE),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: object,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the AtmosLogic sensors."""

    coordinator: AtmosLogicCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        AtmosLogicMainSensor(coordinator, description)
        for description in MAIN_SENSOR_DESCRIPTIONS
    )
    async_add_entities(
        AtmosLogicRoomSensor(coordinator, room)
        for room in coordinator.config.room_configs
    )


class AtmosLogicMainSensor(CoordinatorEntity[AtmosLogicCoordinator], SensorEntity):
    """Main AtmosLogic sensor for the house, the laundry or the airing."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: AtmosLogicCoordinator,
        description: SensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{description.key}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.config_entry.entry_id)},
            "name": "AtmosLogic",
            "manufacturer": "AtmosLogic",
        }

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data is not None

    @property
    def native_value(self):  # type: ignore[override]
        data = self.coordinator.data
        if data is None:
            return None

        if self.entity_description.key == "home":
            return data.home_mode
        if self.entity_description.key == "laundry":
            return data.laundry_recommendation
        if self.entity_description.key == "airing":
            return self.coordinator.airing_summary()["advice"]
        return None

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        if self.entity_description.key == "home":
            return self.coordinator.home_summary()
        if self.entity_description.key == "laundry":
            return self.coordinator.laundry_summary()
        if self.entity_description.key == "airing":
            return self.coordinator.airing_summary()
        return None


class AtmosLogicRoomSensor(CoordinatorEntity[AtmosLogicCoordinator], SensorEntity):
    """Per-room AtmosLogic sensor."""

    _attr_has_entity_name = True
    _attr_translation_key = "room"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(HOME_MODES)

    def __init__(
        self,
        coordinator: AtmosLogicCoordinator,
        room: AtmosLogicRoomConfig,
    ) -> None:
        super().__init__(coordinator)
        self._room = room
        self._attr_name = room.name
        self._attr_icon = "mdi:thermometer"
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{room.key}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.config_entry.entry_id)},
            "name": "AtmosLogic",
            "manufacturer": "AtmosLogic",
        }

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.room_recommendations.get(self._room.key) is not None

    @property
    def native_value(self):  # type: ignore[override]
        recommendation = self.coordinator.room_recommendations.get(self._room.key)
        if recommendation is None:
            return None
        return recommendation.home_mode

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        return self.coordinator.room_summary(self._room.key)
