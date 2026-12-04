"""The automation examples in examples/ (also in the README and blog draft) work as written."""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any

from homeassistant.components.persistent_notification import (
    _async_get_or_create_notifications,
)
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import parse_yaml
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.simline.api import sign

from .conftest import API, SECRET, WEBHOOK_ID

EXAMPLES = Path(__file__).parent.parent / "examples"


def example(name: str) -> dict[str, Any]:
    return parse_yaml((EXAMPLES / name).read_text())


@pytest.fixture
async def client(
    hass: HomeAssistant,
    hass_client_no_auth: Any,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> Any:
    aioclient_mock.get(f"{API}/v1/webhooks", json={"webhooks": []})
    aioclient_mock.post(
        f"{API}/v1/messages", status=202, json={"id": "msg_1", "status": "dispatched"}
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return await hass_client_no_auth()


async def deliver(client: Any, payload: dict[str, Any]) -> None:
    body = json.dumps(payload).encode()
    response = await client.post(
        f"/api/webhook/{WEBHOOK_ID}",
        data=body,
        headers={"Simline-Signature": sign(SECRET, body, int(time.time()))},
    )
    assert response.status == 200


def sent(aioclient_mock: AiohttpClientMocker) -> list[dict[str, Any]]:
    return [
        c[2]
        for c in aioclient_mock.mock_calls
        if c[0] == "POST" and str(c[1]).endswith("/v1/messages")
    ]


def inbound(event_id: str, contact: str, body: str) -> dict[str, Any]:
    return {
        "id": event_id,
        "type": "message.received",
        "createdAt": "2026-12-03T10:00:00.000Z",
        "data": {
            "id": f"msg_{event_id}",
            "contact": contact,
            "body": body,
            "deviceId": "dev_1",
            "simSlot": 0,
        },
    }


async def test_door_alert(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, client: Any
) -> None:
    """Front door opens → notify.maya texts Maya."""
    hass.states.async_set("binary_sensor.front_door", "off")
    assert await async_setup_component(
        hass, "automation", {"automation": [example("door_alert.yaml")]}
    )
    hass.states.async_set("binary_sensor.front_door", "on")
    await hass.async_block_till_done()
    [message] = sent(aioclient_mock)
    assert message["to"] == "+33612345678"
    assert message["body"].startswith("Home\nFront door opened at ")


async def test_status_reply(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, client: Any
) -> None:
    """STATUS from an allowed number gets a reply from the same phone; others get nothing."""
    hass.states.async_set("binary_sensor.front_door", "off")
    hass.states.async_set("alarm_control_panel.home", "armed_away")
    assert await async_setup_component(
        hass, "automation", {"automation": [example("status_reply.yaml")]}
    )

    await deliver(client, inbound("evt_a", "+33699999999", "STATUS"))
    await deliver(client, inbound("evt_b", "+33612345678", "hello"))
    await hass.async_block_till_done()
    assert sent(aioclient_mock) == []

    await deliver(client, inbound("evt_c", "+33612345678", " status\n"))
    await hass.async_block_till_done()
    assert sent(aioclient_mock) == [
        {
            "to": "+33612345678",
            "body": "Front door: off. Alarm: armed_away.",
            "from": "dev_1",
        }
    ]


async def test_phone_unreachable(hass: HomeAssistant, client: Any) -> None:
    """A device.offline webhook raises a persistent notification."""
    assert await async_setup_component(hass, "persistent_notification", {})
    assert await async_setup_component(
        hass, "automation", {"automation": [example("phone_unreachable.yaml")]}
    )
    await deliver(
        client,
        {
            "id": "evt_off",
            "type": "device.offline",
            "createdAt": "2026-12-03T10:00:00.000Z",
            "data": {
                "deviceId": "dev_1",
                "name": "Pixel 7",
                "status": "offline",
                "presence": "unreachable",
                "at": "2026-12-03T10:00:00.000Z",
            },
        },
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pixel_7_presence").state == "unreachable"
    [notification] = _async_get_or_create_notifications(hass).values()
    assert notification["title"] == "SMS alerts are down"
    assert "2026-12-03T10:00:00.000Z" in notification["message"]
