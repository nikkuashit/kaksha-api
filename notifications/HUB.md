# Notification Hub (Wave 1)

One place every feature sends through. Features call `publish()`; a cron worker does the sending, holding,
retrying and escalating. Plan: `docs/NOTIFICATION_PLAN.md` (sections 3, 4, 6, 10, 13).

Everything is **OFF** until `HubSettings.enabled` is true for the school. While off, fees, absence and bus alerts
behave exactly as before (legacy path). `hub_enabled(org)` also honours the `notifications` plan feature when it
exists in `tenants.features.FEATURE_KEYS`.

## Architecture

```
feature  --publish(event_type, student, payload)-->  NotificationEvent (+ ladder snapshot, severity)
                                                      |  step 0 -> NotificationDelivery rows (one per recipient x channel)
cron: manage.py process_notifications --once          v
   1. send due deliveries   consent -> school hours / message window -> caps -> render -> adapter.send
   2. escalate              settled deliveries past escalate_after -> repeat step / next step / CallTask
   3. call tasks            unresolved CallTask past escalate_after -> next step
webhooks / acknowledge  -->  engine.apply_status_update / acknowledge_event (stops everything)
```

Modules (all under `notifications/hub/` unless noted):

| File | Role |
|---|---|
| `notifications/models_hub.py` | models, `record_usage()` |
| `catalog.py` | event registry, default ladders, `publish()` |
| `policy.py` | effective policy (defaults + school override), guardrail validation |
| `recipients.py` | guardian/staff resolution, consent, language |
| `engine.py` | `create_event`, worker `run_once`, escalation, acknowledgement, status webhooks, test send |
| `render.py`, `texts.py` | templates (English + Hindi), sanitising, length limits |
| `adapters/` | `base.py` interface, `internal.py` (in-app, push), `providers.py` (console, mock) |
| `hours.py` | school hours, message window, day/month boundaries |
| `tokens.py` | signed ack tokens |
| `clock.py` | injectable clock (`set_now`, `advance`, `reset`) used by tests |
| `leave.py` | pluggable "approved leave on this day" check (no student-leave model exists yet) |
| `views.py`, `urls.py` | API under `/notifications/hub/` |

Key rules implemented:

* **Recipients**: only `StudentParent` links that are not end-dated, student not soft-deleted, guardian active and
  not deleted, same school. Severity 5 contacts every emergency contact in `priority` order (falls back to all
  linked guardians if none is flagged); severity 1-4 contacts the primary guardian plus guardians with portal
  access. In-app/push need portal access and a login. Two guardians sharing a phone get one message. Rechecked at
  send time (a link can end after publishing).
* **Consent**: in-app/push yes unless opted out. WhatsApp/SMS/voice: `opted_in` yes, `opted_out` never (STOP is
  always respected, even for severity 5), no row -> `HubSettings.assume_consent_for_transactional` (default
  **False**: the school must turn it on once its admission form collects consent).
* **Hours**: voice only inside `SchoolHours` on working days, otherwise `held` until the next opening. WhatsApp/SMS
  outside the message window (07:00-21:00 local) are held to the next window start, except severity 5.
* **Caps**: `daily_cap_per_channel` and `monthly_cost_cap` hold (never drop) non-critical sends and alert the
  school admins (also a warning at `alert_threshold_percent`). Severity 5 always goes out. Test sends never count.
* **Dedupe**: one event per (type, student, subject_key) inside the event's window; plus per-recipient dedupe on
  (type, student, subject_key, recipient, channel).
* **Acknowledgement** is event-wide: staff button, signed link, provider "press 1", completing a call task as
  "reached", or the parent opening the in-app notice. It cancels queued/held deliveries and open call tasks.
* **Audit**: every state change writes an `AuditLog` row (`notify_*`) with ids, channel, status, codes only; never
  phone numbers, names or message text. Deliveries keep a masked contact (`******3210`) and an error code.
* **Usage**: every send does `record_usage(org, channel, event_type, cost)` (single `UPDATE ... F()+n`, atomic).

## Event catalog

