"""Hemglass: a successful search may have no scheduled visits."""
from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta, timezone
import logging
from zoneinfo import ZoneInfo

from aiohttp import ClientError
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

DOMAIN = "hemglass"
PLATFORMS = [Platform.SENSOR]
_LOGGER = logging.getLogger(__name__)
SWEDEN = ZoneInfo("Europe/Stockholm")
BASE = "https://hg-be-iceman-prod-cmb0g2c9g6fqadgs.swedencentral-01.azurewebsites.net/api/tracker/"
NORMAL = timedelta(minutes=5)
NO_VISITS = timedelta(hours=6)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Load an existing entry even during a seasonal break."""
    coordinator = HemglassCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _get(session, path, **params):
    async with session.get(BASE + path, params=params, timeout=12) as response:
        response.raise_for_status()
        payload = await response.json()
    if not isinstance(payload, dict) or payload.get("statusCode", 200) != 200:
        raise ValueError("Invalid response status")
    if "data" not in payload:
        raise ValueError("Missing data field")
    return payload["data"]


async def _optional(session, path, **params):
    """Missing sales, ETA or tracking data must not hide a valid visit."""
    try:
        return await _get(session, path, **params)
    except (ClientError, TimeoutError, ValueError):
        return None


def _visit_date(stop, today):
    raw = stop.get("nextDate")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if not isinstance(raw, str):
        raise ValueError("Unexpected date type")
    dt = datetime.fromisoformat(raw.strip())
    day = dt.astimezone(SWEDEN).date() if dt.tzinfo else dt.date()
    return day if day >= today else None


async def get_nearest_stop(session, latitude, longitude):
    radius = 10 * 0.008999
    stops = await _get(
        session, "getNearestStops", minLong=longitude-radius,
        minLat=latitude-radius, maxLong=longitude+radius,
        maxLat=latitude+radius, limit=1
    )
    if not isinstance(stops, list):
        raise ValueError("Unexpected stop list")
    if not stops:
        return None, None
    stop = stops[0]
    if not isinstance(stop, dict) or stop.get("stopId") in (None, ""):
        raise ValueError("Invalid stop")
    return stop, _visit_date(stop, datetime.now(SWEDEN).date())


def _local_clock(value):
    """Convert the tracker API's UTC clock to Swedish time."""
    if not isinstance(value, str) or not value:
        return None
    try:
        clock = time.fromisoformat(value)
    except ValueError:
        return None
    dt = datetime.combine(datetime.now(timezone.utc).date(), clock)
    return dt.replace(tzinfo=timezone.utc).astimezone(SWEDEN)


def _empty_truck():
    return {
        "truckIsActiveToday": False, "truckLocationUpdated": "",
        "truckLatitude": "", "truckLongitude": "", "truckIsOffTrack": "",
    }


async def _truck(session, route_id):
    values = _empty_truck()
    live = await _optional(session, f"liverouteinfo/{route_id}")
    points = live.get("indices") if isinstance(live, dict) else None
    if not isinstance(points, list) or not points or not isinstance(points[0], dict):
        return values
    point = points[0]
    values["truckIsActiveToday"] = True
    values["truckIsOffTrack"] = live.get("isOffTrack", "")
    stamp = _local_clock(point.get("time"))
    if stamp:
        values["truckLocationUpdated"] = stamp.strftime("%H:%M:%S")
    try:
        index = int(point.get("index")) - 1
    except (ValueError, TypeError, OverflowError):
        return values
    if index < 0:
        return values
    forecast = await _optional(session, f"routeforecast/{route_id}")
    if isinstance(forecast, list) and index < len(forecast):
        coords = forecast[index]
        if isinstance(coords, str) and "," in coords:
            values["truckLatitude"], values["truckLongitude"] = coords.split(",")[:2]
    return values


async def _details(session, stop):
    stop_id, route_id = stop["stopId"], stop.get("routeId")
    if route_id not in (None, ""):
        sales, eta, truck = await asyncio.gather(
            _optional(session, "getSalesInfoByStop", stopId=stop_id),
            _optional(session, "stopsEta", stopId=stop_id, routeId=route_id),
            _truck(session, route_id),
        )
    else:
        sales = await _optional(session, "getSalesInfoByStop", stopId=stop_id)
        eta, truck = None, _empty_truck()
    if not isinstance(sales, dict):
        sales = {}
    return {
        "latitude": stop.get("latitude"), "longitude": stop.get("longitude"),
        "streetAddress": str(sales.get("streetAddress") or "").capitalize(),
        "city": str(sales.get("city") or "").capitalize(),
        "time": stop.get("nextTime") or "", "ETA": _local_clock(eta) or "",
        "salesman": sales.get("salesmanName") or "",
        "depot": str(sales.get("depotName") or "").capitalize(),
        "email": sales.get("depotEmail") or "", "comment": sales.get("comment") or "",
        "canceled": sales.get("cancelled", False),
        "canceledMessage": sales.get("cancelledMessage") or "",
        "routeID": route_id, **truck,
    }


class HemglassCoordinator(DataUpdateCoordinator):
    """Share one schedule and one truck lookup between both sensors."""

    def __init__(self, hass, entry):
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry,
                         update_interval=NORMAL)
        self.session = async_get_clientsession(hass)
        self.lat = float(entry.data["latitude"])
        self.lon = float(entry.data["longitude"])

    async def _async_update_data(self):
        try:
            stop, day = await get_nearest_stop(self.session, self.lat, self.lon)
        except (ClientError, TimeoutError, ValueError) as err:
            self.update_interval = NORMAL
            raise UpdateFailed("Could not retrieve the Hemglass schedule") from err

        if day is None:
            self.update_interval = NO_VISITS
            return {"date": None, "attributes": _empty_truck()}

        self.update_interval = NORMAL
        return {"date": day.isoformat(), "attributes": await _details(self.session, stop)}
