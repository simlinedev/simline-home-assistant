"""Sensors: the last received text, and each phone's presence."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    CONF_WEBHOOK_SECRET,
    DOMAIN,
    PRESENCE_STATES,
    SIGNAL_MESSAGE_RECEIVED,
    SIGNAL_PRESENCE,
)
from .data import SimlineConfigEntry

PARALLEL_UPDATES = 0
MAX_STATE_LENGTH = 255

LAST_RECEIVED_ATTRIBUTES = (
    "from",
    "sim",
    "device",
    "channel",
    "message_id",
    "received_at",
)


def _service_device(entry: SimlineConfigEntry) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="Simline",
        manufacturer="Simline",
        entry_type=DeviceEntryType.SERVICE,
        configuration_url="https://app.simline.dev",
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SimlineConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors. They need incoming webhooks, so none without a signing secret."""
    if not entry.data.get(CONF_WEBHOOK_SECRET):
        return
    async_add_entities([LastReceivedSensor(entry)])

    presence = entry.runtime_data.presence
    known: set[str] = set()

    @callback
    def add_devices(device_id: str | None = None) -> None:
        new = [d for d in presence.devices if d not in known]
        known.update(new)
        if new:
            async_add_entities([PresenceSensor(entry, d) for d in new])

    add_devices()
    entry.async_on_unload(
        async_dispatcher_connect(
            hass, SIGNAL_PRESENCE.format(entry.entry_id), add_devices
        )
    )


class LastReceivedSensor(RestoreSensor):
    """The body of the last text received, with who sent it as attributes."""

    _attr_has_entity_name = True
    _attr_translation_key = "last_received"
    _attr_should_poll = False

    def __init__(self, entry: SimlineConfigEntry) -> None:
        """Initialise."""
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_last_received"
        self._attr_device_info = _service_device(entry)
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_added_to_hass(self) -> None:
        """Restore the last text, then follow new ones."""
        await super().async_added_to_hass()
        if (state := await self.async_get_last_state()) is not None and (
            last := await self.async_get_last_sensor_data()
        ) is not None:
            self._attr_native_value = last.native_value
            self._attr_extra_state_attributes = {
                k: state.attributes.get(k) for k in LAST_RECEIVED_ATTRIBUTES
            }
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_MESSAGE_RECEIVED.format(self._entry.entry_id),
                self._received,
            )
        )

    @callback
    def _received(self, received: dict[str, Any]) -> None:
        self._attr_native_value = str(received.get("body", ""))[:MAX_STATE_LENGTH]
        self._attr_extra_state_attributes = {
            k: received.get(k) for k in LAST_RECEIVED_ATTRIBUTES
        }
        self.async_write_ha_state()


class PresenceSensor(SensorEntity):
    """A phone's presence: connected, unreachable or unpaired."""

    _attr_has_entity_name = True
    _attr_translation_key = "presence"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = PRESENCE_STATES
    _attr_should_poll = False

    def __init__(self, entry: SimlineConfigEntry, device_id: str) -> None:
        """Initialise for one Simline device (``dev_…``)."""
        self._entry = entry
        self._device_id = device_id
        info = entry.runtime_data.presence.devices[device_id]
        self._attr_unique_id = f"{entry.entry_id}_{device_id}_presence"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=info.get("name") or device_id,
            manufacturer="Simline",
            model="Paired phone",
            via_device=(DOMAIN, entry.entry_id),
        )

    @property
    def native_value(self) -> str | None:
        """Current presence."""
        return self._entry.runtime_data.presence.devices.get(self._device_id, {}).get(
            "presence"
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """When the presence last changed, and the Simline device id."""
        info = self._entry.runtime_data.presence.devices.get(self._device_id, {})
        return {"device_id": self._device_id, "changed_at": info.get("at")}

    async def async_added_to_hass(self) -> None:
        """Follow presence changes for this device."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_PRESENCE.format(self._entry.entry_id), self._changed
            )
        )

    @callback
    def _changed(self, device_id: str) -> None:
        if device_id == self._device_id:
            self.async_write_ha_state()
