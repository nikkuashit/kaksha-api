"""Emergency reset of a company-console user's two-factor sign-in (for example the owner lost the phone).

    python manage.py reset_platform_2fa <username>

Run on the server. The person sets up a new authenticator at their next sign-in and every old session stops working."""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from platform_ops.models import TwoFactor


class Command(BaseCommand):
    help = "Forget a user's authenticator app so they can set it up again."

    def add_arguments(self, parser):
        parser.add_argument('username')

    def handle(self, *args, **opts):
        user = get_user_model().objects.filter(username=opts['username']).first()
        if user is None:
            raise CommandError(f'No user named {opts["username"]!r}.')
        deleted, _ = TwoFactor.objects.filter(user=user).delete()
        self.stdout.write(f'Two-factor reset for {user.get_username()}' if deleted else 'That user had no two-factor set up.')
