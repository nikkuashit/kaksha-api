"""Mark unpaid invoices past their due date as overdue. Run from cron every night."""
from django.core.management.base import BaseCommand

from platform_ops import invoicing


class Command(BaseCommand):
    help = "Pending invoices past the due date become 'overdue'."

    def handle(self, *args, **opts):
        self.stdout.write(f'{invoicing.mark_overdue()} invoice(s) marked overdue.')
