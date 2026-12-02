from django.core.management.base import BaseCommand, CommandError
from pump.recovery_drill import run_recovery_drill


class Command(BaseCommand):
    help = 'Rehearse a disaster recovery restore drill from an encrypted backup bundle and measure RTO.'

    def add_arguments(self, parser):
        parser.add_argument('--bundle', type=str, help='Path to .pumpbackup file (defaults to latest in backup directory)')
        parser.add_argument('--key', type=str, help='Fernet encryption key bytes or string')

    def handle(self, *args, **options):
        self.stdout.write(self.style.NOTICE('Starting Disaster Recovery Rehearsal Drill...'))
        try:
            metrics = run_recovery_drill(
                bundle_path=options.get('bundle'),
                key=options.get('key').encode('utf-8') if options.get('key') else None,
            )
        except Exception as exc:
            raise CommandError(f'Disaster recovery drill failed: {exc}')

        self.stdout.write(self.style.SUCCESS(
            f"DRILL PASSED: Bundle {metrics['bundle_file']} restored and verified in {metrics['elapsed_seconds']}s (RTO Target: {metrics['rto_target_seconds']}s)."
        ))
        for station, data in metrics['stations'].items():
            self.stdout.write(f"  • {station}: {data['status']}, {data['key_tables_verified']} tables verified.")
