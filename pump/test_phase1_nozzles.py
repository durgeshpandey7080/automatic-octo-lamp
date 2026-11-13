import datetime
from decimal import Decimal as D
from django.test import TestCase
from django.core.management import call_command
from django.core.exceptions import ValidationError
from django.contrib.auth import get_user_model
from django.utils import timezone
from .models import Shift, Reading, Salesperson, Nozzle, Tank, DailyFuelPrice
from .services import save_shift, latest_shift
from .forms import ShiftForm, ReadingForm, ReadingFormSet

class Phase1NozzleTests(TestCase):
    def setUp(self):
        call_command('seed_demo', verbosity=0)
        self.user = get_user_model().objects.create_user('testowner', is_staff=True, is_superuser=True)
        self.person = Salesperson.objects.create(name='Ramesh Kumar', active=True)
        self.date = timezone.localdate() - datetime.timedelta(days=2)

    def test_shift_timestamps_and_remarks(self):
        start = datetime.time(6, 0)
        end = datetime.time(14, 0)
        notes = "Shift 1 operated smoothly under Ramesh. High diesel traffic."
        rows = [
            dict(
                salesperson=self.person,
                opening_litres=D('100.000'),
                closing_litres=D('150.000'),
                opening_rupees=D('10000.000'),
                closing_rupees=D('15000.000'),
                remarks=f'Nozzle {i} normal',
            )
            for i in range(1, 9)
        ]
        shift = save_shift(
            self.date, 1, rows,
            prices={'PETROL': D('100.000'), 'DIESEL': D('90.000')},
            start_time=start, end_time=end, remarks=notes
        )
        shift.refresh_from_db()
        self.assertEqual(shift.start_time, start)
        self.assertEqual(shift.end_time, end)
        self.assertEqual(shift.remarks, notes)

        # Check readings have rupee meters and remarks saved
        r1 = shift.readings.get(nozzle__number=1)
        self.assertEqual(r1.opening_rupees, D('10000.000'))
        self.assertEqual(r1.closing_rupees, D('15000.000'))
        self.assertEqual(r1.rupees_sold, D('5000.000'))
        self.assertEqual(r1.litres_sold, D('50.000'))
        self.assertEqual(r1.remarks, 'Nozzle 1 normal')

    def test_rupee_meter_continuity_enforced(self):
        # Shift 1 with rupee readings
        rows1 = [
            dict(
                salesperson=self.person,
                opening_litres=D('100.000'),
                closing_litres=D('120.000'),
                opening_rupees=D('10000.000'),
                closing_rupees=D('12000.000'),
            )
            for _ in range(8)
        ]
        save_shift(self.date, 1, rows1, prices={'PETROL': D('100.000'), 'DIESEL': D('90.000')})

        # Shift 2 with mismatched opening rupees should fail
        mismatched_rows = [
            dict(
                salesperson=self.person,
                opening_litres=D('120.000'),
                closing_litres=D('140.000'),
                opening_rupees=D('12500.000'),  # Wrong opening rupees!
                closing_rupees=D('14500.000'),
            )
            for _ in range(8)
        ]
        with self.assertRaises(ValidationError) as ctx:
            save_shift(self.date, 2, mismatched_rows, prices={'PETROL': D('100.000'), 'DIESEL': D('90.000')})
        self.assertIn('opening rupees must equal previous closing', str(ctx.exception))

        # Shift 2 with correct opening rupees succeeds
        correct_rows = [
            dict(
                salesperson=self.person,
                opening_litres=D('120.000'),
                closing_litres=D('140.000'),
                opening_rupees=D('12000.000'),  # Matches previous closing
                closing_rupees=D('14000.000'),
            )
            for _ in range(8)
        ]
        shift2 = save_shift(self.date, 2, correct_rows, prices={'PETROL': D('100.000'), 'DIESEL': D('90.000')})
        self.assertEqual(shift2.readings.first().opening_rupees, D('12000.000'))

    def test_meter_rollover_in_shift(self):
        # Meter rollover: opening litres 99980.000, rolls over past 100000.000 to closing 00030.000
        # Litres sold should be (100000 - 99980) + 30 = 20 + 30 = 50 litres
        rows = [
            dict(
                salesperson=self.person,
                opening_litres=D('99980.000'),
                closing_litres=D('30.000'),
                is_rollover=True,
                meter_max_capacity=D('100000.000'),
                rollover_reason='Natural mechanical 5-digit rollover',
            )
            if i == 1 else
            dict(
                salesperson=self.person,
                opening_litres=D('100.000'),
                closing_litres=D('120.000'),
            )
            for i in range(1, 9)
        ]
        shift = save_shift(self.date, 1, rows, prices={'PETROL': D('100.000'), 'DIESEL': D('90.000')})
        r1 = shift.readings.get(nozzle__number=1)
        self.assertEqual(r1.litres_sold, D('50.000'))
        self.assertEqual(r1.expected_amount, D('5000.00'))  # 50 L * 100 Rs/L

    def test_rollover_requires_capacity_and_reason(self):
        # Without capacity or reason, rollover should be rejected by model validation
        r = Reading(
            nozzle=Nozzle.objects.get(number=1),
            salesperson=self.person,
            opening_litres=D('99980.000'),
            closing_litres=D('30.000'),
            is_rollover=True,
            meter_max_capacity=None,
            rollover_reason='',
        )
        with self.assertRaises(ValidationError) as ctx:
            r.clean()
        self.assertIn('Specify meter capacity', str(ctx.exception))
        self.assertIn('Reason is required', str(ctx.exception))

    def test_rupee_meter_rollover(self):
        # Rupee counter reaches 999900.000 and rolls over past 1000000.000 to 2000.000
        # Rupee difference: (1000000 - 999900) + 2000 = 100 + 2000 = 2100 Rs
        rows = [
            dict(
                salesperson=self.person,
                opening_litres=D('100.000'),
                closing_litres=D('121.000'),
                opening_rupees=D('999900.000'),
                closing_rupees=D('2000.000'),
                rupee_is_rollover=True,
                rupee_max_capacity=D('1000000.000'),
                remarks='Rupee totaliser 6-digit rollover',
            )
            if i == 1 else
            dict(
                salesperson=self.person,
                opening_litres=D('100.000'),
                closing_litres=D('110.000'),
            )
            for i in range(1, 9)
        ]
        shift = save_shift(self.date, 1, rows, prices={'PETROL': D('100.000'), 'DIESEL': D('90.000')})
        r1 = shift.readings.get(nozzle__number=1)
        self.assertEqual(r1.rupees_sold, D('2100.000'))

    def test_between_shift_meter_replacement_with_documented_exception(self):
        # Shift 1 closes at 120.000
        rows1 = [
            dict(salesperson=self.person, opening_litres=D('100.000'), closing_litres=D('120.000'))
            for _ in range(8)
        ]
        save_shift(self.date, 1, rows1, prices={'PETROL': D('100.000'), 'DIESEL': D('90.000')})

        # Nozzle 1 dispenser meter replaced between shifts: opening resets to 0.000
        rows2 = [
            dict(
                salesperson=self.person,
                opening_litres=D('0.000'),
                closing_litres=D('35.000'),
                is_rollover=True,
                meter_max_capacity=D('100000.000'),
                rollover_reason='Weights & Measures meter calibration unit replacement',
            )
            if i == 1 else
            dict(salesperson=self.person, opening_litres=D('120.000'), closing_litres=D('140.000'))
            for i in range(1, 9)
        ]
        shift2 = save_shift(self.date, 2, rows2, prices={'PETROL': D('100.000'), 'DIESEL': D('90.000')})
        r1 = shift2.readings.get(nozzle__number=1)
        self.assertEqual(r1.opening_litres, D('0.000'))
        self.assertEqual(r1.closing_litres, D('35.000'))
        self.assertEqual(r1.litres_sold, D('35.000'))

    def test_reading_form_validation(self):
        # Invalid closing less than opening without rollover check
        form = ReadingForm(data={
            'salesperson': self.person.pk,
            'opening_litres': '100.000',
            'closing_litres': '80.000',
            'testing_litres': '0.000',
            'is_rollover': False,
        })
        self.assertFalse(form.is_valid())
        self.assertIn('closing_litres', form.errors)

        # Valid with rollover
        form_valid = ReadingForm(data={
            'salesperson': self.person.pk,
            'opening_litres': '99980.000',
            'closing_litres': '50.000',
            'testing_litres': '0.000',
            'is_rollover': True,
            'meter_max_capacity': '100000',
            'rollover_reason': 'Meter counter wrapped around',
        })
        self.assertTrue(form_valid.is_valid(), form_valid.errors)

    def test_entry_view_carries_forward_rupee_meters(self):
        self.client.force_login(self.user)
        # Shift 1 with rupee readings
        rows1 = [
            dict(
                salesperson=self.person,
                opening_litres=D('100.000'),
                closing_litres=D('125.000'),
                opening_rupees=D('50000.000'),
                closing_rupees=D('52500.000'),
            )
            for _ in range(8)
        ]
        save_shift(self.date, 1, rows1, prices={'PETROL': D('100.000'), 'DIESEL': D('90.000')})

        # GET entry view for next shift
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        # Check that initial formset in context carries forward closing rupees
        formset = response.context['formset']
        self.assertEqual(formset.forms[0].initial.get('opening_litres'), D('125.000'))
        self.assertEqual(formset.forms[0].initial.get('opening_rupees'), D('52500.000'))
