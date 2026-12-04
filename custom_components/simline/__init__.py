"""Simline: send and receive SMS through your own Android phone."""

from __future__ import annotations

import logging

from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import (
    SimlineApiError,
    SimlineAuthError,
    SimlineClient,
    SimlineConnectionError,
)
from .const import (
    CONF_BASE_URL,
    CONF_CLOUDHOOK,
    CONF_SIMLINE_WEBHOOK_ID,
    CONF_WEBHOOK_ID,
    CONF_WEBHOOK_SECRET,
    DEFAULT_BASE_URL,
    DOMAIN,
)
from .data import (
    SimlineConfigEntry,
    SimlineData,
    async_load_presence,
    async_remove_presence,
)
from .incoming import async_handle_webhook
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.NOTIFY, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SimlineConfigEntry) -> bool:
    """Set up Simline from a config entry."""
    client = SimlineClient(
        async_get_clientsession(hass),
        entry.data[CONF_API_KEY],
        entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
    )
    try:
        access = await client.check_access()
    except SimlineAuthError as err:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="invalid_auth"
        ) from err
    except (SimlineConnectionError, SimlineApiError) as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"error": str(err)},
        ) from err

    entry.runtime_data = SimlineData(
        client=client,
        access=access,
        presence=await async_load_presence(hass, entry.entry_id),
    )

    if entry.data.get(CONF_WEBHOOK_SECRET):
        webhook.async_register(
            hass,
            DOMAIN,
            entry.title,
            entry.data[CONF_WEBHOOK_ID],
            async_handle_webhook,
            allowed_methods=["POST"],
        )
        entry.async_on_unload(
            lambda: webhook.async_unregister(hass, entry.data[CONF_WEBHOOK_ID])
        )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Adding, editing or removing a recipient reloads the entry so its notify entity follows.
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SimlineConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the Simline webhook endpoint (and cloudhook) this entry created."""
    simline_webhook_id = entry.data.get(CONF_SIMLINE_WEBHOOK_ID)
    if simline_webhook_id:
        client = SimlineClient(
            async_get_clientsession(hass),
            entry.data[CONF_API_KEY],
            entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
        )
        try:
            await client.delete_webhook(simline_webhook_id)
        except (SimlineConnectionError, SimlineApiError) as err:
            _LOGGER.warning(
                "Could not delete Simline webhook %s (delete it in the dashboard): %s",
                simline_webhook_id,
                err,
            )
    if entry.data.get(CONF_CLOUDHOOK) and "cloud" in hass.config.components:
        from homeassistant.components import cloud

        try:
            await cloud.async_delete_cloudhook(hass, entry.data[CONF_WEBHOOK_ID])
        except Exception:
            _LOGGER.debug("Could not delete the cloudhook", exc_info=True)
    await async_remove_presence(hass, entry.entry_id)
