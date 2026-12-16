"""Hemglass.""" 
from __future__ import annotations

from aiohttp import ClientError

from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

DOMAIN = "hemglass"

PLATFORMS: list[str] = ["sensor"]

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    session = async_get_clientsession(hass)

    try:
        stopData = await get_nearest_stop(
            session, entry.data["latitude"], entry.data["longitude"]
        )
    except (ClientError, TimeoutError, ValueError):
        raise ConfigEntryNotReady("Could not retrieve Hemglass stops") from None

    if stopData is None:
        raise ConfigEntryNotReady("Hemglass returned no nearby stops")
    routeId = stopData['routeId']

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = [
        entry.data["latitude"],
        entry.data["longitude"],
        entry.data["name"],
        routeId
    ]
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def get_nearest_stop(session, latitude, longitude):
    """Return the nearest stop, or None for a successful empty search."""
    searchRange = 10 * 0.008999
    minLat = float(latitude) - searchRange
    maxLat = float(latitude) + searchRange
    minLong = float(longitude) - searchRange
    maxLong = float(longitude) + searchRange

    url = "https://hg-be-iceman-prod-cmb0g2c9g6fqadgs.swedencentral-01.azurewebsites.net/api/tracker/getNearestStops?minLong=" + str(minLong) + "&minLat=" + str(minLat) + "&maxLong=" + str(maxLong) + "&maxLat=" + str(maxLat) + "&limit=1"
    async with session.get(url, timeout=15) as resp:
        resp.raise_for_status()
        payload = await resp.json()

    if not isinstance(payload, dict) or payload.get("statusCode", 200) != 200:
        raise ValueError("Invalid Hemglass response")
    stops = payload.get("data")
    if not isinstance(stops, list):
        raise ValueError("Invalid Hemglass stop list")
    if not stops:
        return None

    stop = stops[0]
    required = ("stopId", "routeId", "latitude", "longitude")
    if not isinstance(stop, dict) or any(stop.get(k) in (None, "") for k in required):
        raise ValueError("Incomplete Hemglass stop")
    if not isinstance(stop.get("nextDate"), str) or not stop["nextDate"].strip():
        raise ValueError("Missing Hemglass visit date")
    return stop
