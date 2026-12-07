"""Create a local development superuser.

Refuses to run unless DEBUG is True (use `manage.py createsuperuser` on a
server). Username/email/password come from the environment
(SUPERUSER_USERNAME, SUPERUSER_EMAIL, SUPERUSER_PASSWORD) or an interactive
prompt; there is no built-in default password.
"""
import getpass
import os
import sys

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kaksha.settings')
django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402


def main(environ=os.environ, prompt=getpass.getpass):
    if not settings.DEBUG:
        print("Refusing to run: DEBUG is False. Use `python manage.py createsuperuser`.", file=sys.stderr)
        return 1
    User = get_user_model()
    username = environ.get('SUPERUSER_USERNAME', 'admin')
    email = environ.get('SUPERUSER_EMAIL', 'admin@example.com')
    if User.objects.filter(username=username).exists():
        print("Superuser already exists")
        return 0
    password = environ.get('SUPERUSER_PASSWORD') or prompt('Password for %s: ' % username)
    if not password:
        print("A password is required.", file=sys.stderr)
        return 1
    User.objects.create_superuser(username, email, password)
    print("Superuser %r created." % username)
    return 0


if __name__ == '__main__':
    sys.exit(main())
