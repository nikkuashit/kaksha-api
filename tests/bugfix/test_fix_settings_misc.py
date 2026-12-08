"""4.6 (loggers, swagger renderers), 3.12 (aware datetimes), 3.13 (default ordering)."""
import logging
import warnings

import pytest
from django.conf import settings
from django.utils import timezone

pytestmark = pytest.mark.django_db


def test_all_apps_have_a_logger_configured():
    for name in ('conduct', 'houses', 'welfare', 'report_tools', 'onboarding', 'compliance', 'tenants'):
        assert name in settings.LOGGING['loggers'], name
        assert logging.getLogger(name).getEffectiveLevel() <= logging.getLevelName(settings.LOG_LEVEL)


def test_swagger_ui_and_schema_endpoints_render(org_a, make_client):
    c = make_client(org_a, 'super_admin')
    assert settings.SWAGGER_USE_COMPAT_RENDERERS is False
    with warnings.catch_warnings():
        warnings.simplefilter('error', DeprecationWarning)   # the drf_yasg compat warning must be gone
        ui = c.get('/swagger/')
        js = c.get('/swagger.json')
        yml = c.get('/swagger.yaml')
        legacy = c.get('/swagger/?format=openapi')
    assert ui.status_code == 200 and b'swagger' in ui.content.lower()
    assert js.status_code == 200 and b'"paths"' in js.content
    assert yml.status_code == 200 and b'paths:' in yml.content
    assert legacy.status_code == 200 and b'"paths"' in legacy.content
    assert c.get('/redoc/').status_code == 200


def test_swagger_json_route_is_named_and_reversible():
    from django.urls import reverse
    assert reverse('schema-json', kwargs={'format': 'json'}) == '/swagger.json'


def test_models_have_default_ordering():
    from academics.models import AttendanceSettings
    from houses.models import StudentHouse
    from welfare.models import StudentCategory
    for model in (AttendanceSettings, StudentCategory, StudentHouse):
        assert model._meta.ordering, model
        assert 'id' in model._meta.ordering  # a total order, so pages never repeat or skip rows


def test_orderings_apply_to_queries():
    from academics.models import AttendanceSettings
    assert 'ORDER BY' in str(AttendanceSettings.all_objects.all().query)


def test_photo_approval_stores_aware_datetime(org_a, make_client):
    """3.12: approved_at was set with naive datetime.now(); it is timezone-aware now."""
    import inspect
    from academics import views as v
    src = inspect.getsource(v)
    assert 'datetime.now()' not in src
    assert 'photo.approved_at = timezone.now()' in src


def test_no_naive_now_left_in_touched_modules():
    import inspect
    from academics import serializers as ser
    from kaksha import private_files
    from onboarding.datasets import _people
    from report_tools import renderers
    from reports import exports
    from transport import views as tv
    for mod in (ser, private_files, _people, renderers, exports, tv):
        assert 'datetime.now()' not in inspect.getsource(mod), mod.__name__


def test_private_upload_path_and_watermark_are_aware_safe():
    from kaksha.private_files import private_upload_path
    path = private_upload_path('photos')(None, 'a.JPG')
    now = timezone.now()
    assert path.startswith(f'photos/{now:%Y}/{now:%m}/') and path.endswith('.jpg')
    from report_tools.renderers import clean_watermark
    wm = clean_watermark({'enabled': True}, school_name='S', user_name='u')
    assert wm['date'] == timezone.localtime().strftime('%Y-%m-%d')
