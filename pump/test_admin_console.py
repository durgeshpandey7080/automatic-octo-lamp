from decimal import Decimal
import datetime
from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.urls import reverse
from .models import (
    Shift, Salesperson, ManagerProfile, Handover, Debtor,
    DebtorTransaction, Expense, DigitalCollection, Reading,
    Nozzle, Tank, AuditEvent
)

User = get_user_model()

class AdminConsoleTestSuite(TestCase):
    def setUp(self):
        self.client = Client()
        self.superadmin = User.objects.create_superuser(
            username='test_superadmin',
            email='superadmin@test.com',
            password='AdminPassword123!'
        )
        self.regular_user = User.objects.create_user(
            username='test_operator',
            email='operator@test.com',
            password='OperatorPassword123!'
        )
        self.date = datetime.date(2026, 11, 15)
        self.shift = Shift.objects.create(date=self.date, number=1)
        self.salesperson = Salesperson.objects.create(name='Ramesh Yadav', active=True)
        self.manager = ManagerProfile.objects.create(name='Station Manager', phone='9876543210', active=True)
        self.debtor = Debtor.objects.create(name='Kisan Roadways', phone='9988776655', active=True)

        self.tank = Tank.objects.create(name='MS Tank 1', fuel='PETROL', capacity_litres=20000, low_stock_litres=2000)
        self.nozzle, _ = Nozzle.objects.get_or_create(number=1, defaults={'tank': self.tank})
        if self.nozzle.tank != self.tank:
            self.nozzle.tank = self.tank
            self.nozzle.save()
        self.reading = Reading.objects.create(
            shift=self.shift,
            nozzle=self.nozzle,
            salesperson=self.salesperson,
            opening_litres=Decimal('100.000'),
            closing_litres=Decimal('150.000'),
            testing_litres=Decimal('0.000'),
            unit_price=Decimal('100.00')
        )

        self.handover = Handover.objects.create(
            number='HO-TEST-001',
            shift=self.shift,
            salesperson=self.salesperson,
            submitted_to=self.manager,
            expected_sales=Decimal('5000.00'),
            cash_received=Decimal('4500.00'),
            card=Decimal('0.00'),
            drivetrack_plus=Decimal('500.00'),
            paytm_business=Decimal('0.00'),
            phonepe_business=Decimal('0.00'),
            credit_sales=Decimal('0.00'),
            expenses=Decimal('0.00'),
            notes='Initial test handover',
            recorded_by=self.superadmin
        )

        self.credit_sale = DebtorTransaction.objects.create(
            debtor=self.debtor,
            date=self.date,
            kind='SALE',
            amount=Decimal('1200.00'),
            quantity=Decimal('12.000'),
            saved_rate=Decimal('100.000'),
            vehicle_number='UP 53 T 1111',
            reference='CR-TEST-99',
            shift=self.shift,
            salesperson=self.salesperson,
            recorded_by=self.superadmin
        )

        self.expense = Expense.objects.create(
            date=self.date,
            voucher='V-EXP-001',
            amount=Decimal('350.00'),
            category='GENERATOR',
            source='SHIFT_CASH',
            shift=self.shift,
            salesperson=self.salesperson,
            description='Generator diesel test',
            recorded_by=self.superadmin
        )

        self.collection = DigitalCollection.objects.create(
            shift=self.shift,
            salesperson=self.salesperson,
            method='DRIVETRACK',
            amount=Decimal('500.00'),
            reference='TX-DT-001',
            terminal='POS-01',
            recorded_by=self.superadmin
        )

    def test_permission_denied_for_non_superadmin(self):
        """Regular operator cannot access the admin console or edit endpoints."""
        self.client.force_login(self.regular_user)
        res = self.client.get(reverse('admin_console'))
        self.assertEqual(res.status_code, 403)

        res_edit = self.client.get(reverse('admin_handover_edit', kwargs={'pk': self.handover.pk}))
        self.assertEqual(res_edit.status_code, 403)

        res_del = self.client.post(reverse('admin_handover_delete', kwargs={'pk': self.handover.pk}), {'reason': 'test'})
        self.assertEqual(res_del.status_code, 403)

    def test_superadmin_can_access_admin_console(self):
        """Superadmin can access the central Admin Console and view all tabs."""
        self.client.force_login(self.superadmin)
        res = self.client.get(reverse('admin_console'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'In-App Administration & Record Correction Console')
        self.assertContains(res, 'HO-TEST-001')

    def test_admin_edit_handover_with_audit(self):
        """Admin can edit handover amounts and an audit record is created."""
        self.client.force_login(self.superadmin)
        url = reverse('admin_handover_edit', kwargs={'pk': self.handover.pk})

        payload = {
            'submitted_to': self.manager.pk,
            'cash_received': '4200.00',
            'card': '300.00',
            'drivetrack_plus': '500.00',
            'paytm_business': '0.00',
            'phonepe_business': '0.00',
            'credit_sales': '0.00',
            'expenses': '0.00',
            'notes': 'Admin corrected cash and card swipe',
            'reason': 'Salesperson mistyped card swipe as cash'
        }
        res = self.client.post(url, payload)
        self.assertEqual(res.status_code, 302)

        self.handover.refresh_from_db()
        self.assertEqual(self.handover.cash_received, Decimal('4200.00'))
        self.assertEqual(self.handover.card, Decimal('300.00'))
        self.assertEqual(self.handover.expected_cash, Decimal('4200.00'))
        self.assertEqual(self.handover.status, 'Balanced')

        # Check AuditEvent
        audit = AuditEvent.objects.filter(model_name='pump.Handover', object_id=self.handover.pk).latest('created_at')
        self.assertEqual(audit.action, 'ADMIN_EDIT_HANDOVER')
        self.assertEqual(audit.actor, self.superadmin)
        self.assertIn('Salesperson mistyped', audit.reason)

    def test_admin_delete_handover_with_audit(self):
        """Admin can delete a handover and it is logged in audit."""
        self.client.force_login(self.superadmin)
        pk = self.handover.pk
        url = reverse('admin_handover_delete', kwargs={'pk': pk})

        res = self.client.post(url, {'reason': 'Duplicate handover entered by night shift'})
        self.assertEqual(res.status_code, 302)
        self.assertFalse(Handover.objects.filter(pk=pk).exists())

        audit = AuditEvent.objects.filter(model_name='pump.Handover', object_id=pk).latest('created_at')
        self.assertEqual(audit.action, 'ADMIN_DELETE_HANDOVER')
        self.assertEqual(audit.actor, self.superadmin)
        self.assertEqual(audit.after, {'deleted': True})

    def test_admin_edit_debtor_transaction_with_audit(self):
        """Admin can edit a debtor credit transaction."""
        self.client.force_login(self.superadmin)
        url = reverse('admin_debtor_transaction_edit', kwargs={'pk': self.credit_sale.pk})

        payload = {
            'debtor': self.debtor.pk,
            'kind': 'SALE',
            'amount': '1500.00',
            'quantity': '15.000',
            'saved_rate': '100.000',
            'vehicle_number': 'UP 53 T 9999',
            'reference': 'CR-TEST-99',
            'notes': 'Admin corrected volume from 12L to 15L',
            'reason': 'Operator recorded incomplete slip quantity'
        }
        res = self.client.post(url, payload)
        self.assertEqual(res.status_code, 302)

        self.credit_sale.refresh_from_db()
        self.assertEqual(self.credit_sale.amount, Decimal('1500.00'))
        self.assertEqual(self.credit_sale.vehicle_number, 'UP 53 T 9999')
        self.assertEqual(self.debtor.balance, Decimal('1500.00'))

        audit = AuditEvent.objects.filter(model_name='pump.DebtorTransaction', object_id=self.credit_sale.pk).latest('created_at')
        self.assertEqual(audit.action, 'ADMIN_EDIT_DEBTOR_TRANSACTION')

    def test_admin_delete_debtor_transaction(self):
        """Admin can delete a debtor transaction with balance readjustment."""
        self.client.force_login(self.superadmin)
        pk = self.credit_sale.pk
        url = reverse('admin_debtor_transaction_delete', kwargs={'pk': pk})

        res = self.client.post(url, {'reason': 'Slip was voided due to pump test'})
        self.assertEqual(res.status_code, 302)
        self.assertFalse(DebtorTransaction.objects.filter(pk=pk).exists())
        self.assertEqual(self.debtor.balance, Decimal('0.00'))

    def test_admin_edit_reading_with_audit(self):
        """Admin can edit meter readings and litres sold recomputes."""
        self.client.force_login(self.superadmin)
        url = reverse('admin_reading_edit', kwargs={'pk': self.reading.pk})

        payload = {
            'salesperson': self.salesperson.pk,
            'opening_litres': '100.000',
            'closing_litres': '180.000',
            'testing_litres': '0.000',
            'unit_price': '100.00',
            'remarks': 'Meter correction',
            'reason': 'Closing meter reading was incorrectly noted as 150 instead of 180'
        }
        res = self.client.post(url, payload)
        self.assertEqual(res.status_code, 302)

        self.reading.refresh_from_db()
        self.assertEqual(self.reading.closing_litres, Decimal('180.000'))
        self.assertEqual(self.reading.litres_sold, Decimal('80.000'))
        self.assertEqual(self.reading.expected_amount, Decimal('8000.00'))

        audit = AuditEvent.objects.filter(model_name='pump.Reading', object_id=self.reading.pk).latest('created_at')
        self.assertEqual(audit.action, 'ADMIN_EDIT_READING')

    def test_admin_edit_and_delete_expense(self):
        """Admin can edit and delete expenses."""
        self.client.force_login(self.superadmin)
        edit_url = reverse('admin_expense_edit', kwargs={'pk': self.expense.pk})
        res = self.client.post(edit_url, {
            'voucher': 'V-EXP-001',
            'amount': '450.00',
            'category': 'GENERATOR',
            'source': 'SHIFT_CASH',
            'salesperson': self.salesperson.pk,
            'description': 'Updated generator diesel amount',
            'payment_method': 'CASH',
            'status': 'APPROVED',
            'reason': 'Voucher invoice verified at 450'
        })
        self.assertEqual(res.status_code, 302)
        self.expense.refresh_from_db()
        self.assertEqual(self.expense.amount, Decimal('450.00'))

        # Delete
        del_url = reverse('admin_expense_delete', kwargs={'pk': self.expense.pk})
        res_del = self.client.post(del_url, {'reason': 'Duplicate voucher'})
        self.assertEqual(res_del.status_code, 302)
        self.assertFalse(Expense.objects.filter(pk=self.expense.pk).exists())
