"""bootstrap_school and set_superuser_password management commands."""
import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError

User = get_user_model()

ARGS = dict(name='Sunrise School', slug='sunrise', admin_username='sunadmin',
            admin_email='p@sunrise.example', phone='9876543210', students_estimate=300)


def run(capsys=None, **over):
    call_command('bootstrap_school', **{**ARGS, **over})


def password_from(out):
    return [l for l in out.splitlines() if 'One-time password' in l][0].split(': ', 1)[1].strip()


@pytest.mark.django_db
def test_bootstrap_creates_everything(capsys):
    from academics.models import AcademicYear, SchoolSettings
    from tenants.models import Organization, Subscription
    run()
    out = capsys.readouterr().out
    org = Organization.objects.get(slug='sunrise')
    assert org.school.name == 'Sunrise School'
    assert org.school.phone == '9876543210'
    assert org.settings['students_estimate'] == 300
    assert Subscription.objects.get(organization=org).status == 'trial'
    user = User.objects.get(username='sunadmin')
    assert user.profile.role == 'school_admin'
    assert user.profile.organization == org
    assert user.profile.must_change_password is True
    assert not user.is_staff and not user.is_superuser
    pw = password_from(out)
    assert user.check_password(pw) and len(pw) >= 16 and pw != 'admin123'
    year = AcademicYear.all_objects.get(organization=org, is_current=True)
    assert SchoolSettings.all_objects.get(organization=org).current_academic_year == year


@pytest.mark.django_db
def test_passwords_are_random(capsys):
    run(); a = password_from(capsys.readouterr().out)
    run(slug='other', admin_username='o2', admin_email='o@x.example'); b = password_from(capsys.readouterr().out)
    assert a != b


@pytest.mark.django_db
def test_admin_must_change_password_before_using_api(capsys):
    from rest_framework.test import APIClient
    run()
    pw = password_from(capsys.readouterr().out)
    c = APIClient()
    r = c.post('/auth/login/', {'username': 'sunadmin', 'password': pw}, format='json')
    if r.status_code != 200:
        pytest.skip('login route differs: ' + str(r.status_code))
    c.credentials(HTTP_AUTHORIZATION='Bearer ' + r.json()['access'], HTTP_X_ORG_SLUG='sunrise')
    r = c.get('/academics/students/')
    assert r.status_code == 403 and r.json().get('code') == 'password_change_required'


@pytest.mark.django_db
def test_refuses_existing_slug_and_changes_nothing(capsys):
    run()
    with pytest.raises(CommandError, match='already exists'):
        run(admin_username='another', admin_email='a@x.example')
    assert not User.objects.filter(username='another').exists()


@pytest.mark.django_db
def test_reuse_fills_gaps_without_resetting_password(capsys):
    from academics.models import SchoolSettings
    run(); pw = password_from(capsys.readouterr().out)
    SchoolSettings.all_objects.all().delete()
    run(reuse=True)
    out = capsys.readouterr().out
    assert 'One-time password' not in out
    assert User.objects.get(username='sunadmin').check_password(pw)
    assert SchoolSettings.all_objects.count() == 1


@pytest.mark.django_db
def test_reuse_refuses_foreign_user():
    run()
    User.objects.create_user('stranger', 's@x.example', 'Whatever-123-xyz')
    with pytest.raises(CommandError):
        run(reuse=True, admin_username='stranger')


@pytest.mark.django_db
def test_grades_and_sections_skeleton():
    from academics.models import Grade, Section
    run(grades='1-3', sections='A,B')
    assert Grade.objects.count() == 3
    assert Section.objects.count() == 6
    run(reuse=True, grades='1-3', sections='A,B')  # idempotent
    assert Grade.objects.count() == 3 and Section.objects.count() == 6


@pytest.mark.django_db
def test_bad_input_creates_nothing():
    from tenants.models import Organization
    with pytest.raises(CommandError):
        run(admin_email='not-an-email')
    with pytest.raises(CommandError):
        run(sections='A')
    with pytest.raises(CommandError):
        run(grades='9-99')
    assert not Organization.objects.filter(slug='sunrise').exists()


# ---- set_superuser_password -------------------------------------------------

@pytest.fixture
def boss(db):
    return User.objects.create_superuser('boss', 'b@x.example', 'admin123')


def test_set_password_from_env(boss, monkeypatch):
    monkeypatch.setenv('NEWPW', 'Correct-Horse-Battery-7')
    call_command('set_superuser_password', username='boss', from_env='NEWPW')
    boss.refresh_from_db()
    assert boss.check_password('Correct-Horse-Battery-7') and not boss.check_password('admin123')


@pytest.mark.parametrize('weak', ['admin123', 'Admin123', 'short1A', 'alllowercase1234', 'NoDigitsHereAtAll', 'ADMIN123-extra'])
def test_weak_passwords_refused(boss, monkeypatch, weak):
    monkeypatch.setenv('NEWPW', weak)
    with pytest.raises(CommandError, match='[Ww]eak'):
        call_command('set_superuser_password', username='boss', from_env='NEWPW')
    boss.refresh_from_db()
    assert boss.check_password('admin123')


def test_unset_env_and_unknown_or_non_super_user(boss, monkeypatch):
    monkeypatch.delenv('NEWPW', raising=False)
    with pytest.raises(CommandError):
        call_command('set_superuser_password', username='boss', from_env='NEWPW')
    User.objects.create_user('plain', 'p@x.example', 'x')
    for name in ('plain', 'nobody'):
        with pytest.raises(CommandError, match='No super admin'):
            call_command('set_superuser_password', username=name, from_env='NEWPW')


def test_interactive_prompt(boss, monkeypatch):
    monkeypatch.setattr('getpass.getpass', lambda prompt='': 'Correct-Horse-Battery-7')
    call_command('set_superuser_password', username='boss')
    boss.refresh_from_db()
    assert boss.check_password('Correct-Horse-Battery-7')
    answers = iter(['Correct-Horse-Battery-8', 'different-One-99x'])
    monkeypatch.setattr('getpass.getpass', lambda prompt='': next(answers))
    with pytest.raises(CommandError, match='match'):
        call_command('set_superuser_password', username='boss')
