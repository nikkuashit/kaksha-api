"""
deploy/smoke_sweep.py run in-process against the real app: it must stay
read-only, never leak the password, and find no server errors.
"""
import importlib.util
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model

SCRIPT = Path(__file__).resolve().parents[2] / 'deploy' / 'smoke_sweep.py'
spec = importlib.util.spec_from_file_location('smoke_sweep', SCRIPT)
sweep = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sweep)

PASSWORD = 'Sweep-Test-Pass-123!'


@pytest.fixture
def platform_admin(db):
    # what `createsuperuser` makes: a superuser with no UserProfile
    return get_user_model().objects.create_superuser(username='sweepboss', email='s@x.com', password=PASSWORD)


def run(**kw):
    transport = sweep.DjangoTransport()
    lines = []
    report = sweep.run_sweep(transport, 'sweepboss', PASSWORD, log=lines.append, **kw)
    return transport, report, lines


def test_only_get_requests_plus_the_one_sign_in(platform_admin, org_a):
    transport, report, _ = run()
    assert set(transport.calls) == {'GET', 'POST'}
    assert transport.calls.count('POST') == 1          # the login, nothing else


def test_no_endpoint_returns_a_server_error(platform_admin, org_a):
    _, report, _ = run()
    errors = [(c, p, s) for c, p, s in report['results'] if s >= 500 or s == 0]
    assert errors == []
    assert report['calls'] > 40                         # it really swept the API
    assert report['schools'] >= 1


def test_endpoints_without_a_school_are_refused_not_crashed(platform_admin, org_a):
    _, report, _ = run()
    no_school = [s for c, p, s in report['results'] if c == 'no school selected']
    assert no_school and all(s < 500 for s in no_school)


def test_side_effect_endpoints_are_skipped(platform_admin, org_a):
    _, report, _ = run()
    assert report['skipped'].get('side-effect name', 0) > 0
    called = {p for _, p, _ in report['results']}
    assert not any('webhook' in p or 'logout' in p or 'emergency' in p for p in called)


def test_password_never_appears_in_the_output(platform_admin, org_a):
    _, report, lines = run()
    sweep.summarize(report, log=lines.append)
    assert PASSWORD not in '\n'.join(lines)


def test_wrong_password_stops_cleanly(platform_admin):
    with pytest.raises(SystemExit) as exc:
        sweep.run_sweep(sweep.DjangoTransport(), 'sweepboss', 'wrong-password', log=lambda *_: None)
    assert 'Sign-in failed' in str(exc.value)


def test_a_non_admin_cannot_read_the_schema(org_a, make_client):
    user = make_client(org_a, 'school_admin').user
    user.set_password(PASSWORD)
    user.save()
    with pytest.raises(SystemExit) as exc:
        sweep.run_sweep(sweep.DjangoTransport(), user.username, PASSWORD, log=lambda *_: None)
    assert 'super admin' in str(exc.value)
