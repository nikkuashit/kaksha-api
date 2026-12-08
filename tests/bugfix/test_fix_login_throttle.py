"""3.11: the login failure budget is keyed on the canonical account and counted atomically."""
import threading
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache

from kaksha.throttles import LoginUsernameThrottle

pytestmark = pytest.mark.django_db


def req(**data):
    return SimpleNamespace(data=data)


@pytest.fixture(autouse=True)
def _clear():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def alice(db):
    return get_user_model().objects.create_user(username='Alice01', email='Alice@Example.com', password='x')


def test_case_and_whitespace_share_one_budget():
    t = LoginUsernameThrottle()
    assert t._keys(req(username='Bob'))[0] == t._keys(req(username='  bob '))[0] == t._keys(req(username='BOB'))[0]


def test_email_resolves_to_the_username_key(alice):
    t = LoginUsernameThrottle()
    assert t._keys(req(email='alice@example.com'))[0] == t._keys(req(username='alice01'))[0]
    assert t._keys(req(email='ALICE@example.COM'))[0] == t._keys(req(username='ALICE01'))[0]


def test_username_wins_when_both_given(alice):
    t = LoginUsernameThrottle()
    assert t._keys(req(username='alice01', email='other@x.com'))[0] == t._keys(req(username='alice01'))[0]


def test_unknown_or_ambiguous_email_keys_on_the_email(alice):
    get_user_model().objects.create_user(username='twin', email='shared@x.com', password='x')
    get_user_model().objects.create_user(username='twin2', email='shared@x.com', password='x')
    t = LoginUsernameThrottle()
    assert t._keys(req(email='ghost@x.com'))[0] == t._keys(req(email='GHOST@x.com '))[0]
    assert t._keys(req(email='shared@x.com'))[0] != t._keys(req(username='twin'))[0]


def test_no_identity_is_not_throttled():
    t = LoginUsernameThrottle()
    assert t._keys(req())[0] is None
    t.record_failure(req())
    assert t.allow_request(req(), None) is True


def test_failures_across_spellings_lock_one_account(alice, settings):
    settings.LOGIN_MAX_FAILURES = 5
    t = LoginUsernameThrottle()
    spellings = [req(username='alice01'), req(email='alice@example.com'), req(username='ALICE01'),
                 req(email='Alice@Example.com'), req(username=' Alice01 ')]
    for r in spellings[:4]:
        t.record_failure(r)
        assert t.allow_request(req(username='alice01'), None) is True
    t.record_failure(spellings[4])
    assert t.allow_request(req(username='alice01'), None) is False
    assert t.allow_request(req(email='alice@example.com'), None) is False
    assert 1 <= t.wait() <= settings.LOGIN_FAILURE_WINDOW_SECONDS
    t.reset(req(email='alice@example.com'))
    assert t.allow_request(req(username='alice01'), None) is True


def test_counter_is_atomic_under_threads(settings):
    settings.LOGIN_MAX_FAILURES = 1000
    t = LoginUsernameThrottle()
    r = req(username='racer')
    t.record_failure(r)          # opens the window
    n, per = 8, 25

    def work():
        for _ in range(per):
            t.record_failure(r)

    threads = [threading.Thread(target=work) for _ in range(n)]
    [x.start() for x in threads]
    [x.join() for x in threads]
    key, _ = t._keys(r)
    assert cache.get(key) == 1 + n * per


def test_window_expiry_resets_the_budget(settings):
    settings.LOGIN_MAX_FAILURES = 2
    t = LoginUsernameThrottle()
    r = req(username='slow')
    t.record_failure(r)
    t.record_failure(r)
    assert t.allow_request(r, None) is False
    key, start_key = t._keys(r)
    cache.delete(start_key)       # the window elapsed
    assert t.allow_request(r, None) is True
    t.record_failure(r)           # a fresh window starts at 1, not at the stale count
    assert cache.get(key) == 1


def test_http_lockout_still_returns_429(settings):
    from rest_framework.test import APIClient
    c = APIClient()
    for _ in range(settings.LOGIN_MAX_FAILURES):
        assert c.post('/auth/login/', {'username': 'LockMe', 'password': 'x'}, format='json').status_code == 400
    assert c.post('/auth/login/', {'username': 'lockme', 'password': 'x'}, format='json').status_code == 429
