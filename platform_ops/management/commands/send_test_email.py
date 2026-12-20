"""python manage.py send_test_email you@example.com [--check-only]

Shows the effective email settings (never the password) and tests each step of sending, so a failure says whether
the problem is the host name, a blocked port, the secure connection, the login or the From address.
"""
from django.core.management.base import BaseCommand, CommandError

from platform_ops.email_check import run_checks


class Command(BaseCommand):
    help = 'Test email delivery stage by stage (config, dns, connect, tls, login, send).'

    def add_arguments(self, parser):
        parser.add_argument('to', nargs='?', help='Address to send a real test message to.')
        parser.add_argument('--check-only', action='store_true', help='Only test the connection and login; send nothing.')

    def handle(self, *args, to=None, check_only=False, **options):
        if not to and not check_only:
            raise CommandError('Give an address to send to, or use --check-only.')
        result = run_checks(None if check_only else to)
        for key, value in result['config'].items():
            self.stdout.write(f'  {key}: {value}')
        self.stdout.write('')
        for s in result['stages']:
            mark = self.style.SUCCESS('OK  ') if s['ok'] else self.style.ERROR('FAIL')
            self.stdout.write(f'{mark} {s["stage"]:8} {s["detail"]}')
        if not result['ok']:
            raise CommandError('Email is NOT working. Fix the first FAIL line above and run this again.')
        self.stdout.write(self.style.SUCCESS('\nEmail works.' if check_only else f'\nSent. Check the inbox of {to} (and spam).'))
