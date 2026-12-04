"""Fixtures for the Simline tests."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import patch

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.simline.const import (
    CONF_BASE_URL,
    CONF_CLOUDHOOK,
    CONF_SIMLINE_WEBHOOK_ID,
    CONF_WEBHOOK_ID,
    CONF_WEBHOOK_SECRET,
    DOMAIN,
)

API = "https://api.simline.dev"
API_KEY = "sl_live_testkey"
WEBHOOK_ID = "a" * 64
SECRET = "whsec_testsecret"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/simline."""


@pytest.fixture
async def external_url(hass: HomeAssistant) -> None:
    """A public https address, as with a reverse proxy or Home Assistant Cloud."""
    await async_process_ha_core_config(hass, {"external_url": "https://ha.example.com"})


@pytest.fixture
def mock_setup_entry() -> Generator[None]:
    """Skip setting the entry up after a config flow."""
    with patch("custom_components.simline.async_setup_entry", return_value=True):
        yield


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """An entry with incoming texts enabled and one recipient."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Simline",
        unique_id="abc",
        data={
            CONF_API_KEY: API_KEY,
            CONF_BASE_URL: API,
            CONF_WEBHOOK_ID: WEBHOOK_ID,
            CONF_WEBHOOK_SECRET: SECRET,
            CONF_SIMLINE_WEBHOOK_ID: "whk_1",
            CONF_CLOUDHOOK: False,
        },
        subentries_data=[
            ConfigSubentryData(
                subentry_type="recipient",
                title="Maya",
                data={"phone_number": "+33612345678"},
                subentry_id="sub_maya",
                unique_id=None,
            )
        ],
    )
