"""Run queued report jobs and delete expired export files. Cron it, e.g. every minute:

    * * * * * cd /path/to/kaksha-api && .venv/bin/python manage.py process_report_jobs
"""
from django.core.management.base import BaseCommand

from report_tools import jobs


class Command(BaseCommand):
    help = 'Process queued report jobs (oldest first) and purge expired files.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=20, help='Max jobs per run')
        parser.add_argument('--no-purge', action='store_true', help='Skip deleting expired files')

    def handle(self, *args, **opts):
        n = jobs.process_queue(limit=opts['limit'])
        purged = 0 if opts['no_purge'] else jobs.purge_expired()
        self.stdout.write(f'Processed {n} job(s); removed {purged} expired file(s).')
