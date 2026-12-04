"""Incoming Simline webhooks: verify, dedupe, fire events and update sensors."""

from __future__ import annotations

from http import HTTPStatus
import json
import logging
from typing import Any

from aiohttp.web import Request, Response
from homeassistant.components import webhook
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.network import NoURLAvailableError

from .api import verify_signature
from .const import (
    CONF_WEBHOOK_ID,
    CONF_WEBHOOK_SECRET,
    DOMAIN,
    EVENT_MESSAGE_RECEIVED,
    PRESENCE_STATES,
    SIGNAL_MESSAGE_RECEIVED,
    SIGNAL_PRESENCE,
    SIGNATURE_HEADER,
    SIGNATURE_TOLERANCE_SECONDS,
)
from .data import SimlineConfigEntry

_LOGGER = logging.getLogger(__name__)


async def async_webhook_url(
    hass: HomeAssistant, webhook_id: str
) -> tuple[str | None, bool]:
    """The public URL Simline should POST to, and whether it is a Home Assistant Cloud hook.

    Home Assistant Cloud gives every install a public https URL; otherwise the external URL
    from Settings > System > Network is used. Returns (None, False) when neither exists.
    """
    if "cloud" in hass.config.components:
        from homeassistant.components import cloud

        if cloud.async_active_subscription(hass):
            try:
                return await cloud.async_get_or_create_cloudhook(hass, webhook_id), True
            except Exception:
                _LOGGER.debug("Could not create a cloudhook", exc_info=True)
    try:
        return (
            webhook.async_generate_url(
                hass, webhook_id, allow_internal=False, prefer_external=True
            ),
            False,
        )
    except NoURLAvailableError:
        return None, False


def _entry_for_webhook(
    hass: HomeAssistant, webhook_id: str
) -> SimlineConfigEntry | None:
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        if entry.data.get(CONF_WEBHOOK_ID) == webhook_id:
            return entry
    return None


async def async_handle_webhook(
    hass: HomeAssistant, webhook_id: str, request: Request
) -> Response:
    """Handle a POST from Simline."""
    entry = _entry_for_webhook(hass, webhook_id)
    if entry is None:
        return Response(status=HTTPStatus.NOT_FOUND)

    # Verify the raw bytes before parsing anything.
    body = await request.read()
    if not verify_signature(
        entry.data.get(CONF_WEBHOOK_SECRET, ""),
        request.headers.get(SIGNATURE_HEADER),
        body,
        tolerance=SIGNATURE_TOLERANCE_SECONDS,
    ):
        _LOGGER.warning(
            "Rejected a Simline webhook with a missing or invalid signature "
            "(check the signing secret, and that this machine's clock is right)"
        )
        return Response(status=HTTPStatus.UNAUTHORIZED)

    try:
        payload = json.loads(body)
    except ValueError:
        return Response(status=HTTPStatus.BAD_REQUEST)
    if not isinstance(payload, dict):
        return Response(status=HTTPStatus.BAD_REQUEST)

    data = entry.runtime_data
    event_id = payload.get("id")
    if isinstance(event_id, str):
        if event_id in data.seen_event_ids:
            return Response(status=HTTPStatus.OK)
        data.seen_event_ids.append(event_id)

    event_type = payload.get("type")
    event_data = payload.get("data")
    if not isinstance(event_data, dict):
        event_data = {}

    if event_type == "message.received":
        _handle_message(hass, entry, event_data)
    elif event_type in ("device.online", "device.offline"):
        await _handle_presence(hass, entry, event_type, event_data)
    elif event_type == "webhook.test":
        _LOGGER.info("Simline test webhook received")
    else:
        _LOGGER.debug("Ignoring Simline event %s", event_type)
    return Response(status=HTTPStatus.OK)


def _handle_message(
    hass: HomeAssistant, entry: SimlineConfigEntry, message: dict[str, Any]
) -> None:
    received: dict[str, Any] = {
        "from": message.get("contact"),
        "body": message.get("body", ""),
        "sim": message.get("simSlot"),
        "device": message.get("deviceId"),
        "channel": message.get("channel"),
        "message_id": message.get("id"),
        "received_at": message.get("createdAt"),
        "config_entry_id": entry.entry_id,
    }
    entry.runtime_data.last_received = received
    hass.bus.async_fire(EVENT_MESSAGE_RECEIVED, received)
    async_dispatcher_send(
        hass, SIGNAL_MESSAGE_RECEIVED.format(entry.entry_id), received
    )


async def _handle_presence(
    hass: HomeAssistant,
    entry: SimlineConfigEntry,
    event_type: str,
    data: dict[str, Any],
) -> None:
    device_id = data.get("deviceId")
    if not isinstance(device_id, str):
        return
    presence = data.get("presence")
    if presence not in PRESENCE_STATES:
        # Events recorded before `presence` existed only say online/offline.
        presence = "connected" if event_type == "device.online" else "unreachable"
    if await entry.runtime_data.presence.async_update(
        device_id, data.get("name"), presence, str(data.get("at") or "")
    ):
        async_dispatcher_send(hass, SIGNAL_PRESENCE.format(entry.entry_id), device_id)
