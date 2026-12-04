"""The ``simline.send_sms`` action."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from .api import (
    SimlineApiError,
    SimlineAuthError,
    SimlineConnectionError,
    SimlineForbiddenError,
)
from .const import (
    ATTR_CHANNEL,
    ATTR_CONFIG_ENTRY_ID,
    ATTR_FROM,
    ATTR_MESSAGE,
    ATTR_TO,
    CHANNELS,
    DOMAIN,
    E164_RE,
    MAX_BODY_LENGTH,
    SERVICE_SEND_SMS,
)
from .data import SimlineConfigEntry

_SEPARATORS = re.compile(r"[\s\-().]")


def normalize_number(value: str) -> str:
    """``+33 6 12-34-56-78`` → ``+33612345678``; raises for anything that isn't E.164."""
    number = _SEPARATORS.sub("", str(value))
    if number.startswith("00"):
        number = "+" + number[2:]
    if not E164_RE.match(number):
        raise vol.Invalid(
            f"{value!r} is not a phone number in international format (+…)"
        )
    return number


def number_or_string(value: Any) -> str:
    """Undo Home Assistant's native template types.

    A template that renders ``+33612345678`` (e.g. ``{{ trigger.event.data.from }}``) reaches
    the action as the integer 33612345678: the ``+`` is lost. Integers are always meant as
    international numbers, so the ``+`` is put back.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return f"+{value}"
    return cv.string(value)


SEND_SMS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_TO): vol.All(
            cv.ensure_list, [number_or_string], vol.Length(min=1, max=20)
        ),
        vol.Required(ATTR_MESSAGE): vol.All(
            cv.string, vol.Length(min=1, max=MAX_BODY_LENGTH)
        ),
        vol.Optional(ATTR_FROM): number_or_string,
        vol.Optional(ATTR_CHANNEL): vol.In(CHANNELS),
    }
)


def _entry(hass: HomeAssistant, entry_id: str | None) -> SimlineConfigEntry:
    if entry_id is None:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if len(entries) == 1:
            return entries[0]
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="config_entry_required" if entries else "not_loaded",
        )
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="unknown_config_entry"
        )
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_loaded"
        )
    return entry


async def async_send(
    hass: HomeAssistant,
    entry: SimlineConfigEntry,
    to: str,
    body: str,
    *,
    sender: str | None = None,
    channel: str | None = None,
) -> dict[str, Any]:
    """Send one text, mapping API errors to Home Assistant errors."""
    try:
        return await entry.runtime_data.client.send_message(
            to, body, sender=sender or None, channel=channel
        )
    except SimlineAuthError as err:
        entry.async_start_reauth(hass)
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="invalid_auth"
        ) from err
    except SimlineForbiddenError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="send_refused",
            translation_placeholders={"to": to, "reason": err.message},
        ) from err
    except SimlineApiError as err:
        key = "send_invalid" if err.status == 400 else "send_refused"
        cls = ServiceValidationError if err.status == 400 else HomeAssistantError
        raise cls(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders={"to": to, "reason": err.message},
        ) from err
    except SimlineConnectionError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"error": str(err)},
        ) from err


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register ``simline.send_sms``."""

    async def send_sms(call: ServiceCall) -> ServiceResponse:
        entry = _entry(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
        numbers = []
        for raw in call.data[ATTR_TO]:
            try:
                numbers.append(normalize_number(raw))
            except vol.Invalid as err:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="invalid_number",
                    translation_placeholders={"number": raw},
                ) from err
        messages = []
        for number in dict.fromkeys(numbers):
            message = await async_send(
                hass,
                entry,
                number,
                call.data[ATTR_MESSAGE],
                sender=call.data.get(ATTR_FROM),
                channel=call.data.get(ATTR_CHANNEL),
            )
            messages.append(
                {
                    "id": message.get("id"),
                    "to": number,
                    "status": message.get("status"),
                    "device_id": message.get("deviceId"),
                    "sim": message.get("simSlot"),
                }
            )
        return {"messages": messages}

    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_SMS,
        send_sms,
        schema=SEND_SMS_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
