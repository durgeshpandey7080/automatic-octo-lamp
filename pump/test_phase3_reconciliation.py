import datetime
from decimal import Decimal as D

from django.test import TestCase, Client
from django.core.management import call_command
from django.core.exceptions import ValidationError, PermissionDenied
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .models import (
    Shift, Reading, Salesperson, Nozzle, Tank, DailyFuelPrice,
    Handover, ManagerProfile, AuditEvent, BusinessDayClose
)
from .services import save_shift
from .reconciliation import shift_reconciliation_summary, approve_shift, correct_reading


class Phase3ReconciliationTests(TestCase):
    def setUp(self):
        call_command('seed_demo', verbosity=0)
        self.user = get_user_model().objects.create_user('testowner', is_staff=True, is_superuser=True)
        self.cashier = get_user_model().objects.create_user('testcashier', is_staff=False, is_superuser=False)
        self.client = Client()
        self.person = Salesperson.objects.create(name='Kailash Nath', active=True)
        self.manager = ManagerProfile.objects.create(name='Vikram Singh', phone='9811223344')
        self.date = timezone.localdate() - datetime.timedelta(days=1)

        # 8 nozzles, 50L sold each, prices Petrol=100, Diesel=90
        nozzles = list(Nozzle.objects.select_related('tank').order_by('number'))
        rows = []
        for n in nozzles:
            fuel_rate = D('100.000') if n.tank.fuel == 'PETROL' else D('90.000')
            sold_rupees = (D('50.000') * fuel_rate).quantize(D('0.001'))
            rows.append(
                dict(
                    salesperson=self.person,
                    opening_litres=D('100.000'),
                    closing_litres=D('150.000'),
                    testing_litres=D('0.000'),
                    opening_rupees=D('10000.000'),
                    closing_rupees=(D('10000.000') + sold_rupees).quantize(D('0.001')),
                    remarks=f'Nozzle {n.number} shift 1',
                )
            )
        self.shift = save_shift(
            self.date, 1, rows,
            prices={'PETROL': D('100.000'), 'DIESEL': D('90.000')},
            start_time=datetime.time(6, 0),
            end_time=datetime.time(14, 0),
            remarks='Morning shift test'
        )

    def test_reconciliation_detects_pending_handover(self):
        # Shift has sales assigned to Kailash Nath, but no handover yet
        summary = shift_reconciliation_summary(self.shift)
        self.assertFalse(summary['is_reconciled'])
        self.assertIn(self.person, summary['pending_salespeople'])
        self.assertTrue(any('Pending handovers' in issue for issue in summary['issues']))

    def test_reconciliation_balanced_when_handover_tallies(self):
        # Calculate expected sales
        summary_before = shift_reconciliation_summary(self.shift)
        net_sales = summary_before['net_sales']
        self.assertGreater(net_sales, D('0.00'))

        # Create balanced handover: cash=net_sales - 5000 upi
        Handover.objects.create(
            number='HO-BAL-01',
            shift=self.shift,
            salesperson=self.person,
            submitted_to=self.manager,
            expected_sales=net_sales,
            cash_received=net_sales - D('5000.00'),
            card=D('0.00'),
            upi=D('5000.00'),
            credit_sales=D('0.00'),
            expenses=D('0.00'),
            notes='Balanced settlement',
            recorded_by=self.user
        )

        summary_after = shift_reconciliation_summary(self.shift)
        self.assertEqual(summary_after['cash_variance'], D('0.00'))
        self.assertEqual(summary_after['total_shortages'], D('0.00'))
        self.assertEqual(summary_after['total_excess'], D('0.00'))
        self.assertEqual(len(summary_after['pending_salespeople']), 0)
        self.assertTrue(summary_after['is_reconciled'])

    def test_reconciliation_detects_shortage(self):
        summary_before = shift_reconciliation_summary(self.shift)
        net_sales = summary_before['net_sales']

        # Short by 500
        Handover.objects.create(
            number='HO-SHORT-01',
            shift=self.shift,
            salesperson=self.person,
            submitted_to=self.manager,
            expected_sales=net_sales,
            cash_received=net_sales - D('500.00'),
            card=D('0.00'),
            upi=D('0.00'),
            credit_sales=D('0.00'),
            expenses=D('0.00'),
            notes='Short by 500',
            recorded_by=self.user
        )

        summary_after = shift_reconciliation_summary(self.shift)
        self.assertEqual(summary_after['cash_variance'], D('-500.00'))
        self.assertEqual(summary_after['total_shortages'], D('500.00'))
        self.assertFalse(summary_after['is_reconciled'])
        self.assertTrue(any('Cash shortage' in issue for issue in summary_after['issues']))

    def test_approve_shift_balanced_and_exception_handling(self):
        # 1. Non-manager should be denied
        with self.assertRaises(PermissionDenied):
            approve_shift(self.shift, self.cashier)

        # 2. Shift has pending handover issue: approval without 10-char reason must fail
        with self.assertRaises(ValidationError):
            approve_shift(self.shift, self.user, exception_reason='Short')

        # 3. Approval with documented supervisor exception reason succeeds
        reason = "Operator Kailash Nath absent with permission; cash verified in drawer."
        event = approve_shift(self.shift, self.user, exception_reason=reason)
        self.assertIsNotNone(event)
        self.assertEqual(event.action, 'APPROVE_SHIFT')
        self.assertEqual(event.actor, self.user)
        self.assertEqual(event.reason, reason)

        # 4. Shift summary now marks is_approved = True
        summary = shift_reconciliation_summary(self.shift)
        self.assertTrue(summary['is_approved'])
        self.assertEqual(summary['approval_event'].pk, event.pk)

    def test_correct_reading_with_audit_trail(self):
        r1 = self.shift.readings.get(nozzle__number=1)
        original_closing = r1.closing_litres
        self.assertEqual(original_closing, D('150.000'))

        # 1. Non-manager cannot correct reading
        with self.assertRaises(PermissionDenied):
            correct_reading(r1, {'closing_litres': D('155.000')}, self.cashier, reason='Typo fix')

        # 2. Reason < 10 characters must fail
        with self.assertRaises(ValidationError):
            correct_reading(r1, {'closing_litres': D('155.000')}, self.user, reason='Too short')

        # 3. Successful correction with audit trail
        reason = "Corrected operator dispenser misreading from physical totalizer photo"
        updated_r1, audit_event = correct_reading(
            r1,
            {
                'closing_litres': D('155.000'),
                'testing_litres': D('5.000'),
                'closing_rupees': D('15500.000'),
                'remarks': 'Supervisor verified'
            },
            self.user,
            reason=reason
        )

        updated_r1.refresh_from_db()
        self.assertEqual(updated_r1.closing_litres, D('155.000'))
        self.assertEqual(updated_r1.testing_litres, D('5.000'))
        self.assertEqual(updated_r1.litres_sold, D('50.000'))  # 155 - 100 - 5 = 50
        self.assertEqual(updated_r1.closing_rupees, D('15500.000'))
        self.assertEqual(updated_r1.remarks, 'Supervisor verified')

        # Check AuditEvent
        self.assertEqual(audit_event.model_name, 'pump.Reading')
        self.assertEqual(audit_event.object_id, r1.pk)
        self.assertEqual(audit_event.action, 'CORRECT_READING')
        self.assertEqual(audit_event.actor, self.user)
        self.assertEqual(audit_event.reason, reason)
        self.assertEqual(audit_event.before['closing_litres'], '150.000')
        self.assertEqual(audit_event.after['closing_litres'], '155.000')

    def test_correct_reading_blocked_when_date_closed(self):
        # Close the business day
        day_close = BusinessDayClose.objects.create(
            date=self.date,
            status='CLOSED',
            closed_by=self.user,
            closed_at=timezone.now()
        )
        r1 = self.shift.readings.get(nozzle__number=1)

        with self.assertRaises(ValidationError) as cm:
            correct_reading(r1, {'closing_litres': D('160.000')}, self.user, reason='Attempt on locked date')
        self.assertIn('closed and locked', str(cm.exception))

    def test_reconciliation_views_http_access(self):
        self.client.force_login(self.user)

        # 1. Shift reconciliation screen returns 200 OK
        reconcile_url = reverse('shift_reconcile', args=[self.shift.pk])
        resp = self.client.get(reconcile_url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Shift 1 Reconciliation")
        self.assertContains(resp, "Nozzle Meter Readings")
        self.assertContains(resp, "Shift Financial Reconciliation")

        # 2. Reading correction screen returns 200 OK
        r1 = self.shift.readings.get(nozzle__number=1)
        correct_url = reverse('reading_correct', args=[r1.pk])
        resp_correct = self.client.get(correct_url)
        self.assertEqual(resp_correct.status_code, 200)
        self.assertContains(resp_correct, "Correct Nozzle 1 Reading")
        self.assertContains(resp_correct, "Authorized Meter Correction Form")
        self.assertContains(resp_correct, "Mandatory audit trail")

        # 3. Post correction via web form
        post_data = {
            'closing_litres': '152.000',
            'testing_litres': '2.000',
            'closing_rupees': '15200.000',
            'remarks': 'Fixed via UI',
            'reason': 'Adjusted operator reading following physical totalizer check',
        }
        post_resp = self.client.post(correct_url, post_data)
        self.assertEqual(post_resp.status_code, 302)  # Redirects back to shift_reconcile
        self.assertRedirects(post_resp, reconcile_url)

        r1.refresh_from_db()
        self.assertEqual(r1.closing_litres, D('152.000'))
        self.assertEqual(r1.testing_litres, D('2.000'))
