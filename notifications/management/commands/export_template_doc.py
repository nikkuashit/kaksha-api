"""Write docs/NOTIFICATION_TEMPLATES.md (templates ready to paste into the MSG91 / Meta / DLT consoles)."""
from pathlib import Path

from django.core.management.base import BaseCommand

from notifications.hub import paperwork


class Command(BaseCommand):
    help = 'Generate the notification templates and paperwork document.'

    def add_arguments(self, parser):
        parser.add_argument('--out', default='', help='Output path (default: print to stdout)')

    def handle(self, *args, **opts):
        text = paperwork.build_markdown()
        if not opts['out']:
            self.stdout.write(text)
            return
        Path(opts['out']).write_text(text, encoding='utf-8')
        self.stdout.write(f"Wrote {opts['out']} ({len(text)} characters).")
