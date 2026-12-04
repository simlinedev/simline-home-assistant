"""Incoming webhooks: signature checks, events, sensors, diagnostics."""

from __future__ import annotations

import json
import time
from typing import Any

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.simline.api import sign, verify_signature
from custom_components.simline.diagnostics import async_get_config_entry_diagnostics

from .conftest import API, API_KEY, SECRET, WEBHOOK_ID

URL = f"/api/webhook/{WEBHOOK_ID}"

INBOUND = {
    "id": "evt_1",
    "type": "message.received",
    "createdAt": "2026-12-03T10:00:00.000Z",
    "data": {
        "id": "msg_in_1",
        "direction": "inbound",
        "status": "received",
        "finalStatus": True,
        "channel": "sms",
        "contact": "+33612345678",
        "body": "STATUS",
        "deviceId": "dev_1",
        "simSlot": 1,
        "attempt": 1,
        "createdAt": "2026-12-03T10:00:00.000Z",
        "updatedAt": "2026-12-03T10:00:00.000Z",
    },
}


def presence(event_id: str, online: bool, presence: str, at: str) -> dict[str, Any]:
    return {
        "id": event_id,
        "type": "device.online" if online else "device.offline",
        "createdAt": at,
        "data": {
            "deviceId": "dev_1",
            "name": "Pixel 7",
            "status": "online" if online else "offline",
            "presence": presence,
            "at": at,
        },
    }


@pytest.fixture
async def client(
    hass: HomeAssistant,
    hass_client_no_auth: Any,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> Any:
    """HTTP client for the loaded entry's webhook."""
    aioclient_mock.get(f"{API}/v1/webhooks", json={"webhooks": []})
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return await hass_client_no_auth()


async def post(
    client: Any,
    payload: dict[str, Any],
    *,
    secret: str = SECRET,
    timestamp: int | None = None,
    header: str | None = None,
) -> int:
    body = json.dumps(payload).encode()
    if header is None:
        header = sign(secret, body, timestamp or int(time.time()))
    response = await client.post(
        URL,
        data=body,
        headers={"Content-Type": "application/json", "Simline-Signature": header},
    )
    return response.status


def test_verify_signature_vectors() -> None:
    """Same scheme as the API's signature.ts."""
    body = b'{"a":1}'
    header = sign("whsec_x", body, 1000)
    assert verify_signature("whsec_x", header, body, now=1000)
    assert verify_signature("whsec_x", header, body, now=1299)
    assert not verify_signature("whsec_x", header, body, now=1301)
    assert not verify_signature("whsec_y", header, body, now=1000)
    assert not verify_signature("whsec_x", header, b'{"a":2}', now=1000)
    assert not verify_signature("whsec_x", None, body, now=1000)
    assert not verify_signature("whsec_x", "t=1000", body, now=1000)
    # During a rotation the header carries two v1 values; either may match.
    rotated = header + ",v1=" + "0" * 64
    other_first = "t=1000,v1=" + "0" * 64 + "," + header.split(",")[1]
    assert verify_signature("whsec_x", rotated, body, now=1000)
    assert verify_signature("whsec_x", other_first, body, now=1000)


async def test_message_received(hass: HomeAssistant, client: Any) -> None:
    """A signed message.received fires the event and updates the sensor."""
    events = async_capture_events(hass, "simline_message_received")
    assert await post(client, INBOUND) == 200
    await hass.async_block_till_done()

    assert len(events) == 1
    data = events[0].data
    assert data["from"] == "+33612345678"
    assert data["body"] == "STATUS"
    assert data["sim"] == 1
    assert data["device"] == "dev_1"
    assert data["message_id"] == "msg_in_1"

    state = hass.states.get("sensor.simline_last_received_text")
    assert state is not None
    assert state.state == "STATUS"
    assert state.attributes["from"] == "+33612345678"
    assert state.attributes["sim"] == 1


async def test_duplicate_event_ignored(hass: HomeAssistant, client: Any) -> None:
    """At-least-once delivery: the same event id is handled once."""
    events = async_capture_events(hass, "simline_message_received")
    assert await post(client, INBOUND) == 200
    assert await post(client, INBOUND) == 200
    await hass.async_block_till_done()
    assert len(events) == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"secret": "whsec_wrong"},
        {"timestamp": int(time.time()) - 3600},
        {"header": ""},
        {"header": "t=1,v1=abc"},
    ],
    ids=["wrong_secret", "stale", "missing", "garbage"],
)
async def test_rejected_signatures(
    hass: HomeAssistant, client: Any, kwargs: dict[str, Any]
) -> None:
    """Forged, replayed or unsigned requests are refused and fire nothing."""
    events = async_capture_events(hass, "simline_message_received")
    assert await post(client, INBOUND, **kwargs) == 401
    await hass.async_block_till_done()
    assert events == []
    assert hass.states.get("sensor.simline_last_received_text").state == "unknown"


async def test_tampered_body_rejected(hass: HomeAssistant, client: Any) -> None:
    """The signature covers the raw body."""
    events = async_capture_events(hass, "simline_message_received")
    header = sign(SECRET, json.dumps(INBOUND).encode(), int(time.time()))
    tampered = dict(INBOUND, data=dict(INBOUND["data"], body="OPEN GARAGE"))
    assert await post(client, tampered, header=header) == 401
    await hass.async_block_till_done()
    assert events == []


async def test_presence(hass: HomeAssistant, client: Any) -> None:
    """device.* events create one presence sensor per phone; older events are ignored."""
    assert hass.states.get("sensor.pixel_7_presence") is None
    assert (
        await post(
            client, presence("evt_p1", False, "unreachable", "2026-12-03T10:00:00.000Z")
        )
        == 200
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pixel_7_presence").state == "unreachable"

    assert (
        await post(
            client, presence("evt_p2", True, "connected", "2026-12-03T10:05:00.000Z")
        )
        == 200
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pixel_7_presence").state == "connected"

    # Out of order: an older offline event doesn't win.
    assert (
        await post(
            client, presence("evt_p0", False, "unreachable", "2026-12-03T09:00:00.000Z")
        )
        == 200
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pixel_7_presence").state == "connected"


async def test_test_event(hass: HomeAssistant, client: Any) -> None:
    """The dashboard's "Send test event" is accepted."""
    payload = {
        "id": "evt_t",
        "type": "webhook.test",
        "createdAt": "x",
        "data": {"message": "hi"},
    }
    assert await post(client, payload) == 200


async def test_diagnostics_redacted(
    hass: HomeAssistant, client: Any, config_entry: MockConfigEntry
) -> None:
    """No key, secret, webhook id, numbers or bodies in diagnostics."""
    assert await post(client, INBOUND) == 200
    await hass.async_block_till_done()
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    dumped = json.dumps(diagnostics)
    for secret in (API_KEY, SECRET, WEBHOOK_ID, "+33612345678", "STATUS"):
        assert secret not in dumped
    assert diagnostics["incoming_enabled"] is True
    assert diagnostics["key_access"] == {"send": True, "read": True}