| event_type | sev | channels with templates | audience | dedupe window | required payload |
|---|---|---|---|---|---|
| `fee_due_soon` | 2 | in_app, push, whatsapp, sms | guardians | 24h | amount, due_date |
| `fee_overdue` | 2 (4 when `days_overdue` >= 10) | in_app, push, whatsapp, sms, voice | guardians | 24h | amount, days_overdue |
| `bus_arriving` | 3 | push, whatsapp, sms | guardians (honours `BusNotificationPreference`) | 1h | stop |
| `child_absent_no_leave` | 5 (min 5) | in_app, push, whatsapp, sms, voice | emergency contacts | 20h | date |
| `child_absent_with_leave_info` | 2 (no call) | in_app, push, whatsapp, sms | guardians | 20h | date |
| `circular_published` | 1 | in_app, push | guardians | 24h | circular_title |
| `exam_result_published` | 1 | in_app, push | guardians | 24h | exam_name (never marks) |
| `fee_receipt` | 1 | in_app, push | guardians | 1h | amount, receipt_no |
| `pickup_delay` | 3 (min 2) | push, whatsapp, sms | guardians | 2h | - |
| `emergency_broadcast` | 5 (min 5) | in_app, push, whatsapp, sms, voice | emergency contacts | 1h | message |

Payload keys that look sensitive (mark, score, grade, medical, health, counsel, remark, password, otp, token...)
are rejected by `publish()`. The optional `payload['inapp']` dict (title, body, event_type, related_model,
related_object_id, data, metadata, priority) lets a legacy sender keep its exact in-app/push text.

## Default ladders

Each step: `{"channels": [...], "wait_seconds": n, "require_ack": bool, "repeat": n?, "assign_role": role?}`.
`call_task` is a pseudo-channel (a step with only that creates a `CallTask`). The wait runs from when the step's
messages were actually sent. A step is left when its goal is met (a WhatsApp/SMS/voice message `delivered`, or the
event acknowledged for `require_ack` steps); otherwise the step repeats (`repeat`) or the next one is issued. A
failed or skipped (no consent/no phone) external delivery escalates immediately.

| Sev | Steps |
|---|---|
| 1 | in_app + push |
| 2 | in_app + push + whatsapp, wait 10 min -> sms (only if whatsapp not delivered) |
| 3 | whatsapp + push, wait 2 min -> sms |
| 4 | in_app + push + whatsapp + sms (wait 24h, ack) -> voice (wait 24h, ack) -> call task (fee desk for fee events) |
| 5 | in_app + push + whatsapp + sms + voice now (wait 10 min, ack) -> voice again (x2 attempts, 10 min) -> call task class teacher (15 min) -> call task principal |

Guardrails (`policy.validate_policy`): a severity-5 event cannot be disabled, lowered, have calls disallowed, or lose
whatsapp + sms + voice + call task (first step must send whatsapp + sms and require ack). Channels must have a
template for the event. At most 6 steps, waits up to 7 days, repeat 1-5, call-task steps stand alone.
If no class teacher is assigned the class-teacher task goes to the principal (and says so).

## API (`/notifications/hub/`, JSON, all school-scoped, throttled)

Roles: **admin** = school_admin (a group owner/viewer acting in a member school counts as admin, viewers read-only);
**staff** = school_admin, school_staff, accountant, clerk; **parent** = their own guardian record only.

| Endpoint | Who | Notes |
|---|---|---|
| `GET/PATCH settings/` | admin | HubSettings + nested `hours` |
| `GET/PATCH policies/` | admin | list = defaults merged with overrides + `catalog`; PATCH is a map keyed by event type, all or nothing |
| `GET/PATCH policies/<event_type>/` | admin | `{"reset": true}` removes the override; 400 with `errors` on guardrail failures |
| `GET usage/?period=YYYY-MM` | admin | per channel counts, est. cost, caps, % used |
| `GET events/?student=<id>` | admin; class teacher for their students | timeline with deliveries |
| `POST deliveries/<id>/acknowledge/` | staff | acknowledges the whole event |
| `GET/POST ack/<token>/` | public | GET = confirm page (does not acknowledge), POST acknowledges; 404 bad, 410 expired/used |
| `GET call-tasks/?status=&mine=` | staff | admin sees all; others see their own + their role's unassigned queue |
| `POST call-tasks/<id>/claim/ \| complete/ \| reassign/` | staff (reassign: admin) | complete needs `notes`; `outcome` reached (acknowledges) / unreachable (escalates now) / other |
| `GET/PATCH me/preferences/` | parent | language, preferred_channels, consents |
| `POST test-send/` | admin | to the admin's own profile phone; counts to usage, not caps |
| `POST webhooks/<provider>/` | provider | signature checked by the adapter; unknown provider 404, bad signature 403 |

