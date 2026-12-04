# Simline for Home Assistant

Send SMS alerts from Home Assistant through your own Android phone, and act on the texts it receives.

[Simline](https://simline.dev) turns an Android phone (or an iPhone through a Mac) into an SMS line with an API. This integration connects Home Assistant to it:

- **Notify entities**: one per recipient, so `notify.send_message` texts them.
- **`simline.send_sms` action**: text any number, choose the SIM and the channel, get the message ids back.
- **Incoming texts**: every text your phone receives fires the `simline_message_received` event and updates a *Last received text* sensor.
- **Phone presence**: a sensor per phone (`connected`, `unreachable`, `unpaired`), so you know when alerts can't go out.
- Config flow, re-authentication, diagnostics (secrets and numbers redacted), translations in English, French, Brazilian Portuguese, Arabic and Hebrew.

<!-- TODO(screenshots): capture these on a real install and put them in docs/ (HACS shows them from the README):
  1. docs/config-flow.png: the "Connect Simline" step.
  2. docs/device-page.png: the Simline service device with "Last received text" and a phone's Presence sensor.
  3. docs/add-recipient.png: Add recipient dialog.
  4. docs/send-sms-action.png: simline.send_sms in Developer tools → Actions, with the response.
  5. docs/automation.png: the STATUS reply automation in the editor. -->

## What you need

- A Simline account and the Simline app on an Android phone with a SIM, paired to your account. The phone must stay **on, charged and online**: texts go out from it, not from a server. See [Phone reliability](https://simline.dev/docs/guides/phone-reliability/).
- An API key (dashboard → **Developers → API keys**). Give it the `send` and `read` scopes; a send-only key works for sending but can't set up incoming texts by itself.
- Home Assistant **2026.2** or newer.
- For incoming texts: Home Assistant reachable from the internet over **https**, through [Home Assistant Cloud](https://www.nabucasa.com/) or your own domain (external URL under **Settings → System → Network**). Simline only calls public `https://` addresses. Sending works without this.

## Install

### HACS

<!-- TODO(publish): replace OWNER/REPO once the public repository exists. -->
1. HACS → ⋮ → **Custom repositories** → add `https://github.com/OWNER/REPO`, type **Integration**. (Not needed once it's in the HACS default list.)
2. Search for **Simline**, download it, and restart Home Assistant.

### Manually

Copy `custom_components/simline` into your Home Assistant `config/custom_components/` folder and restart.

## Set up

1. **Settings → Devices & services → Add integration → Simline**, paste the API key.
2. If Home Assistant has a public https address and the key has both scopes, the integration creates the Simline webhook for you (events `message.received`, `device.online`, `device.offline`) and you're done.
3. Otherwise it shows the webhook URL. To receive texts, add that URL in the Simline dashboard (**Developers → Webhooks → Add endpoint**, same three events) and paste the signing secret (`whsec_…`). Leave it empty to only send.
4. Add people to text: on the Simline integration, **Add recipient** (name, number in international format, optionally the SIM to send from). Each one becomes a notify entity such as `notify.maya`.

Removing the integration deletes the webhook it created in Simline.

## Sending

### Notify entity

```yaml
action: notify.send_message
target:
  entity_id: notify.maya
data:
  title: Home        # optional: becomes the first line of the text
  message: Water leak under the sink
```

### `simline.send_sms`

| Field | Required | |
|---|---|---|
| `to` | yes | One number or a list, in international format (`+33612345678`; spaces and dashes are fine). One text per number. |
| `message` | yes | 1 to 1600 characters. Long texts are sent as several SMS parts. |
| `from` | no | The SIM to send from: a SIM id (`sim_…`), that SIM's number, or a phone id (`dev_…`, its default SIM). Default: Simline picks a connected phone. |
| `channel` | no | `sms` (default). `imessage` and `sms_or_imessage` need an iPhone connected through Simline for Mac. |
| `config_entry_id` | no | Only if you set up more than one API key. |

```yaml
action: simline.send_sms
data:
  to:
    - "+33612345678"
    - "+33698765432"
  message: "Power cut at home since {{ now().strftime('%H:%M') }}"
response_variable: sent   # {"messages": [{"id": "msg_…", "to": "+33…", "status": "dispatched", …}]}
```

A refusal (no phone connected, monthly limit reached, the contact replied STOP, …) fails the action with Simline's explanation, so you can see it in the automation trace.

## Receiving

Each incoming text fires `simline_message_received`:

| Key | |
|---|---|
| `from` | The sender's number (or an alphanumeric sender name). |
| `body` | The text. |
| `sim` | SIM slot it arrived on (0, 1, …). |
| `device` | The Simline phone id (`dev_…`). Use it as `from` to reply from the same phone. |
| `channel` | `sms` or `imessage`. |
| `message_id`, `received_at`, `config_entry_id` | |

Requests are checked with the `Simline-Signature` HMAC (and must be less than 5 minutes old); anything unsigned or forged gets `401` and fires nothing. Simline can deliver the same event twice; repeats are ignored.

`sensor.simline_last_received_text` holds the last text (first 255 characters) with `from`, `sim`, `device`, `channel`, `message_id` and `received_at` as attributes.

### Phone presence

A `Presence` sensor appears for each phone after its first `device.online` / `device.offline` event (Simline doesn't expose presence to API keys any other way). `unreachable` means the phone didn't answer a wake-up: texts wait until it comes back. A phone that is merely asleep (Android paused the app, but it wakes when a text is due) stays `connected`.

## Automation examples

These files are in [`examples/`](examples/) and run in the test suite exactly as written.

### Front door opened → SMS

```yaml
# Text Maya when the front door opens.
# Needs: a recipient "Maya" (Settings → Devices & services → Simline → Add recipient),
# which creates notify.maya, and a door sensor binary_sensor.front_door.
alias: "Front door opened: text Maya"
triggers:
  - trigger: state
    entity_id: binary_sensor.front_door
    from: "off"
    to: "on"
actions:
  - action: notify.send_message
    target:
      entity_id: notify.maya
    data:
      title: "Home"
      message: "Front door opened at {{ now().strftime('%H:%M') }}"
mode: single
```

### Text "STATUS" → get a reply

```yaml
# Text STATUS to your Simline phone and get a reply with the state of the house.
# Only numbers in the list get an answer: anyone can text your phone.
alias: "Reply to STATUS texts"
triggers:
  - trigger: event
    event_type: simline_message_received
conditions:
  - condition: template
    value_template: "{{ trigger.event.data.body | trim | upper == 'STATUS' }}"
  - condition: template
    value_template: "{{ trigger.event.data.from in ['+33612345678', '+33698765432'] }}"
actions:
  - action: simline.send_sms
    data:
      to: "{{ trigger.event.data.from }}"
      # Answer from the phone the text arrived on.
      from: "{{ trigger.event.data.device }}"
      message: >-
        Front door: {{ states('binary_sensor.front_door') }}.
        Alarm: {{ states('alarm_control_panel.home') }}.
mode: queued
```

Keep the allowlist: anyone who knows the number can text the phone.

### Warn when the phone is unreachable

```yaml
# Warn in Home Assistant when the Simline phone stops answering (switched off, no battery,
# app stopped). A text would not get through then, so use another channel.
alias: "Simline phone unreachable"
triggers:
  - trigger: state
    entity_id: sensor.pixel_7_presence
    to: "unreachable"
actions:
  - action: persistent_notification.create
    data:
      title: "SMS alerts are down"
      message: >-
        The phone that sends your SMS alerts is unreachable since
        {{ state_attr('sensor.pixel_7_presence', 'changed_at') }}.
        Check that it is on, charged and online.
mode: single
```

## Limits and honest caveats

- The phone does the sending. If it's off, out of battery, without signal or the app has been stopped, texts wait (up to 24 hours) and then fail.
- Texts are one-to-one, sent at a steady pace by the phone. It's for alerts to a few people, not for mass messaging.
- The Free plan includes one phone, 300 sent texts a month and 7 days of message history; received texts aren't counted. A new workspace may also have a lower daily cap during its first weeks (`429 ramp_limit`). See [Billing & limits](https://simline.dev/docs/guides/billing/).
- Your carrier's normal SMS pricing applies to texts the phone sends.

## Privacy

The API key and webhook secret are stored in Home Assistant's config entry. Texts you send and receive pass through Simline's servers (that's how your phone gets them) and are kept according to your plan's history. Diagnostics redact the key, secret, webhook id, phone numbers and message bodies.

## Troubleshooting

- **Incoming texts don't arrive**: in the Simline dashboard, **Developers → Webhooks**, check the endpoint's delivery log. `401` from Home Assistant means the signing secret doesn't match (or the Home Assistant clock is off by more than 5 minutes). An endpoint failing for 3 days is turned off; re-enable it there.
- **`no_device`**: no paired phone is connected or able to send. Open the Simline app on the phone.
- **Templates and numbers**: `{{ trigger.event.data.from }}` renders as a number in Home Assistant and loses its `+`; the integration puts it back, so this works as-is.

## Development

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
```

`tests/test_live_api.py` runs end to end against a real Simline API with a fake phone when `SIMLINE_LIVE_API_URL`, `SIMLINE_LIVE_API_KEY` and `SIMLINE_DEV_PHONE` are set (see the file).

## License

MIT

## Community

- Chat with us and other users on Discord: https://discord.gg/NNa99jE488
- Website and docs: https://simline.dev
- Found a security issue? Email security@simline.dev
