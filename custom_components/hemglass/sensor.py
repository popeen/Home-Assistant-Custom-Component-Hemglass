"""Hemglass visit date and truck sensors."""
from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import DOMAIN

UNSCHEDULED = "Ej planerat"


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Keep the original visit ID, including on startup without a route."""
    coordinator = config_entry.runtime_data
    name = config_entry.data["name"]
    async_add_entities([HemglassSensor(coordinator, name)])

    # Reuse an existing truck even if the API currently supplies no route ID.
    # Older installations may have multiple obsolete truck IDs.
    registry = er.async_get(hass)
    previous = [
        item for item in er.async_entries_for_config_entry(registry, config_entry.entry_id)
        if item.platform == DOMAIN and item.unique_id.startswith(f"{DOMAIN}_")
        and item.unique_id.endswith("_truck")
    ]
    truck_added = False

    @callback
    def add_truck_if_known():
        nonlocal truck_added
        if truck_added or not coordinator.last_update_success:
            return
        route = coordinator.data["attributes"].get("routeID")
        if route not in (None, ""):
            uid = f"{DOMAIN}_{route}_truck"
            if len(previous) == 1:
                uid = previous[0].unique_id
        elif len(previous) == 1:
            uid = previous[0].unique_id
        else:
            # Do not invent a hemglass_None_truck entity.
            return
        truck_added = True
        async_add_entities([HemglassTruckSensor(coordinator, name + " Truck", uid)])

    add_truck_if_known()
    if not truck_added:
        config_entry.async_on_unload(coordinator.async_add_listener(add_truck_if_known))


class HemglassSensor(CoordinatorEntity):
    """Expose the planned date as YYYY-MM-DD or a human-readable state."""

    _attr_icon = "mdi:calendar"

    def __init__(self, coordinator, name):
        super().__init__(coordinator)
        self._attr_name = name
        self._attr_unique_id = f"{DOMAIN}_{name}_{coordinator.lat}_{coordinator.lon}"

    @property
    def state(self):
        return self.coordinator.data["date"] or UNSCHEDULED

    @property
    def extra_state_attributes(self):
        if not self.available:
            return {}
        return self.coordinator.data["attributes"]


class HemglassTruckSensor(CoordinatorEntity):
    """Track the original truck entity as routes change."""

    _attr_icon = "mdi:calendar"

    def __init__(self, coordinator, name, unique_id):
        super().__init__(coordinator)
        self._attr_name = name
        self._attr_unique_id = unique_id

    @property
    def state(self):
        return self.coordinator.data["attributes"]["truckIsActiveToday"]

    @property
    def extra_state_attributes(self):
        if not self.available:
            return {}
        attrs = self.coordinator.data["attributes"]
        return {
            "latitude": attrs["truckLatitude"], "longitude": attrs["truckLongitude"],
            "truckIsActiveToday": attrs["truckIsActiveToday"],
            "truckLocationUpdated": attrs["truckLocationUpdated"],
            "truckIsOffTrack": attrs["truckIsOffTrack"], "routeID": attrs.get("routeID"),
        }
