from django.core.management.base import BaseCommand, CommandError
from pump.release_manifest import audit_release_gates


class Command(BaseCommand):
    help = 'Verify all production release gates (G0 to G7) before deployment.'

    def handle(self, *args, **options):
        self.stdout.write(self.style.NOTICE('Auditing Production Release Gates G0 through G7...\n'))
        report = audit_release_gates()

        for code, gate in report['gates'].items():
            status_style = self.style.SUCCESS if gate['status'] == 'PASSED' else self.style.WARNING
            self.stdout.write(f"[{code}] {gate['name']}: {status_style(gate['status'])}")
            self.stdout.write(f"     {gate['details']}\n")

        if report['all_passed']:
            self.stdout.write(self.style.SUCCESS('ALL RELEASE GATES PASSED (100%): Software is ready for production cutover.'))
        else:
            self.stdout.write(self.style.WARNING('SOME GATES REQUIRE ATTENTION BEFORE PRODUCTION DEPLOYMENT.'))
