"""Constants for the Simline integration."""

from __future__ import annotations

import re
from typing import Final

DOMAIN: Final = "simline"

DEFAULT_BASE_URL: Final = "https://api.simline.dev"

CONF_BASE_URL: Final = "base_url"
CONF_WEBHOOK_ID: Final = "webhook_id"
CONF_WEBHOOK_SECRET: Final = "webhook_secret"
CONF_SIMLINE_WEBHOOK_ID: Final = "simline_webhook_id"
CONF_CLOUDHOOK: Final = "cloudhook"

# Recipient subentries (one notify entity each).
SUBENTRY_RECIPIENT: Final = "recipient"
CONF_PHONE_NUMBER: Final = "phone_number"
CONF_FROM: Final = "from"

# Service.
SERVICE_SEND_SMS: Final = "send_sms"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_TO: Final = "to"
ATTR_MESSAGE: Final = "message"
ATTR_FROM: Final = "from"
ATTR_CHANNEL: Final = "channel"
CHANNELS: Final = ["sms", "imessage", "sms_or_imessage"]

# Event fired for every incoming text.
EVENT_MESSAGE_RECEIVED: Final = "simline_message_received"

# Webhook events the integration subscribes to.
WEBHOOK_EVENTS: Final = ["message.received", "device.online", "device.offline"]
SIGNATURE_HEADER: Final = "Simline-Signature"
SIGNATURE_TOLERANCE_SECONDS: Final = 300
# Event ids remembered for deduplication (delivery is at least once).
DEDUPE_SIZE: Final = 256

# Presence values a device.* webhook can carry.
PRESENCE_STATES: Final = ["connected", "unreachable", "unpaired"]

# Simline's own limits: E.164 numbers, 1-1600 characters per text.
E164_RE: Final = re.compile(r"^\+[1-9]\d{6,14}$")
MAX_BODY_LENGTH: Final = 1600

SIGNAL_MESSAGE_RECEIVED: Final = "simline_message_received_{}"
SIGNAL_PRESENCE: Final = "simline_presence_{}"

STORAGE_VERSION: Final = 1
STORAGE_KEY: Final = "simline.{}"