Examples.

```jsonc
// GET /notifications/hub/settings/
{"enabled": true, "daily_cap_per_channel": {"whatsapp": 500, "sms": 300}, "monthly_cost_cap": "1500.00",
 "alert_threshold_percent": 80, "assume_consent_for_transactional": false, "default_language": "",
 "hours": {"working_weekdays": [0,1,2,3,4,5], "open_time": "08:00:00", "close_time": "15:00:00",
           "timezone": "Asia/Kolkata", "closed_dates": ["2026-12-25"],
           "message_window_start": "07:00:00", "message_window_end": "21:00:00"},
 "provider": "console", "languages": {"en": "English", "hi": "Hindi"}}

// PATCH /notifications/hub/policies/fee_due_soon/
{"ladder": [{"channels": ["whatsapp"], "wait_seconds": 300, "require_ack": false},
            {"channels": ["sms"], "wait_seconds": 0, "require_ack": false}], "enabled": true}
// 400 for a critical event losing its calls
{"detail": "Invalid policy.", "errors": ["A critical event must keep these channels: ['voice', 'call_task'] ..."]}

// GET /notifications/hub/usage/?period=2026-12
{"period": "2026-12", "total_est_cost": "12.4000", "monthly_cost_cap": "1500.00", "monthly_percent_used": 0.8,
 "channels": [{"channel": "whatsapp", "count": 31, "est_cost": "10.8500", "daily_cap": 500, "sent_today": 4,
               "daily_percent_used": 0.8}, ...],
 "by_event": [{"event_type": "bus_arriving", "channel": "whatsapp", "count": 31, "est_cost": "10.8500"}]}

// GET /notifications/hub/events/?student=<uuid>
{"results": [{"id": "...", "event_type": "child_absent_no_leave", "severity": 5, "created_at": "...",
              "acknowledged_at": null, "acknowledged_via": "",
              "deliveries": [{"id": "...", "channel": "whatsapp", "status": "sent", "contact_masked": "******5678",
                              "guardian": "Par G1", "error_code": "", "attempt": 1, "ladder_step": 0,
                              "sent_at": "...", "escalate_after": "..."}]}]}

// POST /notifications/hub/call-tasks/<id>/complete/
{"notes": "Spoke to mother, child is ill", "outcome": "reached"}

// PATCH /notifications/hub/me/preferences/
{"language": "hi", "preferred_channels": ["whatsapp"], "consents": {"sms": "opted_out"}}

// POST /notifications/hub/webhooks/mock/   (header X-Mock-Signature: hex HMAC-SHA256 of the body)
{"updates": [{"provider_id": "mock-7", "status": "delivered"},
             {"provider_id": "mock-9", "kind": "ack"},
             {"kind": "optout", "phone": "+919876543210", "channel": "whatsapp"}]}
```

## Running it

```
* * * * * cd /path/to/kaksha-api && .venv/bin/python manage.py process_notifications --once
```

`--loop N` repeats every N seconds, `--batch`, `--org <slug>`. A `WorkerLock` row (compare-and-set UPDATE with a
5 minute TTL) makes overlapping runs a no-op. In-app deliveries are written immediately at `publish()` time; every
other channel waits for the worker (up to a minute). Sending is at-least-once: a crash between the provider call and
the commit can repeat one send, so adapters should pass `delivery.id` to providers as the idempotency key.

Settings: `NOTIFY_PROVIDER` = `console` (default; logs masked lines) | `mock` (tests) | later `aggregator`;
`NOTIFY_ACK_BASE_URL` = public API origin used for acknowledgement links in messages (without it links are relative,
dev only); `NOTIFY_COSTS` = optional per-channel rupee estimates; throttle scopes `notify_hub`, `notify_test_send`,
`notify_webhook`, `notify_ack`.

