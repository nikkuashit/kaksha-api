"""A chain owner reads a member school's usage through the existing group access; a viewer cannot write."""
import pytest

from notifications.hub import publish
from notifications.models import HubSettings
from tests.groups.conftest import (  # noqa: F401
    g1, g1a, g1b, g2, g2a, group_client, make_group_user, solo,
)
from tests.notifications_hub.conftest import World, hub_env, tick  # noqa: F401
from tests.bugfix.conftest import anon_client, make_client, org_a, org_b  # noqa: F401

pytestmark = pytest.mark.django_db
B = '/notifications/hub'


def test_group_owner_reads_usage_and_viewer_cannot_change_settings(g1a, g1b, g2a, group_client, make_client):
    HubSettings.all_objects.create(organization=g1a, enabled=True, assume_consent_for_transactional=True)
    w = World(g1a, make_client)
    w.guardian()
    publish('bus_arriving', student=w.student, payload={'stop': 'X'}, organization=g1a)
    tick()
    owner = group_client(g1a.group, 'owner', slug=g1a.slug)
    r = owner.get(f'{B}/usage/')
    assert r.status_code == 200
    assert [c for c in r.json()['channels'] if c['channel'] == 'whatsapp'][0]['count'] == 1
    viewer = group_client(g1a.group, 'viewer', slug=g1a.slug)
    assert viewer.get(f'{B}/usage/').status_code == 200
    assert viewer.patch(f'{B}/settings/', {'enabled': False}, format='json').status_code == 403
    assert HubSettings.all_objects.get(organization=g1a).enabled is True
    # a chain school the owner does not belong to is out of reach
    assert group_client(g1a.group, 'owner', slug=g2a.slug).get(f'{B}/usage/').status_code in (403, 404)
