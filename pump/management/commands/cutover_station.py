"""Management command to execute the Go-Live Production Cutover Wizard."""
from decimal import Decimal
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth import get_user_model
from django.utils import timezone
from pump.models import Tank
from pump.setup_wizard import initialize_live_production_station


class Command(BaseCommand):
    help = 'Executes production cutover setup wizard to initialize opening stocks, rates, and managers.'

    def add_arguments(self, parser):
        parser.add_argument('--date', type=str, default=None, help='Opening date (YYYY-MM-DD), defaults to today')
        parser.add_argument('--petrol-rate', type=str, default='102.50', help='Petrol rate per litre')
        parser.add_argument('--diesel-rate', type=str, default='91.20', help='Diesel rate per litre')
        parser.add_argument('--petrol-opening', type=str, default='12000.000', help='Petrol tank opening stock in litres')
        parser.add_argument('--diesel-opening', type=str, default='14000.000', help='Diesel tank opening stock in litres')
        parser.add_argument('--manager-name', type=str, default='Station Manager', help='Primary manager name')
        parser.add_argument('--manager-phone', type=str, default='9876543210', help='Primary manager phone')
        parser.add_argument('--owner', type=str, default=None, help='Superuser owner username')

    def handle(self, *args, **options):
        User = get_user_model()
        if options['owner']:
            try:
                owner = User.objects.get(username=options['owner'], is_superuser=True)
            except User.DoesNotExist:
                raise CommandError(f"Superuser '{options['owner']}' does not exist.")
        else:
            owner = User.objects.filter(is_superuser=True).first()
            if not owner:
                raise CommandError('No superuser found. Create a superuser before running cutover.')

        effective_date = timezone.datetime.strptime(options['date'], '%Y-%m-%d').date() if options['date'] else timezone.localdate()

        # Match tanks by fuel type
        petrol_tank = Tank.objects.filter(fuel='PETROL').first()
        diesel_tank = Tank.objects.filter(fuel='DIESEL').first()
        if not petrol_tank or not diesel_tank:
            raise CommandError('Both Petrol and Diesel tanks must exist in configuration.')

        data = {
            'effective_date': effective_date,
            'petrol_rate': Decimal(options['petrol_rate']),
            'diesel_rate': Decimal(options['diesel_rate']),
            'tanks': [
                {'tank_id': petrol_tank.pk, 'opening_litres': Decimal(options['petrol_opening'])},
                {'tank_id': diesel_tank.pk, 'opening_litres': Decimal(options['diesel_opening'])},
            ],
            'managers': [
                {'name': options['manager_name'], 'phone': options['manager_phone']},
            ]
        }

        self.stdout.write(f"Executing cutover for station with owner '{owner.username}' as of {effective_date}...")
        result = initialize_live_production_station(data, owner)
        self.stdout.write(self.style.SUCCESS(
            f"CUTOVER COMPLETED: {result['status']}. "
            f"Effective: {result['effective_date']}, "
            f"Tanks: {result['tanks_initialized']}, Managers: {result['managers_initialized']}."
        ))
