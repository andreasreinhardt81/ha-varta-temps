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


def find_key_with_path(obj, target_key, path="data"):
    """Sucht den Wert rekursiv und merkt sich den genauen JSON-Pfad."""
    if isinstance(obj, dict):
        if target_key in obj:
            return obj[target_key], f'{path}["{target_key}"]'
        for k, v in obj.items():
            val, found_path = find_key_with_path(v, target_key, f'{path}["{k}"]')
            if val is not None:
                return val, found_path
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            val, found_path = find_key_with_path(item, target_key, f"{path}[{idx}]")
            if val is not None:
                return val, found_path
    return None, None


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    host = entry.data[CONF_HOST]
    username = entry.data[CONF_USERNAME]
    password = entry.data[CONF_PASSWORD]

    login_url = f"http://{host}/cgi/login"
    data_url = f"http://{host}/cgi/data"
    payload = {"username": username, "password": password}

    jar = aiohttp.CookieJar(unsafe=True)
    timeout = aiohttp.ClientTimeout(total=10)
    session = aiohttp.ClientSession(cookie_jar=jar, timeout=timeout)
    entry.async_on_unload(session.close)

    logged_paths = False

    async def async_login():
        async with session.post(login_url, data=payload) as resp:
            resp.raise_for_status()

    async def async_update_data():
        nonlocal logged_paths
        try:
            if len(jar) == 0:
                await async_login()

            async with session.get(data_url) as resp:
                if resp.status in (401, 403):
                    await async_login()
                    async with session.get(data_url) as retry_resp:
                        retry_resp.raise_for_status()
                        data = await retry_resp.json(content_type=None)
                else:
                    resp.raise_for_status()
                    data = await resp.json(content_type=None)

            result = {}
            found_paths = {}

            for key, _ in SENSORS:
                val, path_str = find_key_with_path(data, key)
                result[key] = val
                if path_str:
                    found_paths[key] = path_str

            # Gibt die genauen Pfade einmalig nach dem Start als Warnung im Log aus
            if not logged_paths and found_paths:
                _LOGGER.warning("VARTA gefundene JSON-Pfade: %s", found_paths)
                logged_paths = True

            return result

        except Exception as err:
            jar.clear()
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
