"""Runtime data shared by the platforms, the webhook and the actions."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .api import KeyAccess, SimlineClient
from .const import DEDUPE_SIZE, STORAGE_KEY, STORAGE_VERSION


@dataclass(slots=True)
class PresenceStore:
    """Last known presence per Simline device, kept across restarts.

    Only ``device.online`` / ``device.offline`` webhooks feed it (the API has no presence
    endpoint for API keys), so a phone appears after its first presence change.
    """

    store: Store[dict[str, Any]]
    devices: dict[str, dict[str, Any]] = field(default_factory=dict)

    async def async_update(
        self, device_id: str, name: str | None, presence: str, at: str
    ) -> bool:
        """Record a presence change. Returns False for an event older than what we have."""
        current = self.devices.get(device_id)
        if current is not None and current.get("at") and at and at < current["at"]:
            return False
        self.devices[device_id] = {
            "name": name or (current or {}).get("name") or device_id,
            "presence": presence,
            "at": at,
        }
        await self.store.async_save({"devices": self.devices})
        return True


@dataclass(slots=True)
class SimlineData:
    """Per config entry."""

    client: SimlineClient
    access: KeyAccess
    presence: PresenceStore
    seen_event_ids: deque[str] = field(
        default_factory=lambda: deque(maxlen=DEDUPE_SIZE)
    )
    last_received: dict[str, Any] | None = None


type SimlineConfigEntry = ConfigEntry[SimlineData]


async def async_load_presence(hass: HomeAssistant, entry_id: str) -> PresenceStore:
    """Load the presence store of an entry."""
    store: Store[dict[str, Any]] = Store(
        hass, STORAGE_VERSION, STORAGE_KEY.format(entry_id)
    )
    data = await store.async_load() or {}
    return PresenceStore(store=store, devices=dict(data.get("devices", {})))


async def async_remove_presence(hass: HomeAssistant, entry_id: str) -> None:
    """Delete the presence store of a removed entry."""
    store: Store[dict[str, Any]] = Store(
        hass, STORAGE_VERSION, STORAGE_KEY.format(entry_id)
    )
    await store.async_remove()
