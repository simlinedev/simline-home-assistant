"""Config flow: API key, incoming texts (webhook) and recipients."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import logging
from typing import Any

from homeassistant.components import webhook
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_API_KEY, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .api import (
    KeyAccess,
    SimlineApiError,
    SimlineAuthError,
    SimlineClient,
    SimlineConnectionError,
)
from .const import (
    CONF_BASE_URL,
    CONF_CLOUDHOOK,
    CONF_FROM,
    CONF_PHONE_NUMBER,
    CONF_SIMLINE_WEBHOOK_ID,
    CONF_WEBHOOK_ID,
    CONF_WEBHOOK_SECRET,
    DEFAULT_BASE_URL,
    DOMAIN,
    SUBENTRY_RECIPIENT,
    WEBHOOK_EVENTS,
)
from .incoming import async_webhook_url
from .services import normalize_number

_LOGGER = logging.getLogger(__name__)

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
URL = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))
TEL = TextSelector(TextSelectorConfig(type=TextSelectorType.TEL))


def _key_id(api_key: str) -> str:
    """A stable id for a key that does not reveal it."""
    return hashlib.sha256(api_key.encode()).hexdigest()[:16]


async def _check_key(
    flow: ConfigFlow, api_key: str, base_url: str
) -> tuple[KeyAccess | None, str | None]:
    """Returns (access, None) or (None, error key)."""
    client = SimlineClient(async_get_clientsession(flow.hass), api_key, base_url)
    try:
        access = await client.check_access()
    except SimlineAuthError:
        return None, "invalid_auth"
    except SimlineConnectionError:
        return None, "cannot_connect"
    except SimlineApiError:
        _LOGGER.exception("Unexpected answer from Simline")
        return None, "unknown"
    if not access.send:
        return None, "missing_send_scope"
    return access, None


class SimlineConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Simline."""

    VERSION = 1
    MINOR_VERSION = 1

    def __init__(self) -> None:
        """Initialise."""
        self._data: dict[str, Any] = {}
        self._access: KeyAccess | None = None
        self._rejected: str = ""
        self._webhook_url: str | None = None

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Recipients are subentries: each becomes a notify entity."""
        return {SUBENTRY_RECIPIENT: RecipientSubentryFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the API key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            base_url = (
                user_input.get(CONF_BASE_URL, DEFAULT_BASE_URL).strip().rstrip("/")
            )
            await self.async_set_unique_id(_key_id(api_key))
            self._abort_if_unique_id_configured()
            access, error = await _check_key(self, api_key, base_url)
            if error:
                errors["base"] = error
            else:
                self._access = access
                self._data = {CONF_API_KEY: api_key, CONF_BASE_URL: base_url}
                return await self.async_step_incoming()

        schema: dict[Any, Any] = {vol.Required(CONF_API_KEY): PASSWORD}
        if self.show_advanced_options:
            schema[vol.Optional(CONF_BASE_URL, default=DEFAULT_BASE_URL)] = URL
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(schema),
            errors=errors,
            description_placeholders={"dashboard_url": "https://app.simline.dev"},
        )

    async def async_step_incoming(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create the Simline webhook for incoming texts, if the key and network allow it."""
        assert self._access is not None
        webhook_id = webhook.async_generate_id()
        url, cloudhook = await async_webhook_url(self.hass, webhook_id)
        self._data[CONF_WEBHOOK_ID] = webhook_id
        self._data[CONF_CLOUDHOOK] = cloudhook
        self._webhook_url = url

        if url is not None and self._access.webhooks:
            client = SimlineClient(
                async_get_clientsession(self.hass),
                self._data[CONF_API_KEY],
                self._data[CONF_BASE_URL],
            )
            try:
                created = await client.create_webhook(
                    url, WEBHOOK_EVENTS, "Home Assistant"
                )
            except (SimlineApiError, SimlineConnectionError) as err:
                _LOGGER.warning(
                    "Could not create the Simline webhook for %s: %s", url, err
                )
                self._rejected = getattr(err, "message", str(err))
            else:
                self._data[CONF_SIMLINE_WEBHOOK_ID] = created["id"]
                self._data[CONF_WEBHOOK_SECRET] = created["secret"]
                return self.async_create_entry(title="Simline", data=self._data)
        return await self.async_step_webhook_manual()

    async def async_step_webhook_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Explain how to add the webhook in the dashboard; the secret is optional."""
        errors: dict[str, str] = {}
        if user_input is not None:
            secret = (user_input.get(CONF_WEBHOOK_SECRET) or "").strip()
            if secret and not secret.startswith("whsec_"):
                errors[CONF_WEBHOOK_SECRET] = "invalid_secret"
            else:
                data = dict(self._data)
                if secret:
                    data[CONF_WEBHOOK_SECRET] = secret
                return self.async_create_entry(title="Simline", data=data)

        url = self._webhook_url or (
            "https://<your-home-assistant-address>"
            + webhook.async_generate_path(self._data[CONF_WEBHOOK_ID])
        )
        return self.async_show_form(
            step_id="webhook_manual",
            data_schema=vol.Schema({vol.Optional(CONF_WEBHOOK_SECRET): PASSWORD}),
            errors=errors,
            description_placeholders={
                "webhook_url": url,
                "reason": self._rejected or "-",
                "dashboard_url": "https://app.simline.dev",
            },
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The key stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new key."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            _, error = await _check_key(
                self, api_key, entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL)
            )
            if error:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_KEY: api_key}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_KEY): PASSWORD}),
            errors=errors,
        )


class RecipientSubentryFlow(ConfigSubentryFlow):
    """Add or edit a person to text (one notify entity each)."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a recipient."""
        return await self._form("user", user_input, None)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Edit a recipient."""
        return await self._form(
            "reconfigure", user_input, self._get_reconfigure_subentry()
        )

    async def _form(
        self, step_id: str, user_input: dict[str, Any] | None, current: Any
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                number = normalize_number(user_input[CONF_PHONE_NUMBER])
            except vol.Invalid:
                errors[CONF_PHONE_NUMBER] = "invalid_number"
            else:
                title = user_input[CONF_NAME].strip()
                data = {CONF_PHONE_NUMBER: number}
                if sender := (user_input.get(CONF_FROM) or "").strip():
                    data[CONF_FROM] = sender
                if current is None:
                    return self.async_create_entry(title=title, data=data)
                return self.async_update_and_abort(
                    self._get_entry(), current, title=title, data=data
                )
        defaults: dict[str, Any] = user_input or {}
        if current is not None and user_input is None:
            defaults = {
                CONF_NAME: current.title,
                CONF_PHONE_NUMBER: current.data[CONF_PHONE_NUMBER],
                CONF_FROM: current.data.get(CONF_FROM, ""),
            }
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_NAME, default=defaults.get(CONF_NAME, vol.UNDEFINED)
                ): str,
                vol.Required(
                    CONF_PHONE_NUMBER,
                    default=defaults.get(CONF_PHONE_NUMBER, vol.UNDEFINED),
                ): TEL,
                vol.Optional(
                    CONF_FROM,
                    description={"suggested_value": defaults.get(CONF_FROM) or None},
                ): str,
            }
        )
        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)
