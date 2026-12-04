"""End to end against a running Simline API (skipped unless SIMLINE_LIVE_API_URL is set).

Run the API locally with a fake phone (see apps/api/README.md in the Simline repo):

    cd apps/api && npx wrangler dev --var ENVIRONMENT:development
    node scripts/dev-phone.mjs

then, with an API key (scopes send + read) created in that API:

    SIMLINE_LIVE_API_URL=http://localhost:8787 SIMLINE_LIVE_API_KEY=sl_live_… \\
    SIMLINE_DEV_PHONE=/path/to/apps/api/scripts/dev-phone.mjs pytest tests/test_live_api.py

The config flow creates a real Simline webhook pointing at Home Assistant's test HTTP server
(the API allows http://localhost outside production), the fake phone sends an inbound
"STATUS", the signed webhook fires simline_message_received, and the STATUS example
automation answers through the API.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import aiohttp
from homeassistant import config_entries
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import parse_yaml
import pytest

from custom_components.simline.const import (
    CONF_SIMLINE_WEBHOOK_ID,
    CONF_WEBHOOK_SECRET,
    DOMAIN,
)

API_URL = os.environ.get("SIMLINE_LIVE_API_URL")
API_KEY = os.environ.get("SIMLINE_LIVE_API_KEY", "")
DEV_PHONE = os.environ.get("SIMLINE_DEV_PHONE")
CONTACT = "+251911234567"

pytestmark = [
    pytest.mark.skipif(not API_URL, reason="SIMLINE_LIVE_API_URL not set"),
    pytest.mark.enable_socket,
]


async def api(method: str, path: str) -> Any:
    async with (
        aiohttp.ClientSession() as session,
        session.request(
            method, f"{API_URL}{path}", headers={"Authorization": f"Bearer {API_KEY}"}
        ) as response,
    ):
        return await response.json(content_type=None)


async def wait_for(predicate: Any, timeout: float = 60) -> Any:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if result := await predicate():
            return result
        await asyncio.sleep(0.5)
    raise AssertionError("timed out")


async def test_end_to_end(
    hass: HomeAssistant, hass_client_no_auth: Any, socket_enabled: None
) -> None:
    """Config flow → send → inbound webhook → event → automation reply → remove."""
    # Everything that registers HTTP views must load before the test server freezes its router.
    for component in ("webhook", "notify", "sensor"):
        assert await async_setup_component(hass, component, {})
    client = await hass_client_no_auth()
    await async_process_ha_core_config(
        hass, {"external_url": f"http://localhost:{client.port}"}
    )

    # Config flow, creating the Simline webhook through the API.
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_USER, "show_advanced_options": True},
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY, "base_url": API_URL}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    entry = result["result"]
    assert entry.data[CONF_WEBHOOK_SECRET].startswith("whsec_")
    webhook_id = entry.data[CONF_SIMLINE_WEBHOOK_ID]
    hooks = (await api("GET", "/v1/webhooks"))["webhooks"]
    assert any(h["id"] == webhook_id for h in hooks)
    await hass.async_block_till_done()

    # Send through the action.
    response = await hass.services.async_call(
        DOMAIN,
        "send_sms",
        {"to": CONTACT, "message": "Hello from Home Assistant"},
        blocking=True,
        return_response=True,
    )
    message_id = response["messages"][0]["id"]

    async def final() -> Any:
        message = await api("GET", f"/v1/messages/{message_id}")
        return message if message.get("finalStatus") else None

    assert (await wait_for(final))["status"] == "delivered"

    # Inbound STATUS → signed webhook → event → the example automation replies.
    automation = parse_yaml(
        (Path(__file__).parent.parent / "examples" / "status_reply.yaml").read_text()
    )
    automation["conditions"][1]["value_template"] = (
        "{{ trigger.event.data.from in ['" + CONTACT + "'] }}"
    )
    hass.states.async_set("binary_sensor.front_door", "off")
    hass.states.async_set("alarm_control_panel.home", "disarmed")
    assert await async_setup_component(hass, "automation", {"automation": [automation]})
    events: list[Any] = []
    hass.bus.async_listen("simline_message_received", events.append)

    page = await api(
        "GET", f"/v1/messages?direction=outbound&contact=%2B{CONTACT[1:]}&limit=50"
    )
    earlier = {m["id"] for m in page["messages"]}

    assert DEV_PHONE, "SIMLINE_DEV_PHONE must point at apps/api/scripts/dev-phone.mjs"
    phone = await asyncio.create_subprocess_exec(
        "node",
        DEV_PHONE,
        "--url",
        API_URL,
        "--inbound",
        f"{CONTACT}:STATUS",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:

        async def received() -> bool:
            await hass.async_block_till_done()
            return bool(events)

        await wait_for(received)
        assert events[0].data["from"] == CONTACT
        assert events[0].data["body"] == "STATUS"
        assert events[0].data["device"]
        assert hass.states.get("sensor.simline_last_received_text").state == "STATUS"

        async def replied() -> Any:
            page = await api(
                "GET",
                f"/v1/messages?direction=outbound&contact=%2B{CONTACT[1:]}&limit=5",
            )
            return [
                m
                for m in page["messages"]
                if m["body"].startswith("Front door: off") and m["id"] not in earlier
            ]

        [reply] = await wait_for(replied)
        assert reply["body"] == "Front door: off. Alarm: disarmed."
        assert reply["deviceId"] == events[0].data["device"]
    finally:
        phone.terminate()
        await phone.wait()

    # Removing the integration deletes its webhook.
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    hooks = (await api("GET", "/v1/webhooks"))["webhooks"]
    assert not any(h["id"] == webhook_id for h in hooks)
