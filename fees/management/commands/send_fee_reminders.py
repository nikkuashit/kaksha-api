from django.core.management.base import BaseCommand

from fees.reminders import run_all


class Command(BaseCommand):
    help = ('Send today\'s fee reminders for every school that has them enabled. '
            'Safe to run repeatedly: a fee/stage is never sent twice.')

    def add_arguments(self, parser):
        parser.add_argument('--org', help='Only this school (organization slug)')
        parser.add_argument('--dry-run', action='store_true',
                            help='Count what would be sent without sending or logging anything')

    def handle(self, *args, **opts):
        results = run_all(dry_run=opts['dry_run'], org_slug=opts['org'])
        if not results:
            self.stdout.write('No matching schools.')
        for slug, r in results.items():
            if r.get('error'):
                self.stderr.write(f'{slug}: ERROR (see log)')
            elif not r['enabled']:
                self.stdout.write(f'{slug}: reminders disabled, skipped')
            else:
                verb = 'would send' if r['dry_run'] else 'sent'
                n = r['qualifying'] if r['dry_run'] else r['sent']
                self.stdout.write(f"{slug}: {verb} {n}, skipped {r['skipped']}, failed {r['failed']}")
