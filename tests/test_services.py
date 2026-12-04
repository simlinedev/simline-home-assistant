"""simline.send_sms and the notify entities."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.simline.const import DOMAIN

from .conftest import API, API_KEY

MESSAGE = {
    "id": "msg_1",
    "direction": "outbound",
    "status": "dispatched",
    "deviceId": "dev_1",
    "simSlot": 0,
}


@pytest.fixture
async def loaded(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> MockConfigEntry:
    """A loaded entry."""
    aioclient_mock.get(f"{API}/v1/webhooks", json={"webhooks": []})
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    aioclient_mock.clear_requests()
    return config_entry


async def test_send_sms(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, loaded: MockConfigEntry
) -> None:
    """The action posts one message per number and returns their ids."""
    aioclient_mock.post(f"{API}/v1/messages", status=202, json=MESSAGE)
    response = await hass.services.async_call(
        DOMAIN,
        "send_sms",
        {
            "to": ["+33 6 12 34 56 78", "0033612345678", "+44 7700 900123"],
            "message": "Door opened",
            "from": "sim_abc",
            "channel": "sms",
        },
        blocking=True,
        return_response=True,
    )
    calls = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    # The first two are the same number: sent once.
    assert [c[2] for c in calls] == [
        {
            "to": "+33612345678",
            "body": "Door opened",
            "from": "sim_abc",
            "channel": "sms",
        },
        {
            "to": "+447700900123",
            "body": "Door opened",
            "from": "sim_abc",
            "channel": "sms",
        },
    ]
    assert str(calls[0][1]) == f"{API}/v1/messages"
    assert calls[0][3]["Authorization"] == f"Bearer {API_KEY}"
    assert response == {
        "messages": [
            {
                "id": "msg_1",
                "to": "+33612345678",
                "status": "dispatched",
                "device_id": "dev_1",
                "sim": 0,
            },
            {
                "id": "msg_1",
                "to": "+447700900123",
                "status": "dispatched",
                "device_id": "dev_1",
                "sim": 0,
            },
        ]
    }


async def test_send_sms_minimal(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, loaded: MockConfigEntry
) -> None:
    """Only to and message: from and channel are left to Simline."""
    aioclient_mock.post(f"{API}/v1/messages", status=202, json=MESSAGE)
    await hass.services.async_call(
        DOMAIN,
        "send_sms",
        {"config_entry_id": loaded.entry_id, "to": "+33612345678", "message": "Hi"},
        blocking=True,
    )
    assert aioclient_mock.mock_calls[-1][2] == {"to": "+33612345678", "body": "Hi"}


async def test_send_sms_invalid_number(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, loaded: MockConfigEntry
) -> None:
    """Numbers must be international."""
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "send_sms", {"to": "0612345678", "message": "Hi"}, blocking=True
        )
    assert err.value.translation_key == "invalid_number"
    assert aioclient_mock.call_count == 0


@pytest.mark.parametrize(
    ("status", "error", "exc", "key"),
    [
        (400, "bad_request", ServiceValidationError, "send_invalid"),
        (409, "no_device", HomeAssistantError, "send_refused"),
        (402, "plan_limit_texts", HomeAssistantError, "send_refused"),
        (403, "sending_paused_review", HomeAssistantError, "send_refused"),
    ],
)
async def test_send_sms_api_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    loaded: MockConfigEntry,
    status: int,
    error: str,
    exc: type[Exception],
    key: str,
) -> None:
    """API refusals become Home Assistant errors carrying Simline's sentence."""
    aioclient_mock.post(
        f"{API}/v1/messages", status=status, json={"error": error, "message": "Nope"}
    )
    with pytest.raises(exc) as err:
        await hass.services.async_call(
            DOMAIN, "send_sms", {"to": "+33612345678", "message": "Hi"}, blocking=True
        )
    assert err.value.translation_key == key
    assert err.value.translation_placeholders == {
        "to": "+33612345678",
        "reason": "Nope",
    }


async def test_send_sms_revoked_key_starts_reauth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, loaded: MockConfigEntry
) -> None:
    """A 401 asks the user for a new key."""
    aioclient_mock.post(
        f"{API}/v1/messages", status=401, json={"error": "unauthorized", "message": "x"}
    )
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN, "send_sms", {"to": "+33612345678", "message": "Hi"}, blocking=True
        )
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_notify_entity(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, loaded: MockConfigEntry
) -> None:
    """notify.send_message texts the recipient; the title is the first line."""
    aioclient_mock.post(f"{API}/v1/messages", status=202, json=MESSAGE)
    state = hass.states.get("notify.maya")
    assert state is not None
    await hass.services.async_call(
        "notify",
        "send_message",
        {"entity_id": "notify.maya", "title": "Alarm", "message": "Front door opened"},
        blocking=True,
    )
    assert aioclient_mock.mock_calls[-1][2] == {
        "to": "+33612345678",
        "body": "Alarm\nFront door opened",
    }
    assert hass.states.get("notify.maya").state != state.state  # last-sent timestamp


async def test_setup_auth_failure(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """A revoked key at startup puts the entry in reauth."""
    aioclient_mock.get(
        f"{API}/v1/webhooks", status=401, json={"error": "unauthorized", "message": "x"}
    )
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_ERROR


async def test_setup_retry(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """API down at startup: retry later."""
    aioclient_mock.get(f"{API}/v1/webhooks", exc=TimeoutError())
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_remove_entry_deletes_webhook(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, loaded: MockConfigEntry
) -> None:
    """Removing the integration deletes the webhook it created."""
    aioclient_mock.delete(f"{API}/v1/webhooks/whk_1", status=204)
    await hass.config_entries.async_remove(loaded.entry_id)
    await hass.async_block_till_done()
    assert [(c[0], str(c[1])) for c in aioclient_mock.mock_calls] == [
        ("DELETE", f"{API}/v1/webhooks/whk_1")
    ]


async def test_send_sms_templated_number(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, loaded: MockConfigEntry
) -> None:
    """A template rendering +33… reaches the action as an int; the + is restored.

    (test_examples covers the same through a real automation template.)
    """
    aioclient_mock.post(f"{API}/v1/messages", status=202, json=MESSAGE)
    await hass.services.async_call(
        DOMAIN, "send_sms", {"to": 33612345678, "message": "Hi"}, blocking=True
    )
    assert aioclient_mock.mock_calls[-1][2]["to"] == "+33612345678"
