from datetime import timedelta
from decimal import Decimal as D
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.utils import timezone
from .models import Shift, Salesperson
from .forms import HandoverShiftForm
from .services import save_shift


class SeparateShiftSelectionTests(TestCase):
    def setUp(self):
        call_command('seed_demo', verbosity=0)
        self.user = get_user_model().objects.create_user('shift-tester', is_staff=True)
        self.person = Salesperson.objects.create(name='Active Shift Staff', active=True)
        self.date = timezone.localdate() - timedelta(days=1)
        self.shift1 = save_shift(self.date, 1, [
            dict(salesperson=self.person, opening_litres=D('100'), closing_litres=D('110')) for _ in range(8)
        ], {'PETROL': D('100'), 'DIESEL': D('90')})
        self.shift2 = save_shift(self.date, 2, [
            dict(salesperson=self.person, opening_litres=D('110'), closing_litres=D('120')) for _ in range(8)
        ], {'PETROL': D('100'), 'DIESEL': D('90')})

    def test_handover_shift_form_date_and_shift_separate(self):
        # Pass date and shift_number separately without passing shift PK
        form = HandoverShiftForm({'date': str(self.date), 'shift_number': 1})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['shift'], self.shift1)
        self.assertEqual(form.cleaned_data['date'], self.date)
        self.assertEqual(form.cleaned_data['shift_number'], 1)

        # Test Shift 2
        form2 = HandoverShiftForm({'date': str(self.date), 'shift_number': 2})
        self.assertTrue(form2.is_valid(), form2.errors)
        self.assertEqual(form2.cleaned_data['shift'], self.shift2)
        self.assertEqual(form2.cleaned_data['shift_number'], 2)

    def test_handover_shift_form_legacy_shift_pk(self):
        # Backward compatibility: passing shift PK directly
        form = HandoverShiftForm({'shift': self.shift1.pk})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['shift'], self.shift1)
        self.assertEqual(form.cleaned_data['date'], self.date)
        self.assertEqual(form.cleaned_data['shift_number'], 1)

    def test_workspace_view_with_separate_date_and_shift_params(self):
        self.client.force_login(self.user)
        # Load workspace using date and shift_number query params
        response = self.client.get('/workspace/', {'date': str(self.date), 'shift_number': 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['shift'], self.shift2)
        self.assertContains(response, 'id_shift_date')
        self.assertContains(response, 'id_shift_number')
        self.assertContains(response, 'Business Date')

    def test_handovers_view_with_separate_date_and_shift_params(self):
        self.client.force_login(self.user)
        # Load handovers using date and shift_number query params
        response = self.client.get('/handovers/', {'date': str(self.date), 'shift_number': 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected'], self.shift1)
        self.assertContains(response, 'id_handover_shift_date')
        self.assertContains(response, 'id_handover_shift_number')

    def test_unrecorded_shift_validation(self):
        unrecorded_date = self.date - timedelta(days=40)
        form = HandoverShiftForm({'date': str(unrecorded_date), 'shift_number': 1})
        self.assertFalse(form.is_valid())
        self.assertIn('No shift recorded', str(form.errors))