## How to add an event

1. Add an `EventSpec` to `CATALOG` in `catalog.py` (severity, `templates` = channel -> template key, required
   payload, audience, dedupe hours, optional `severity_fn`, `subject_key_fn`, `recipient_filter`).
2. Add English **and** Hindi text per channel group (`app`, `whatsapp`, `sms`, `voice`) in `texts.py`. No marks,
   medical or counselling content; first name only. Keep SMS short (160 characters after variable caps).
3. Call `publish('my_event', student=..., payload={...}, organization=org)` from the feature, behind
   `if hub_enabled(org):` when the feature has a legacy path. Pass `subject_key` if "same event" is not "same day".
4. Add a test next to `tests/notifications_hub/`.

## How to add a provider adapter (Wave 2)

1. Subclass `ChannelAdapter` (`adapters/base.py`); constructor takes the channel. Implement
   `send(delivery, rendered, contact) -> SendResult(ok, provider_id, error_code, retriable)` (use
   `rendered.template_name` and `rendered.variables` for WhatsApp/DLT templates, `delivery.id` as idempotency key;
   never log `rendered.body` or raw provider responses), `verify_webhook(request)` (provider signature),
   `parse_status_webhook(request) -> [StatusUpdate(provider, provider_id, status, error_code, kind, phone,
   channel)]` (`kind` = status | ack | optout), and optionally `estimate_cost`. Set `name` (stored on deliveries) and
   `supports_webhooks = True`.
2. `register_provider('aggregator', AggregatorProvider)` (e.g. in `notifications/apps.py` `ready()`), then set
   `NOTIFY_PROVIDER=aggregator`. Webhook URL: `/notifications/hub/webhooks/aggregator/`.
3. Map `template_key` + language to the approved provider template names (the default name is
   `kaksha_<event>_<channel>_<lang>`), and register DLT/Meta templates for every text in `texts.py`.
4. Test with `tests/notifications_hub/` patterns (MockProvider is the reference implementation).

## Not done in Wave 1 (TODO)

* Hooks for `circular_published` and `exam_result_published`: need a school-wide fan-out (one event per student of
  the audience) and the legacy FCM topic path to be left alone; catalog, texts and ladders exist, no feature calls them.
  `fee_receipt` and `pickup_delay` likewise have no publisher yet (the receipt/pickup flows are separate features).
* Student leave model: `leave.has_approved_leave` always answers "no leave" until a checker is registered.
* Real WhatsApp/SMS/voice providers, DLT/Meta template mapping, delivery receipts from a real provider.
* Inbound WhatsApp assistant (Wave 3); `ProviderAccount` / `MessageTemplateMap` tables from plan section 6.
* Web screens (settings, policy matrix, usage, call-task queue, parent preferences).
* Pricing engine reads `UsageLedger` (organization, period, channel, count, est_cost).

## Twilio (`NOTIFY_PROVIDER=twilio`)

