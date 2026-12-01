from datetime import timedelta
import logging
import aiohttp

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_USERNAME,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

_LOGGER = logging.getLogger(__name__)
SCAN_INTERVAL = timedelta(seconds=60)

SENSORS = [
    ("tempAmbient_C", "Umgebungstemperatur"),
    ("tempIgbtHb_C", "Wechselrichter IGBT Temperatur"),
    ("modTemp1_C", "Batteriemodul Temperatur min"),
    ("modTemp2_C", "Batteriemodul Temperatur max"),
]


def find_key_recursive(obj, target_key):
    """Sucht einen Schlüssel egal auf welcher Ebene im JSON."""
    if isinstance(obj, dict):
        if target_key in obj:
            return obj[target_key]
        for value in obj.values():
            result = find_key_recursive(value, target_key)
            if result is not None:
                return result
    elif isinstance(obj, list):
        for item in obj:
            result = find_key_recursive(item, target_key)
            if result is not None:
                return result
    return None


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    host = entry.data[CONF_HOST]
    username = entry.data[CONF_USERNAME]
    password = entry.data[CONF_PASSWORD]

    async def async_update_data():
        login_url = f"http://{host}/cgi/login"
        data_url = f"http://{host}/cgi/data"
        payload = {"username": username, "password": password}

        jar = aiohttp.CookieJar(unsafe=True)
        timeout = aiohttp.ClientTimeout(total=10)

        try:
            async with aiohttp.ClientSession(cookie_jar=jar, timeout=timeout) as session:
                # 1. Login (Standard Form-Data)
                async with session.post(login_url, data=payload) as resp:
                    login_text = await resp.text()
                    _LOGGER.warning("VARTA Login Status: %s | Cookies: %s", resp.status, len(jar))

                # 2. Daten abrufen
                async with session.get(data_url) as resp:
                    resp.raise_for_status()
                    data = await resp.json(content_type=None)

            # Werte rekursiv suchen (egal wie tief sie verschachtelt sind)
            result = {
                "tempAmbient_C": find_key_recursive(data, "tempAmbient_C"),
                "tempIgbtHb_C": find_key_recursive(data, "tempIgbtHb_C"),
                "modTemp1_C": find_key_recursive(data, "modTemp1_C"),
                "modTemp2_C": find_key_recursive(data, "modTemp2_C"),
            }

            # Falls noch immer None, erste Ebene des JSONs ins Log schreiben
            if result["modTemp1_C"] is None:
                _LOGGER.warning(
                    "VARTA JSON ohne Temperaturen empfangen. Hauptschlüssel: %s | Auszug: %s",
                    list(data.keys()) if isinstance(data, dict) else type(data),
                    str(data)[:300],
                )

            return result

        except Exception as err:
            raise UpdateFailed(f"Fehler beim Abrufen der VARTA-Daten: {err}") from err

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name="VARTA Pulse Temperaturen",
        update_method=async_update_data,
        update_interval=SCAN_INTERVAL,
    )

    await coordinator.async_config_entry_first_refresh()

    entities = [
        VartaTempSensor(coordinator, entry, key, name)
        for key, name in SENSORS
    ]
    async_add_entities(entities)


class VartaTempSensor(CoordinatorEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator, entry, key, name):
        super().__init__(coordinator)
        self._key = key
        self._attr_name = f"VARTA {name}"
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = {
            "identifiers": {("varta_temps", entry.entry_id)},
            "name": f"VARTA Pulse ({entry.data[CONF_HOST]})",
            "manufacturer": "VARTA",
            "model": "pulse neo",
        }

    @property
    def native_value(self):
        if self.coordinator.data:
            return self.coordinator.data.get(self._key)
        return None
