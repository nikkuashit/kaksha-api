"""
Wipe and reseed the public demo school ("Demo Academy") ONLY.

    python manage.py reset_demo

Never touches any other organization. Safe to run from cron (see
DEPLOYMENT_CPANEL.md); the four demo logins keep their accounts, so a visitor's
session stays valid across a reset.
"""
from tenants.audit import suspend_audit
import time

from django.core.management.base import BaseCommand

from tenants.demo import DEMO_ORG_SLUG, reset_demo_environment


class Command(BaseCommand):
    help = 'Wipe and reseed the demo organization (slug "%s") only.' % DEMO_ORG_SLUG

    @suspend_audit
    def handle(self, *args, **options):
        started = time.monotonic()
        organization, counts = reset_demo_environment()
        self.stdout.write(self.style.SUCCESS(
            f'Demo school "{organization.slug}" reset in {time.monotonic() - started:.1f}s'))
        for key in sorted(counts):
            self.stdout.write(f'  {key}: {counts[key]}')
