"""Send due notifications, release held ones, escalate unanswered ones. Cron it every minute:

    * * * * * cd /path/to/kaksha-api && .venv/bin/python manage.py process_notifications --once

A DB lock (WorkerLock) makes overlapping runs harmless. ``--loop N`` keeps going every N seconds
(for a dev terminal or a supervised worker) instead of exiting after one pass.
"""
import time

from django.core.management.base import BaseCommand

from notifications.hub import engine


class Command(BaseCommand):
    help = 'Process the notification hub queue (due deliveries, held messages, escalations).'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true', help='Run one pass and exit (default)')
        parser.add_argument('--loop', type=int, default=0, metavar='SECONDS', help='Repeat every N seconds')
        parser.add_argument('--batch', type=int, default=200, help='Max deliveries per pass')
        parser.add_argument('--org', default='', help='Only this school (slug)')

    def handle(self, *args, **opts):
        org = None
        if opts['org']:
            from tenants.models import Organization
            org = Organization.objects.filter(slug=opts['org']).first()
            if org is None:
                self.stderr.write(f'Unknown school {opts["org"]!r}')
                return
        while True:
            r = engine.run_once(batch=opts['batch'], organization=org)
            if r['locked']:
                self.stdout.write('Another worker holds the lock; skipped.')
            else:
                self.stdout.write(f"Processed {r['processed']} delivery(ies); escalated {r['escalated']}; "
                                  f"call tasks escalated {r['tasks_escalated']}.")
            if opts['once'] or not opts['loop']:
                return
            time.sleep(opts['loop'])
