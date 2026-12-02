from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.db import transaction
from pump.models import StaffAccess, AuditEvent


class Command(BaseCommand):
    help = 'Create or reset a demo manager account with default password and first-login password change requirement'

    def add_arguments(self, parser):
        parser.add_argument('--username', default='demo_manager', help='Username for demo manager')
        parser.add_argument('--password', default='manager123', help='Default initial password set by owner')
        parser.add_argument('--station', default='station1', choices=['station1', 'station2'], help='Assigned station code')
        parser.add_argument('--no-force-change', action='store_true', help='Do not require password change on first login')

    def handle(self, *args, **options):
        username = options['username'].strip()
        default_pwd = options['password'].strip()
        station = options['station']
        force_change = not options['no_force_change']

        with transaction.atomic():
            user_model = get_user_model()
            user, created = user_model.objects.get_or_create(username=username)
            user.set_password(default_pwd)
            user.is_staff = True
            user.is_superuser = False
            user.save()

            access, access_created = StaffAccess.objects.get_or_create(
                user=user,
                defaults={
                    'role': 'MANAGER',
                    'organisation': station,
                    'must_change_password': force_change,
                    'active': True,
                }
            )
            access.role = 'MANAGER'
            access.organisation = station
            access.must_change_password = force_change
            access.active = True
            access.save()

            admin_user = user_model.objects.filter(is_superuser=True).first()
            AuditEvent.objects.create(
                actor=admin_user,
                model_name='pump.StaffAccess',
                object_id=access.pk,
                action='CREATE_DEMO_MANAGER',
                reason=f'Superadmin initialized demo manager {username} with default password',
                before={},
                after={
                    'username': username,
                    'role': 'MANAGER',
                    'organisation': station,
                    'must_change_password': force_change,
                }
            )

        self.stdout.write(self.style.SUCCESS('====================================================='))
        self.stdout.write(self.style.SUCCESS('DEMO MANAGER ACCOUNT INITIALIZED SUCCESSFULLY'))
        self.stdout.write(self.style.SUCCESS('====================================================='))
        self.stdout.write(f'  Username:               {username}')
        self.stdout.write(f'  Default Password:       {default_pwd}')
        self.stdout.write(f'  Assigned Organisation:  {access.get_organisation_display()} ({station})')
        self.stdout.write(f'  Role:                   Manager (Operational Shift & Reconciliation Lead)')
        self.stdout.write(f'  First-Login Change:     {"YES (Redirects to password setup on first login)" if force_change else "NO"}')
        self.stdout.write(self.style.SUCCESS('====================================================='))
