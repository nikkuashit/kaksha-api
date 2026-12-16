"""A request body over Django's size limit must be a 400, never a 500 (newer DRF lets the exception escape)."""
import pytest
from django.core.exceptions import RequestDataTooBig, TooManyFieldsSent
from rest_framework.test import APIRequestFactory

from kaksha.exception_handler import api_exception_handler

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('exc', [RequestDataTooBig('too big'), TooManyFieldsSent('too many')])
def test_handler_maps_oversize_to_400(exc):
    request = APIRequestFactory().post('/x/')
    response = api_exception_handler(exc, {'request': request})
    assert response.status_code == 400 and 'too large' in response.data['detail']


def test_oversized_json_body_is_400_at_the_api(org_a, make_client):
    from django.test import override_settings
    admin = make_client(org_a, 'school_admin')
    created = admin.post('/tenants/authorities/', {'name': 'P', 'designation': 'Principal', 'uses': ['report_card']}, format='json')
    assert created.status_code == 201
    with override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=1000):
        r = admin.post(f"/tenants/authorities/{created.json()['id']}/signature/",
                       {'data_url': 'data:image/png;base64,' + 'A' * 5000, 'consent': True}, format='json')
    assert r.status_code == 400 and r.json()['detail']
