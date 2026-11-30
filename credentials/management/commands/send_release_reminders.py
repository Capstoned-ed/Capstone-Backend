from datetime import datetime
from django.core.management.base import BaseCommand, CommandError
from credentials.services import CredentialRequestService


class Command(BaseCommand):
    help = (
        'Send 2-operating-day pre-release email reminders for active '
        'credential requests.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Preview how many reminders would be sent without sending.',
        )
        parser.add_argument(
            '--date',
            type=str,
            default=None,
            help='Optional reference date (YYYY-MM-DD) in Asia/Manila.',
        )

    def handle(self, *args, **options):
        ref_date = None
        raw_date = options.get('date')
        if raw_date:
            try:
                ref_date = datetime.strptime(raw_date.strip(), '%Y-%m-%d').date()
            except ValueError:
                raise CommandError(
                    f"Invalid --date '{raw_date}'. Expected YYYY-MM-DD."
                )

        dry_run = bool(options.get('dry_run'))
        result = CredentialRequestService.send_due_release_reminders(
            reference_date=ref_date,
            dry_run=dry_run,
        )
        mode_label = '[DRY-RUN] ' if dry_run else ''
        self.stdout.write(
            self.style.SUCCESS(
                f"{mode_label}Checked {result['checked_count']} due request(s); "
                f"sent {result['sent_count']} reminder(s) "
                f"(target release date <= {result['target_date']})."
            )
        )

