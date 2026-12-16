"""Fixtures for the notification hub tests.

`world(org)` builds one school: a section with a class teacher, a student (first name Aarav),
a principal and an accountant, and `world.guardian(...)` adds guardians. The clock is pinned to
Wednesday 2026-12-16 10:00 IST (school open, inside the message window); `at(...)` jumps.
"""
import itertools
from datetime import datetime, timedelta, timezone as dt_tz
from zoneinfo import ZoneInfo

import pytest

from academics.models import Parent, StudentParent
from notifications.hub import clock, engine
from notifications.hub.adapters import MockProvider
from notifications.models import HubSettings, NotificationDelivery
from tests.bugfix.acad_people_helpers import make_section, make_student
from tests.bugfix.conftest import anon_client, make_client, org_a, org_b  # noqa: F401

IST = ZoneInfo('Asia/Kolkata')
NOW = datetime(2026, 12, 16, 10, 0, tzinfo=IST).astimezone(dt_tz.utc)   # Wednesday, school open
_n = itertools.count(1)


def ist(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=IST).astimezone(dt_tz.utc)


@pytest.fixture(autouse=True)
def hub_env(settings):
    settings.NOTIFY_PROVIDER = 'mock'
    MockProvider.reset()
    clock.set_now(NOW)
    yield
    clock.reset()
    MockProvider.reset()


def tick(seconds=0, at=None):
    """Move the clock (or jump to `at`) and run one worker pass."""
    if at is not None:
        clock.set_now(at)
    elif seconds:
        clock.advance(seconds)
    return engine.run_once()


def enable_hub(org, **kw):
    kw.setdefault('assume_consent_for_transactional', True)
    row, _ = HubSettings.all_objects.update_or_create(organization=org, defaults={'enabled': True, **kw})
    return row


def sent(channel=None):
    return [s for s in MockProvider.sent if channel is None or s['channel'] == channel]


def deliveries(event, channel=None, **kw):
    qs = NotificationDelivery.all_objects.filter(event=event, **kw)
    return qs.filter(channel=channel) if channel else qs


class World:
    def __init__(self, org, make_client_fn):
        self.org, self._mk = org, make_client_fn
        self.section = make_section(org)
        self.student = make_student(org, self.section)
        self.student.first_name = 'Aarav'
        self.student.save()
        self.teacher = make_client_fn(org, 'school_staff')
        self.section.class_teacher = self.teacher.profile
        self.section.save()
        self.principal = make_client_fn(org, 'school_admin')
        self.accountant = make_client_fn(org, 'accountant')

    def guardian(self, primary=True, emergency=False, priority=0, portal=True, phone=None, login=True,
                 end_date=None, student=None, **link_kw):
        n = next(_n)
        client = self._mk(self.org, 'parent') if login else None
        parent = Parent.all_objects.create(
            organization=self.org, user_profile=client.profile if client else None, first_name='Par',
            last_name=f'G{n}', relation='mother', email=f'g{n}@example.com', phone=phone or f'98{n:08d}',
            address_line1='x', city='c', state='s', postal_code='1')
        link = StudentParent.objects.create(
            student=student or self.student, parent=parent, is_primary=primary, is_emergency_contact=emergency,
            priority=priority, portal_access=portal, end_date=end_date, **link_kw)
        parent.link, parent.client = link, client
        return parent


@pytest.fixture
def world(org_a, make_client):
    enable_hub(org_a)
    return World(org_a, make_client)


@pytest.fixture
def world_b(org_b, make_client):
    enable_hub(org_b)
    return World(org_b, make_client)
