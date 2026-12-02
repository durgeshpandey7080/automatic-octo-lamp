from datetime import timedelta
from decimal import Decimal as D
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from .models import (
    Tank, Salesperson, TankOpening, FuelDelivery, TankDip,
    FuelStockAdjustment, Expense, AuditEvent, BusinessDayClose
)
from .stock import save_stock_entry, stock_summary
from .services import save_shift, save_expense


class Phase4StockAndExpenseTests(TestCase):
    def setUp(self):
        call_command('seed_demo', verbosity=0)
        User = get_user_model()
        self.user = User.objects.create_user('stock-mgr', password='password')
        self.supervisor = User.objects.create_user('supervisor-user', password='password', is_staff=True)
        self.person = Salesperson.objects.create(name='Stock Salesperson')
        self.petrol_tank = Tank.objects.get(fuel='PETROL')
        self.diesel_tank = Tank.objects.get(fuel='DIESEL')
        self.date = timezone.localdate() - timedelta(days=2)

    def set_opening(self, tank=None, litres=D('2000.000')):
        tank = tank or self.petrol_tank
        return save_stock_entry('opening', {
            'tank': tank,
            'date': self.date,
            'litres': litres,
        }, self.user)

    def record_full_day_shifts(self, date=None):
        date = date or self.date
        save_shift(
            date, 1,
            [{'salesperson': self.person, 'opening_litres': D('100.000'), 'closing_litres': D('110.000')} for _ in range(8)],
            {'PETROL': D('100.000'), 'DIESEL': D('90.000')}
        )
        return save_shift(
            date, 2,
            [{'salesperson': self.person, 'opening_litres': D('110.000'), 'closing_litres': D('120.000')} for _ in range(8)],
            {'PETROL': D('100.000'), 'DIESEL': D('90.000')}
        )

    # ------------------ Stock Management Tests ------------------

    def test_stock_adjustments_affect_expected_stock_and_dip_variance(self):
        """Verify gain, evaporation, and calibration adjustments update book stock and dip variance."""
        self.set_opening(self.petrol_tank, D('2000.000'))
        close_shift = self.record_full_day_shifts(self.date)

        # Record a fuel delivery of 1000 L
        save_stock_entry('delivery', {
            'tank': self.petrol_tank,
            'date': self.date,
            'litres': D('1000.000'),
            'invoice': 'INV-PHASE4-01',
            'supplier': 'HPCL Depot',
            'notes': 'Normal tanker unload',
        }, self.user)

        # 4 petrol nozzles * 10L shift 1 + 4 nozzles * 10L shift 2 = 80L sold
        summary_before = stock_summary(self.petrol_tank, self.date)
        self.assertEqual(summary_before['sold'], D('80.000'))
        self.assertEqual(summary_before['expected'], D('2920.000'))  # 2000 + 1000 - 80

        # Record a GAIN adjustment (+25 L)
        adj_gain = save_stock_entry('adjustment', {
            'tank': self.petrol_tank,
            'date': self.date,
            'kind': 'GAIN',
            'direction': 'IN',
            'litres': D('25.000'),
            'reason': 'Excess stock found on density temperature recalibration',
            'reference': 'MEMO-GAIN-01',
            'authorized_by': self.supervisor,
        }, self.user)
        self.assertEqual(adj_gain.signed_litres, D('25.000'))

        summary_mid = stock_summary(self.petrol_tank, self.date)
        self.assertEqual(summary_mid['adjustments_in'], D('25.000'))
        self.assertEqual(summary_mid['adjustments_out'], D('0.000'))
        self.assertEqual(summary_mid['net_adjustments'], D('25.000'))
        self.assertEqual(summary_mid['expected'], D('2945.000'))  # 2920 + 25

        # Record an EVAPORATION loss adjustment (-10 L)
        adj_loss = save_stock_entry('adjustment', {
            'tank': self.petrol_tank,
            'date': self.date,
            'kind': 'EVAPORATION',
            'direction': 'OUT',
            'litres': D('10.000'),
            'reason': 'Approved monthly evaporation handling allowance',
            'reference': 'MEMO-EVAP-01',
            'authorized_by': self.supervisor,
        }, self.user)
        self.assertEqual(adj_loss.signed_litres, D('-10.000'))

        summary_after = stock_summary(self.petrol_tank, self.date)
        self.assertEqual(summary_after['adjustments_in'], D('25.000'))
        self.assertEqual(summary_after['adjustments_out'], D('10.000'))
        self.assertEqual(summary_after['net_adjustments'], D('15.000'))
        self.assertEqual(summary_after['expected'], D('2935.000'))  # 2920 + 15

        # Record closing dip with physical 2930 L
        dip = save_stock_entry('dip', {
            'tank': self.petrol_tank,
            'shift': close_shift,
            'physical_litres': D('2930.000'),
            'notes': 'Measured dip after shift 2',
        }, self.user)

        # Variance: physical (2930) - expected (2935) = -5 L
        self.assertEqual(dip.expected_litres, D('2935.000'))
        self.assertEqual(dip.variance, D('-5.000'))

        # Verify AuditEvents logged for stock adjustments
        audit_gain = AuditEvent.objects.filter(
            action='CREATE_STOCK_ADJUSTMENT',
            object_id=adj_gain.pk
        ).first()
        self.assertIsNotNone(audit_gain)
        self.assertEqual(audit_gain.actor, self.user)
        self.assertEqual(audit_gain.after['kind'], 'GAIN')

    def test_stock_adjustment_validation_rules(self):
        """Verify strict validations on stock adjustments."""
        # Cannot adjust tank before opening stock is set
        with self.assertRaises(ValidationError):
            save_stock_entry('adjustment', {
                'tank': self.diesel_tank,
                'date': self.date,
                'kind': 'LOSS',
                'direction': 'OUT',
                'litres': D('10.000'),
                'reason': 'Sample loss testing',
                'reference': 'REF-NO-OPEN',
            }, self.user)

        self.set_opening(self.diesel_tank, D('3000.000'))

        # Date before opening
        with self.assertRaises(ValidationError):
            save_stock_entry('adjustment', {
                'tank': self.diesel_tank,
                'date': self.date - timedelta(days=1),
                'kind': 'LOSS',
                'direction': 'OUT',
                'litres': D('10.000'),
                'reason': 'Past date before opening',
                'reference': 'REF-BEFORE-OPEN',
            }, self.user)

        # Future date
        with self.assertRaises(ValidationError):
            save_stock_entry('adjustment', {
                'tank': self.diesel_tank,
                'date': timezone.localdate() + timedelta(days=1),
                'kind': 'LOSS',
                'direction': 'OUT',
                'litres': D('10.000'),
                'reason': 'Future date adjustment',
                'reference': 'REF-FUTURE',
            }, self.user)

        # Excess capacity
        with self.assertRaises(ValidationError):
            save_stock_entry('adjustment', {
                'tank': self.diesel_tank,
                'date': self.date,
                'kind': 'GAIN',
                'direction': 'IN',
                'litres': D('999999.000'),
                'reason': 'Exceeds capacity testing',
                'reference': 'REF-OVERCAP',
            }, self.user)

    # ------------------ Expense Management Tests ------------------

    def test_expense_new_categories_and_payment_methods(self):
        """Verify new configurable expense categories and payment methods."""
        categories = ['SALARY', 'ELECTRICITY', 'GENERATOR', 'CLEANING', 'BANKING', 'SUPPLIES', 'MAINTENANCE']
        for i, cat in enumerate(categories):
            exp = save_expense({
                'date': self.date,
                'category': cat,
                'description': f'Test expense for {cat}',
                'payee': f'Vendor {i}',
                'voucher': f'VOUCH-PH4-{i}',
                'amount': D('250.00'),
                'source': 'STATION_CASH',
                'payment_method': 'CASH',
                'notes': f'Note for {cat}',
            }, self.user)
            self.assertEqual(exp.category, cat)
            self.assertEqual(exp.payment_method, 'CASH')
            self.assertEqual(exp.status, 'APPROVED')
            self.assertEqual(exp.approved_by, self.user)

        # Test Bank Transfer, UPI, POS, and Cheque payment methods
        exp_bank = save_expense({
            'date': self.date,
            'category': 'ELECTRICITY',
            'description': 'Electricity bill payment',
            'payee': 'State Electricity Board',
            'voucher': 'VOUCH-BANK-01',
            'amount': D('4500.00'),
            'source': 'BANK',
            'payment_method': 'BANK',
        }, self.user)
        self.assertEqual(exp_bank.source, 'BANK')
        self.assertEqual(exp_bank.payment_method, 'BANK')

        exp_upi = save_expense({
            'date': self.date,
            'category': 'SUPPLIES',
            'description': 'Printer cartridge and paper',
            'payee': 'Stationery Store',
            'voucher': 'VOUCH-UPI-01',
            'amount': D('1200.00'),
            'source': 'UPI',
            'payment_method': 'UPI',
        }, self.user)
        self.assertEqual(exp_upi.source, 'UPI')
        self.assertEqual(exp_upi.payment_method, 'UPI')

        exp_pos = save_expense({
            'date': self.date,
            'category': 'MAINTENANCE',
            'description': 'Hardware store purchase',
            'payee': 'Apex Hardware',
            'voucher': 'VOUCH-POS-01',
            'amount': D('850.00'),
            'source': 'POS',
            'payment_method': 'POS',
        }, self.user)
        self.assertEqual(exp_pos.source, 'POS')
        self.assertEqual(exp_pos.payment_method, 'POS')

        exp_cheque = save_expense({
            'date': self.date,
            'category': 'GENERATOR',
            'description': 'Generator annual servicing',
            'payee': 'Cummins Service Centre',
            'voucher': 'VOUCH-CHQ-01',
            'amount': D('3500.00'),
            'source': 'CHEQUE',
            'payment_method': 'CHEQUE',
        }, self.user)
        self.assertEqual(exp_cheque.source, 'CHEQUE')
        self.assertEqual(exp_cheque.payment_method, 'CHEQUE')

        # Check AuditEvent creation
        audit = AuditEvent.objects.filter(action='CREATE_EXPENSE', object_id=exp_cheque.pk).first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.after['voucher'], 'VOUCH-CHQ-01')

    def test_expense_filtering_views(self):
        """Verify the expenses list view supports category, method, status and search filtering."""
        save_expense({
            'date': self.date,
            'category': 'ELECTRICITY',
            'description': 'Electricity EB Bill',
            'payee': 'EB Board',
            'voucher': 'V-FLT-1',
            'amount': D('3000.00'),
            'source': 'BANK',
            'payment_method': 'BANK',
        }, self.user)

        save_expense({
            'date': self.date,
            'category': 'CLEANING',
            'description': 'Sanitation supplies',
            'payee': 'Clean Care Ltd',
            'voucher': 'V-FLT-2',
            'amount': D('400.00'),
            'source': 'UPI',
            'payment_method': 'UPI',
        }, self.user)

        self.client.force_login(self.user)

        # Filter by category
        res_cat = self.client.get('/expenses/?category=ELECTRICITY')
        self.assertEqual(res_cat.status_code, 200)
        self.assertContains(res_cat, 'Electricity EB Bill')
        self.assertNotContains(res_cat, 'Sanitation supplies')

        # Filter by payment method
        res_method = self.client.get('/expenses/?payment_method=UPI')
        self.assertEqual(res_method.status_code, 200)
        self.assertContains(res_method, 'Sanitation supplies')
        self.assertNotContains(res_method, 'Electricity EB Bill')

        # Search by keyword
        res_search = self.client.get('/expenses/?q=Clean+Care')
        self.assertEqual(res_search.status_code, 200)
        self.assertContains(res_search, 'Sanitation supplies')
        self.assertNotContains(res_search, 'Electricity EB Bill')

    def test_expense_approval_flow(self):
        """Verify supervisor approval of pending expenses."""
        pending_exp = Expense.objects.create(
            date=self.date,
            category='GENERATOR',
            description='Emergency fuel for generator',
            payee='Local vendor',
            voucher='V-PEND-01',
            amount=D('1500.00'),
            source='STATION_CASH',
            payment_method='CASH',
            status='PENDING',
            recorded_by=self.user,
        )
        self.assertEqual(pending_exp.status, 'PENDING')
        self.assertIsNone(pending_exp.approved_by)

        self.client.force_login(self.supervisor)
        post_res = self.client.post(f'/expenses/{pending_exp.pk}/approve/')
        self.assertEqual(post_res.status_code, 302)

        pending_exp.refresh_from_db()
        self.assertEqual(pending_exp.status, 'APPROVED')
        self.assertEqual(pending_exp.approved_by, self.supervisor)
        self.assertIsNotNone(pending_exp.approved_at)

        # AuditEvent verified
        audit = AuditEvent.objects.filter(action='APPROVE_EXPENSE', object_id=pending_exp.pk).first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.actor, self.supervisor)

    def test_tank_stock_view_product_summaries(self):
        """Verify /stock/ returns 200 and includes product summaries and adjustments."""
        self.set_opening(self.petrol_tank, D('2000.000'))
        self.set_opening(self.diesel_tank, D('4000.000'))

        save_stock_entry('adjustment', {
            'tank': self.petrol_tank,
            'date': self.date,
            'kind': 'CALIBRATION',
            'direction': 'OUT',
            'litres': D('5.000'),
            'reason': 'Dispenser nozzle volumetric test run',
            'reference': 'CALIB-NOZZLE-01',
            'authorized_by': self.supervisor,
        }, self.user)

        self.client.force_login(self.user)
        response = self.client.get('/stock/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Product-level Inventory Totals')
        self.assertContains(response, 'Petrol (MS)')
        self.assertContains(response, 'Diesel (HSD)')
        self.assertContains(response, 'Authorized stock adjustments')
        self.assertContains(response, 'CALIB-NOZZLE-01')
