"""
Replace a super admin's password safely (e.g. the public default admin123).

    python manage.py set_superuser_password --username admin          # prompts (hidden)
    KAKSHA_NEW_PW='...' python manage.py set_superuser_password --username admin --from-env KAKSHA_NEW_PW

The password is never accepted on the command line and never printed.
"""
import getpass
import os

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

MIN_LENGTH = 12
BANNED = {'admin123', 'admin', 'password', 'password123', 'kaksha', 'kaksha123', 'changeme'}


def check_strength(password, user=None):
    """Raise CommandError with every reason the password is refused."""
    problems = []
    if password.lower() in BANNED or 'admin123' in password.lower():
        problems.append('this is a well-known default password')
    if len(password) < MIN_LENGTH:
        problems.append(f'it must be at least {MIN_LENGTH} characters')
    if password.lower() == password or password.upper() == password:
        problems.append('mix upper and lower case letters')
    if not any(c.isdigit() for c in password):
        problems.append('include a digit')
    try:
        validate_password(password, user)
    except ValidationError as e:
        problems.extend(e.messages)
    if problems:
        raise CommandError('Weak password refused: ' + '; '.join(dict.fromkeys(problems)))


class Command(BaseCommand):
    help = "Set a super admin's password (interactive, or --from-env VAR). Refuses weak ones and admin123."

    def add_arguments(self, parser):
        parser.add_argument('--username', required=True)
        parser.add_argument('--from-env', metavar='VAR', help='Read the new password from this environment variable')

    def handle(self, *args, **o):
        User = get_user_model()
        user = User.objects.filter(username=o['username']).first()
        if user is None or not user.is_superuser:
            raise CommandError(f'No super admin named "{o["username"]}".')

        if o['from_env']:
            password = os.environ.get(o['from_env'], '')
            if not password:
                raise CommandError(f'Environment variable {o["from_env"]} is empty or not set.')
        else:
            password = getpass.getpass('New password: ')
            if password != getpass.getpass('Repeat password: '):
                raise CommandError('The passwords do not match.')

        check_strength(password, user)
        user.set_password(password)
        user.save(update_fields=['password'])
        self.stdout.write(self.style.SUCCESS(f'Password updated for "{user.username}".'))
