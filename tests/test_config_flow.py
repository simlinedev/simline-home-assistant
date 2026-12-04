"""Config flow tests."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.simline.const import (
    CONF_SIMLINE_WEBHOOK_ID,
    CONF_WEBHOOK_ID,
    CONF_WEBHOOK_SECRET,
    DOMAIN,
)

from .conftest import API, API_KEY

pytestmark = pytest.mark.usefixtures("mock_setup_entry")

FORBIDDEN = {"error": "forbidden", "message": "this API key lacks the read scope"}


def full_key(aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{API}/v1/webhooks", json={"webhooks": []})


async def test_full_key_creates_webhook(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, external_url: None
) -> None:
    """A read+send key and a public URL: the Simline webhook is created automatically."""
    full_key(aioclient_mock)
    aioclient_mock.post(
        f"{API}/v1/webhooks",
        status=201,
        json={"id": "whk_1", "workspaceId": "ws_1", "secret": "whsec_new"},
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: f"  {API_KEY} "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data[CONF_API_KEY] == API_KEY
    assert data[CONF_WEBHOOK_SECRET] == "whsec_new"
    assert data[CONF_SIMLINE_WEBHOOK_ID] == "whk_1"

    method, url, body, headers = aioclient_mock.mock_calls[-1]
    assert method == "POST"
    assert str(url) == f"{API}/v1/webhooks"
    assert body == {
        "url": f"https://ha.example.com/api/webhook/{data[CONF_WEBHOOK_ID]}",
        "events": ["message.received", "device.online", "device.offline"],
        "description": "Home Assistant",
    }
    assert headers["Authorization"] == f"Bearer {API_KEY}"


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, "invalid_auth"), (500, "unknown")],
)
async def test_key_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    external_url: None,
    status: int,
    error: str,
) -> None:
    """Bad keys show an error and the flow can recover."""
    aioclient_mock.get(
        f"{API}/v1/webhooks", status=status, json={"error": "x", "message": "x"}
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    aioclient_mock.clear_requests()
    full_key(aioclient_mock)
    aioclient_mock.post(
        f"{API}/v1/webhooks", status=201, json={"id": "whk_1", "secret": "whsec_x"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_cannot_connect(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Network errors."""
    aioclient_mock.get(f"{API}/v1/webhooks", exc=TimeoutError())
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["errors"] == {"base": "cannot_connect"}


async def test_read_only_key(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A key that cannot send is refused."""
    aioclient_mock.get(f"{API}/v1/webhooks", status=403, json=FORBIDDEN)
    aioclient_mock.get(f"{API}/v1/messages", json={"messages": [], "nextCursor": None})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["errors"] == {"base": "missing_send_scope"}


async def test_send_only_key_manual_webhook(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, external_url: None
) -> None:
    """A send-only key can't create webhooks: the user adds one in the dashboard."""
    aioclient_mock.get(f"{API}/v1/webhooks", status=403, json=FORBIDDEN)
    aioclient_mock.get(f"{API}/v1/messages", status=403, json=FORBIDDEN)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "webhook_manual"
    url = result["description_placeholders"]["webhook_url"]
    assert url.startswith("https://ha.example.com/api/webhook/")

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_WEBHOOK_SECRET: "not-a-secret"}
    )
    assert result["errors"] == {CONF_WEBHOOK_SECRET: "invalid_secret"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_WEBHOOK_SECRET: "whsec_pasted"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_WEBHOOK_SECRET] == "whsec_pasted"
    assert CONF_SIMLINE_WEBHOOK_ID not in result["data"]
    assert url.endswith(result["data"][CONF_WEBHOOK_ID])
    # No webhook was created through the API.
    assert not any(call[0] == "POST" for call in aioclient_mock.mock_calls)


async def test_no_public_url_send_only(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Without a public address the flow explains it; skipping keeps sending only."""
    full_key(aioclient_mock)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["step_id"] == "webhook_manual"
    assert result["description_placeholders"]["webhook_url"].startswith(
        "https://<your-home-assistant-address>/api/webhook/"
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_WEBHOOK_SECRET not in result["data"]


async def test_webhook_url_rejected(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, external_url: None
) -> None:
    """Simline refuses the URL (e.g. not public): the reason is shown."""
    full_key(aioclient_mock)
    aioclient_mock.post(
        f"{API}/v1/webhooks",
        status=400,
        json={"error": "bad_request", "message": "url must be a public host"},
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["step_id"] == "webhook_manual"
    assert result["description_placeholders"]["reason"] == "url must be a public host"


async def test_already_configured(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The same key twice."""
    full_key(aioclient_mock)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: API_KEY}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """A revoked key is replaced."""
    config_entry.add_to_hass(hass)
    full_key(aioclient_mock)
    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "sl_live_new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data[CONF_API_KEY] == "sl_live_new"
    assert config_entry.data[CONF_WEBHOOK_SECRET]  # kept


async def test_recipient_subentry(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """Recipients are added and edited as subentries."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.subentries.async_init(
        (config_entry.entry_id, "recipient"),
        context={"source": config_entries.SOURCE_USER},
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Sam", "phone_number": "12345"}
    )
    assert result["errors"] == {"phone_number": "invalid_number"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"name": "Sam", "phone_number": "+44 7700 900-123", "from": "sim_abc"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    sam = next(s for s in config_entry.subentries.values() if s.title == "Sam")
    assert dict(sam.data) == {"phone_number": "+447700900123", "from": "sim_abc"}

    result = await config_entry.start_subentry_reconfigure_flow(hass, sam.subentry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Sam B", "phone_number": "+447700900124"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    sam = config_entry.subentries[sam.subentry_id]
    assert sam.title == "Sam B"
    assert dict(sam.data) == {"phone_number": "+447700900124"}
