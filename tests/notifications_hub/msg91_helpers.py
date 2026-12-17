"""Shared helpers for the MSG91 tests: recorded fixtures, a fake HTTP layer, approved template maps."""
import json
from pathlib import Path

FIXTURES = Path(__file__).parent / 'fixtures'
KEY = 'AUTHKEY-SECRET-123456'
SECRET = 'whsec-shared-secret'
PARENT_PHONE = '9876500001'
PARENT_MSISDN = '919876500001'


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding='utf-8'))


class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        if isinstance(self._body, (dict, list)):
            return self._body
        raise ValueError('not json')


class FakeHTTP:
    """Stands in for requests.post. Items are fixture dicts ({'status', 'body'}) or exceptions to raise;
    the last item repeats."""

    def __init__(self, *items):
        self.items, self.calls = list(items), []

    def __call__(self, url, json=None, headers=None, timeout=None):
        self.calls.append({'url': url, 'json': json, 'headers': headers, 'timeout': timeout})
        item = self.items[min(len(self.calls), len(self.items)) - 1]
        if isinstance(item, Exception):
            raise item
        return FakeResponse(item['status'], item['body'])


def configure_msg91(settings, test_mode=True, numbers=(PARENT_PHONE,)):
    settings.NOTIFY_PROVIDER = 'msg91'
    settings.MSG91_AUTH_KEY = KEY
    settings.MSG91_SENDER_ID = 'KAKSHA'
    settings.MSG91_DLT_ENTITY_ID = '1101000000000012345'
    settings.MSG91_WHATSAPP_NUMBER = '919800000000'
    settings.MSG91_VOICE_CALLER_ID = '918000000000'
    settings.MSG91_WEBHOOK_SECRET = SECRET
    settings.NOTIFY_PROVIDER_TEST_MODE = test_mode
    settings.NOTIFY_TEST_NUMBERS = list(numbers)
    settings.NOTIFY_COST_VOICE_PER_MIN = '1.00'


def approve_templates(channels=('whatsapp', 'sms', 'voice'), languages=('en', 'hi'), events=None):
    """Create the catalog rows and approve the selected ones (with provider ids)."""
    from notifications.hub import templatemap
    from notifications.models import MessageTemplateMap
    templatemap.sync_from_catalog()
    qs = MessageTemplateMap.objects.filter(channel__in=channels, language__in=languages)
    if events:
        qs = qs.filter(event_type__in=events)
    for row in qs:
        row.approval_status = 'approved'
        row.provider_template_id = f'MSG91-{row.event_type}-{row.channel}-{row.language}'
        row.dlt_template_id = f'DLT-{row.event_type}-{row.channel}-{row.language}'
        row.save()


class AutoHTTP:
    """A MSG91 stand-in: every call succeeds with a fresh provider id unless its channel is listed in ``fail``
    (channel -> fixture item). ``calls`` records (channel, json)."""
    URLS = {'sms': 'flow', 'whatsapp': 'whatsapp', 'voice': 'voice'}

    def __init__(self, fail=None):
        self.calls, self.fail, self.n = [], dict(fail or {}), 0

    def __call__(self, url, json=None, headers=None, timeout=None):
        channel = 'sms' if '/flow/' in url else 'whatsapp' if 'whatsapp' in url else 'voice'
        self.calls.append((channel, json))
        if channel in self.fail:
            item = self.fail[channel]
            return FakeResponse(item['status'], item['body'])
        self.n += 1
        if channel == 'whatsapp':
            return FakeResponse(200, {'status': 'success', 'request_id': f'wa-{self.n}'})
        return FakeResponse(200, {'type': 'success', 'message': f'{channel}-{self.n}'})

    def of(self, channel):
        return [j for c, j in self.calls if c == channel]
