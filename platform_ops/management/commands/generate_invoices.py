"""Make this month's invoices for every school that pays. Run from cron on the 1st:

    python manage.py generate_invoices [--period 2026-12] [--dry-run]

Only runs while billing is switched on (Company console > Settings), skips schools on trial or without a plan,
and never makes a second invoice for the same school and month."""
from django.core.management.base import BaseCommand

from platform_ops import invoicing
from tenants import pricing_engine
from tenants.models import PricingConfig, Subscription


class Command(BaseCommand):
    help = 'Create the pending invoices for a month for schools that pay.'

    def add_arguments(self, parser):
        parser.add_argument('--period', default='', help="'YYYY-MM' (default: this month)")
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        if not PricingConfig.get().billing_enforced:
            self.stdout.write('Billing is switched off: nothing was invoiced.')
            return
        period = opts['period'] or pricing_engine.current_period()
        made = skipped = 0
        for sub in Subscription.objects.filter(status='active').select_related('organization'):
            try:
                if opts['dry_run']:
                    q = pricing_engine.quote(sub.organization, period=period)
                    made += 1 if q['total'] > 0 else 0
                    skipped += 0 if q['total'] > 0 else 1
                else:
                    invoicing.create_invoice(sub, period)
                    made += 1
            except invoicing.InvoiceError:
                skipped += 1
        self.stdout.write(f'{"Would make" if opts["dry_run"] else "Made"} {made} invoice(s) for {period}; skipped {skipped}.')
