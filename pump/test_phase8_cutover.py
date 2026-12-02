from decimal import Decimal as D
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from .models import Tank, TankOpening, DailyFuelPrice, ManagerProfile, AuditEvent
from .setup_wizard import initialize_live_production_station
from .release_manifest import audit_release_gates


class Phase8CutoverTests(TestCase):
    def setUp(self):
        call_command('seed_demo', verbosity=0)
        User = get_user_model()
        self.owner = User.objects.create_superuser('owner-cutover', 'owner@example.com', 'LivePass123!')
        self.cashier = User.objects.create_user('cashier-cutover', password='Pass!')
        self.petrol_tank = Tank.objects.get(fuel='PETROL')
        self.diesel_tank = Tank.objects.get(fuel='DIESEL')
        self.date = timezone.localdate() - timedelta(days=1)

    def test_live_production_initialization_flow(self):
        """Verify the setup wizard initializes opening stock, fuel rates, managers, and logs AuditEvent."""
        setup_data = {
            'station_name': 'HP Pandey Service Centre',
            'effective_date': self.date,
            'petrol_rate': D('101.500'),
            'diesel_rate': D('91.200'),
            'tanks': [
                {'tank_id': self.petrol_tank.pk, 'opening_litres': D('7500.000')},
                {'tank_id': self.diesel_tank.pk, 'opening_litres': D('12000.000')},
            ],
            'managers': [
                {'name': 'Ramesh Sharma', 'phone': '9876543210'},
                {'name': 'Vikram Singh', 'phone': '9876543211'},
            ]
        }

        result = initialize_live_production_station(setup_data, self.owner)
        self.assertEqual(result['status'], 'SUCCESS')
        self.assertEqual(result['tanks_initialized'], 2)
        self.assertEqual(result['managers_initialized'], 2)

        # Verify fuel prices
        petrol_price = DailyFuelPrice.objects.get(date=self.date, fuel='PETROL')
        self.assertEqual(petrol_price.price_per_litre, D('101.500'))
        diesel_price = DailyFuelPrice.objects.get(date=self.date, fuel='DIESEL')
        self.assertEqual(diesel_price.price_per_litre, D('91.200'))

        # Verify tank openings
        petrol_opening = TankOpening.objects.get(tank=self.petrol_tank)
        self.assertEqual(petrol_opening.litres, D('7500.000'))
        self.assertEqual(petrol_opening.date, self.date)

        diesel_opening = TankOpening.objects.get(tank=self.diesel_tank)
        self.assertEqual(diesel_opening.litres, D('12000.000'))

        # Verify managers
        self.assertTrue(ManagerProfile.objects.filter(name='Ramesh Sharma', active=True).exists())

        # Verify AuditEvent
        audit = AuditEvent.objects.filter(action='INITIALIZE_LIVE_PRODUCTION').first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.actor, self.owner)
        self.assertEqual(audit.after['status'], 'LIVE_PRODUCTION')

    def test_non_owner_cannot_initialize_production(self):
        """Verify non-superusers are blocked from running live cutover."""
        setup_data = {
            'effective_date': self.date,
            'petrol_rate': D('100.00'),
            'diesel_rate': D('90.00'),
        }
        with self.assertRaises(Exception):
            initialize_live_production_station(setup_data, self.cashier)

    def test_audit_release_gates_all_pass(self):
        """Verify the release manifest audits all 8 gates (G0 - G7) and returns PASSED."""
        report = audit_release_gates()
        self.assertTrue(report['all_passed'])
        self.assertEqual(len(report['gates']), 8)
        for code in ['G0', 'G1', 'G2', 'G3', 'G4', 'G5', 'G6', 'G7']:
            self.assertEqual(report['gates'][code]['status'], 'PASSED')

    def test_cutover_station_command(self):
        """Verify the cutover_station management command runs successfully."""
        call_command(
            'cutover_station',
            date=str(self.date),
            petrol_rate='103.20',
            diesel_rate='92.10',
            petrol_opening='8000.0',
            diesel_opening='11000.0',
            manager_name='Manager Test',
            manager_phone='9999900000',
            owner=self.owner.username,
        )
        self.assertEqual(DailyFuelPrice.objects.get(date=self.date, fuel='PETROL').price_per_litre, D('103.20'))
        self.assertEqual(DailyFuelPrice.objects.get(date=self.date, fuel='DIESEL').price_per_litre, D('92.10'))
        self.assertEqual(TankOpening.objects.get(tank=self.petrol_tank).litres, D('8000.0'))
        self.assertEqual(TankOpening.objects.get(tank=self.diesel_tank).litres, D('11000.0'))