One Twilio account carries WhatsApp, SMS and voice. Code: `adapters/twilio_adapter.py` (sends through the official `twilio` package, plus our safety rules) and
`adapters/twilio_config.py` (SDK arguments, error codes, TwiML through the package's builders, webhook parsing). Settings: `TWILIO_ACCOUNT_SID`,
`TWILIO_AUTH_TOKEN`, `TWILIO_SMS_FROM` or `TWILIO_MESSAGING_SERVICE_SID`, `TWILIO_WHATSAPP_FROM`,
`TWILIO_VOICE_FROM`, `TWILIO_WEBHOOK_BASE_URL` (falls back to `NOTIFY_ACK_BASE_URL`). Test mode and
`NOTIFY_TEST_NUMBERS` work exactly as for MSG91; the health screen shows which settings each channel still needs.

How templates map (Admin > Notification hub > templates, `MessageTemplateMap`):

* **WhatsApp**: create each template as a Twilio *Content template* (type text, numbered variables `{{1}}..`),
  submit it for WhatsApp approval, then paste its `HX...` Content SID into *provider template id* and mark approved.
  Variables are sent in the order of `rendered.variables`.
* **SMS (India)**: sent as plain text, so the rendered text must match the DLT-registered template. Register the
  entity, header and templates on the DLT portal, link them to the Twilio account/Messaging Service, and store the
  DLT template id in *provider template id* (the hub only sends SMS rows that have one).
* **Voice**: text-to-speech with `<Gather>`; digit 1 acknowledges, 2 asks the school to call. Twilio posts the digit to
  `/notifications/hub/webhooks/twilio/?kind=gather&lang=..` and the API answers with TwiML. Talk time comes from the
  status callback (`CallDuration`) and is metered in whole minutes. Indian caller-ID rules apply: use a verified or
  Twilio-supplied number and confirm with Twilio that it can be shown to Indian mobiles.

Webhook: Twilio calls `https://<api-host>/notifications/hub/webhooks/twilio/` and signs the exact URL
(`X-Twilio-Signature`, HMAC-SHA1 with the auth token). The API rejects everything unsigned, and also when the token or
base URL is unset. The base URL must be the public https origin Twilio actually calls (mind proxies and trailing
slashes), or every callback will fail with 403. Inbound WhatsApp/SMS `STOP` is recorded as an opt-out; set the
WhatsApp sender's "incoming message" webhook to the same URL.

### Twilio go-live checklist

Quick check from the server (no sign-in needed): `python manage.py send_test_notification --check-only` lists which channels are
ready (names of missing settings only), then `python manage.py send_test_notification voice +91XXXXXXXXXX` (or `whatsapp`, `sms`) sends
one test through the same code as the app. Test mode still applies: the number must be in `NOTIFY_TEST_NUMBERS`.

1. Trial/sandbox first: join the WhatsApp sandbox from the test phone, set `NOTIFY_PROVIDER=twilio`, keep
   `NOTIFY_PROVIDER_TEST_MODE=True`, put the phone in `NOTIFY_TEST_NUMBERS`, press "send test" for each channel.
2. Compare real responses and callbacks with `twilio_config.py`; adjust only that file (shapes were written from the
   documentation and are verified only against recorded fixtures and Twilio's published signature example).
3. Production sender: WhatsApp Business sender registered through Twilio (Meta Business verification, display name,
   templates approved), DLT registration for SMS, caller id for voice. Texts: `docs/NOTIFICATION_TEMPLATES.md`.
4. Turn test mode off only after all three channels pass, then enable the hub for the pilot school.

## Follow-ups added in December 2026

* **Call task outcomes**: `reached`, `no_answer`, `wrong_number`, `promised_to_pay`, `other` are stored as chosen
  (`unreachable` remains valid for older rows). `reached` acknowledges the event; `no_answer`, `wrong_number` and
  `unreachable` move the task up its ladder; the others close it without either.
* **Masked numbers**: `GET /call-tasks/` and every task action return masked numbers (`phone_masked: true`). The full
  number(s) of an OPEN task come only from `POST /call-tasks/<id>/reveal/`, visible to the people who can see the task,
  and every call writes a `call_task_reveal` audit row (a closed task answers 409).
* **Public confirm link as JSON**: `GET /ack/<token>/` with `Accept: application/json` returns
  `{state: 'ready', school_name, child_first_name}` (first name only, never acknowledges) or 404 / 410 with
  `{detail: 'Link invalid|expired|used.'}`. A plain browser visit still gets the HTML page.
* **Policy previews**: the policy catalog carries `previews: {en, hi}`, the real SMS/WhatsApp/app text from `texts.py`
  filled with example values (`catalog.PREVIEW_SAMPLES`), so the screen cannot drift from what is sent.
* **`pickup_delay`**: the worker (`engine.run_once`) calls `publishers.scan_pickup_delays`. For every trip in progress
  today (the school's local day) it looks at each stop with an expected time (`RouteStop.pickup_time` / `drop_time`)
  that has no logged arrival and that the bus has not already passed. More than `NOTIFY_PICKUP_DELAY_MINUTES`
  (default 10) and at most 3 hours late: the guardians of that stop's students are told, once per student and stop.
* **Message templates API** (platform owner only): `GET /templates/`, `PATCH /templates/<id>/`, `POST /templates/sync/`.
  The text is read-only; only the provider ids, the status and notes change, and approval needs the id the channel needs.
