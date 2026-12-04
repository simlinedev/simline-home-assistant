"""One notify entity per recipient: ``notify.send_message`` texts that number."""

from __future__ import annotations

from homeassistant.components.notify import NotifyEntity, NotifyEntityFeature
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_FROM, CONF_PHONE_NUMBER, DOMAIN, SUBENTRY_RECIPIENT
from .data import SimlineConfigEntry
from .services import async_send

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SimlineConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a notify entity for each recipient subentry."""
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type != SUBENTRY_RECIPIENT:
            continue
        async_add_entities(
            [SimlineNotifyEntity(entry, subentry)], config_subentry_id=subentry_id
        )


class SimlineNotifyEntity(NotifyEntity):
    """Texts one phone number."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_translation_key = "recipient"
    _attr_supported_features = NotifyEntityFeature.TITLE

    def __init__(self, entry: SimlineConfigEntry, subentry: ConfigSubentry) -> None:
        """Initialise from a recipient subentry."""
        self._entry = entry
        self._number: str = subentry.data[CONF_PHONE_NUMBER]
        self._from: str | None = subentry.data.get(CONF_FROM) or None
        self._attr_unique_id = f"{subentry.subentry_id}_notify"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, subentry.subentry_id)},
            name=subentry.title,
            manufacturer="Simline",
            model="SMS recipient",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        """Send a text; a title becomes the first line."""
        body = f"{title}\n{message}" if title else message
        await async_send(self.hass, self._entry, self._number, body, sender=self._from)
