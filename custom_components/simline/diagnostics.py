"""Diagnostics with secrets and personal data redacted."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant

from .const import CONF_PHONE_NUMBER, CONF_WEBHOOK_ID, CONF_WEBHOOK_SECRET
from .data import SimlineConfigEntry

TO_REDACT = {
    CONF_API_KEY,
    CONF_WEBHOOK_ID,
    CONF_WEBHOOK_SECRET,
    CONF_PHONE_NUMBER,
    "from",
    "body",
    "title",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SimlineConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    data = entry.runtime_data
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "subentries": [
            async_redact_data(
                {"type": s.subentry_type, "title": s.title, "data": dict(s.data)},
                TO_REDACT,
            )
            for s in entry.subentries.values()
        ],
        "key_access": {"send": data.access.send, "read": data.access.read},
        "incoming_enabled": bool(entry.data.get(CONF_WEBHOOK_SECRET)),
        "events_seen": len(data.seen_event_ids),
        "last_received": async_redact_data(data.last_received or {}, TO_REDACT),
        "devices": data.presence.devices,
    }
