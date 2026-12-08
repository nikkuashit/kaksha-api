"""
Seed the stack used by the browser feature suite (kaksha-web/e2e-features).

    E2E_PASSWORD=... python manage.py seed_e2e_features

What it does (idempotent; safe to run again):
  1. Resets the public demo school ("demo-academy", 400 students, fees, timetable ...).
  2. Gives every demo-school user the E2E password so the suite can log in as teacher/parent/student.
  3. Creates e2e_admin (school_admin) and one login each for counsellor, clerk, accountant, nurse.
  4. Creates three houses (E2E Blue / Green / Red) so the houses screens have something to show.
  5. Creates a school group "E2E Chain" containing the demo school, with e2e_owner (owner) and
     e2e_viewer (viewer), both school-less group_admin users.

The password comes from E2E_PASSWORD (default `E2e@12345`, which the suite's helpers also default to).

Safety: refuses to run when DEBUG is False (a production-like server) so guessable test accounts are
never created on a real deployment. CI sets DEBUG=True. Pass --allow-production-i-know to override.
"""
import os

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from tenants.audit import suspend_audit

DEFAULT_PASSWORD = 'E2e@12345'
ROLE_USERS = {
    'e2e_admin': ('school_admin', 'Asha', 'Principal'),
    'e2e_counsellor': ('counsellor', 'Counsellor', 'E2E'),
    'e2e_clerk': ('clerk', 'Clerk', 'E2E'),
    'e2e_accountant': ('accountant', 'Accountant', 'E2E'),
    'e2e_nurse': ('nurse', 'Nurse', 'E2E'),
}
HOUSES = [('E2E Blue', '#2563eb'), ('E2E Green', '#16a34a'), ('E2E Red', '#dc2626')]
GROUP_SLUG = 'e2e-chain'


class Command(BaseCommand):
    help = 'Seed the demo school, role logins, houses and a school group for the browser feature suite.'

    def add_arguments(self, parser):
        parser.add_argument('--allow-production-i-know', action='store_true')

    @suspend_audit
    def handle(self, *args, **options):
        if not settings.DEBUG and not options['allow_production_i_know']:
            raise CommandError('Refusing to create test accounts with a known password while DEBUG is False.')
        password = os.environ.get('E2E_PASSWORD') or DEFAULT_PASSWORD

        from accounts.models import UserProfile
        from houses.models import House
        from tenants.demo import DEMO_ORG_SLUG
        from tenants.models import GroupMembership, Organization, SchoolGroup

        call_command('reset_demo', verbosity=0)
        org = Organization.objects.get(slug=DEMO_ORG_SLUG)

        for profile in UserProfile.objects.filter(organization=org).select_related('user'):
            profile.user.set_password(password)
            profile.user.save(update_fields=['password'])

        reference = UserProfile.objects.filter(organization=org, role='school_admin').first()
        school = getattr(reference, 'school', None)
        for username, (role, first, last) in ROLE_USERS.items():
            user, _ = User.objects.get_or_create(
                username=username, defaults={'first_name': first, 'last_name': last, 'email': f'{username}@e2e.test'})
            user.set_password(password)
            user.save()
            profile, _ = UserProfile.objects.get_or_create(user=user, defaults={'organization': org, 'role': role})
            profile.organization, profile.role = org, role
            if school is not None:
                profile.school = school
            profile.save()

        for name, colour in HOUSES:
            House.objects.get_or_create(organization=org, name=name, defaults={'colour': colour, 'motto': f'Go {name}'})

        group, _ = SchoolGroup.objects.get_or_create(slug=GROUP_SLUG, defaults={'name': 'E2E Chain'})
        if org.group_id != group.id:
            org.group = group
            org.save(update_fields=['group'])
        for username, membership_role in (('e2e_owner', 'owner'), ('e2e_viewer', 'viewer')):
            user, _ = User.objects.get_or_create(
                username=username, defaults={'first_name': username.split('_')[1].title(), 'last_name': 'E2E',
                                             'email': f'{username}@e2e.test'})
            user.set_password(password)
            user.save()
            profile, _ = UserProfile.objects.get_or_create(user=user, defaults={'role': 'group_admin', 'organization': None})
            profile.role, profile.organization = 'group_admin', None
            profile.save()
            GroupMembership.objects.update_or_create(
                user=user, group=group, defaults={'role': membership_role, 'is_active': True})

        self.stdout.write(self.style.SUCCESS(
            f'E2E feature stack seeded: school "{org.slug}", {len(ROLE_USERS)} role logins, {len(HOUSES)} houses, '
            f'group "{group.slug}" (e2e_owner, e2e_viewer).'))
