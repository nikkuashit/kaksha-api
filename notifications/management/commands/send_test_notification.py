"""python manage.py send_test_notification <voice|whatsapp|sms> <phone> [--check-only]
python manage.py send_test_notification --check-only

Checks the notification hub's provider setup and sends ONE test call or message through the same code the app uses.
It prints which settings are ready (names of missing settings only, never their values), whether test mode would block
the number, and the provider's answer. Nothing is queued: it is a direct send, like the "Send me a test" button, but
needs no sign-in.

  voice     rings the phone and reads a short message (needs no template)
  whatsapp  sends the approved "bus arriving" template (needs the template row marked approved with its HX... id)
  sms       sends the same text as SMS (needs a registered sender)
"""
import uuid
from types import SimpleNamespace

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from notifications.hub import render
from notifications.hub.adapters import get_adapter, mask_contact, provider_name
from notifications.hub.adapters import aggregator, twilio_adapter

CHANNELS = ('voice', 'whatsapp', 'sms')
HINTS = {
    'test_mode_blocked': 'Test mode is on and this number is not in NOTIFY_TEST_NUMBERS (or is written differently).',
    'invalid_phone': 'The number was not understood. Use an Indian mobile such as +919876543210.',
    'not_configured': 'A setting for this channel is missing (see the readiness list above).',
    'sdk_missing': 'The twilio package is not installed: pip install -r requirements.txt',
    'template_not_approved': 'No approved template for this channel. Set the template row to approved with its HX... id in the company console.',
}


class Command(BaseCommand):
    help = 'Check the hub provider setup and send one test call/message (no sign-in needed).'

    def add_arguments(self, parser):
        parser.add_argument('channel', nargs='?', choices=CHANNELS, help='voice, whatsapp or sms')
        parser.add_argument('phone', nargs='?', help='Where to send it, e.g. +919876543210')
        parser.add_argument('--check-only', action='store_true', help='Only check the setup; send nothing.')

    def line(self, ok, label, detail=''):
        mark = self.style.SUCCESS('OK  ') if ok else self.style.ERROR('FAIL')
        self.stdout.write(f'{mark} {label:14} {detail}')

    def handle(self, *args, channel=None, phone=None, check_only=False, **options):
        name = provider_name()
        self.stdout.write(f'  provider: {name}')
        if name not in ('twilio', 'msg91'):
            raise CommandError(f'NOTIFY_PROVIDER is "{name}": nothing real is sent. Set NOTIFY_PROVIDER=twilio in .env and restart.')
        module = twilio_adapter if name == 'twilio' else aggregator
        test_mode = aggregator.is_test_mode()
        numbers = sorted(aggregator.whitelist())
        self.stdout.write(f'  mode: {"TEST (sends only to NOTIFY_TEST_NUMBERS)" if test_mode else "LIVE (sends to real parents)"}')
        self.stdout.write(f'  test numbers: {", ".join(mask_contact(n) for n in numbers) or "none"}')
        if name == 'twilio':
            base = twilio_adapter.webhook_base()
            self.stdout.write(f'  callback base: {base or "NOT SET (TWILIO_WEBHOOK_BASE_URL)"}')
            self.line(bool(base and getattr(settings, 'TWILIO_AUTH_TOKEN', '')), 'callbacks',
                      'signed callbacks can be verified' if base and getattr(settings, 'TWILIO_AUTH_TOKEN', '')
                      else 'set TWILIO_AUTH_TOKEN and TWILIO_WEBHOOK_BASE_URL or every callback is rejected')
        self.stdout.write('')
        readiness = {}
        for ch in CHANNELS:
            missing = module.missing_config(ch)
            readiness[ch] = missing
            self.line(not missing, ch, 'ready' if not missing else f'missing: {", ".join(missing)}')

        if check_only:
            return
        if not channel or not phone:
            raise CommandError('Give a channel and a phone number, or use --check-only. Example: send_test_notification voice +919876543210')
        self.stdout.write('')
        if readiness[channel]:
            raise CommandError(f'{channel} is not ready: set {", ".join(readiness[channel])} in .env and restart.')

        adapter = get_adapter(channel)
        try:
            if channel == 'voice':
                rendered = render.Rendered(channel='voice', language='en', template_key='kaksha_test_send', title='Test',
                                           body='This is a test call from Kaksha. If you can hear this, voice calls are working.')
            else:
                sample = SimpleNamespace(event_type='bus_arriving', payload={'stop': 'Test stop'})
                rendered = render.render(sample, channel, 'en', 'Kaksha', 'Test', enforce_approval=True)
        except render.RenderError:
            raise CommandError(HINTS['template_not_approved'])

        delivery = SimpleNamespace(id=uuid.uuid4(), event=None, recipient=None)
        result = adapter.send(delivery, rendered, phone)
        self.line(result.ok, f'send {channel}', f'to {mask_contact(phone)}')
        if result.ok:
            self.stdout.write(self.style.SUCCESS(
                f'\nAccepted by the provider (id {result.provider_id or "n/a"}). It should arrive in seconds. '
                'In the Twilio console, Monitor > Logs shows what happened next.'))
            return
        code = result.error_code or 'unknown'
        raise CommandError(f'Not sent: {code}. {HINTS.get(code, "See the provider logs for this code.")}')
