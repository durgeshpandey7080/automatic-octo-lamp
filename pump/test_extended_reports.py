import datetime
from decimal import Decimal
from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.urls import reverse

from .models import (
    Shift, Reading, DailyFuelPrice, Tank, Nozzle,
    Debtor, DebtorTransaction, TankDip, TankOpening, FuelDelivery,
    Salesperson, ManagerProfile, Expense
)


class ExtendedReportsTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='report_tester',
            password='Password123!',
            is_staff=True
        )
        self.client = Client()
        self.client.login(username='report_tester', password='Password123!')

        # Set up test tanks and nozzles
        self.tank_ms = Tank.objects.create(name='Tank 1 MS', fuel='PETROL', capacity_litres=20000)
        self.tank_hsd = Tank.objects.create(name='Tank 2 HSD', fuel='DIESEL', capacity_litres=25000)

        self.nozzle_ms = Nozzle.objects.create(number=1, tank=self.tank_ms)
        self.nozzle_hsd = Nozzle.objects.create(number=2, tank=self.tank_hsd)

        self.test_date = datetime.date(2026, 10, 19)
        DailyFuelPrice.objects.create(date=self.test_date, fuel='PETROL', price_per_litre=Decimal('96.50'))
        DailyFuelPrice.objects.create(date=self.test_date, fuel='DIESEL', price_per_litre=Decimal('89.20'))

        self.shift = Shift.objects.create(date=self.test_date, number=1)
        Reading.objects.create(
            shift=self.shift,
            nozzle=self.nozzle_ms,
            opening_litres=Decimal('1000.000'),
            closing_litres=Decimal('1250.000'),
            testing_litres=Decimal('5.000')
        )
        Reading.objects.create(
            shift=self.shift,
            nozzle=self.nozzle_hsd,
            opening_litres=Decimal('2000.000'),
            closing_litres=Decimal('2600.000'),
            testing_litres=Decimal('0.000')
        )

        self.salesperson = Salesperson.objects.create(name='Ramesh DSM')
        self.manager = ManagerProfile.objects.create(name='Vikram Manager')

        # Customer & credit transactions
        self.debtor = Debtor.objects.create(
            name='National Logistics Fleet',
            phone='9876543210',
            address='Transport Nagar, Kanpur'
        )
        DebtorTransaction.objects.create(
            debtor=self.debtor,
            date=self.test_date,
            kind='SALE',
            amount=Decimal('4500.00'),
            quantity=Decimal('50.000'),
            saved_rate=Decimal('90.00'),
            vehicle_number='UP70AB1234',
            reference='SLIP-101',
            shift=self.shift,
            salesperson=self.salesperson,
            recorded_by=self.user
        )
        DebtorTransaction.objects.create(
            debtor=self.debtor,
            date=self.test_date,
            kind='PAYMENT',
            amount=Decimal('2000.00'),
            payment_method='CASH',
            received_by=self.manager,
            reference='REC-555',
            recorded_by=self.user
        )

        # Tank stock records
        TankOpening.objects.create(
            tank=self.tank_ms,
            date=self.test_date,
            litres=Decimal('10000.000'),
            recorded_by=self.user
        )
        FuelDelivery.objects.create(
            tank=self.tank_ms,
            date=self.test_date,
            litres=Decimal('5000.000'),
            invoice='INV-9988',
            supplier='HPCL Mathura Terminal',
            recorded_by=self.user
        )
        TankDip.objects.create(
            shift=self.shift,
            tank=self.tank_ms,
            physical_litres=Decimal('14755.000'),
            expected_litres=Decimal('14755.000'),
            recorded_by=self.user
        )

        Expense.objects.create(
            date=self.test_date,
            category='ELECTRICITY',
            description='Station power bill',
            amount=Decimal('450.00'),
            voucher='V-1001',
            source='STATION_CASH',
            status='APPROVED',
            approved_by=self.user,
            recorded_by=self.user
        )

    def test_sales_summary_views(self):
        # 1. HTML View
        url = reverse('report_sales_summary') + f'?start_date={self.test_date}&end_date={self.test_date}'
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Monthly Sales Summary')
        self.assertIn('day_rows', res.context)
        self.assertGreater(res.context['total_gross_turnover'], Decimal('0'))

        # 2. Print View
        purl = reverse('report_sales_summary_print') + f'?start_date={self.test_date}&end_date={self.test_date}'
        pres = self.client.get(purl)
        self.assertEqual(pres.status_code, 200)

        # 3. PDF Export
        pdf_url = reverse('report_sales_summary_pdf') + f'?start_date={self.test_date}&end_date={self.test_date}'
        pdf_res = self.client.get(pdf_url)
        self.assertEqual(pdf_res.status_code, 200)
        self.assertEqual(pdf_res['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_res.content.startswith(b'%PDF'))

        # 4. Excel Export
        xlsx_url = reverse('report_sales_summary_xlsx') + f'?start_date={self.test_date}&end_date={self.test_date}'
        xlsx_res = self.client.get(xlsx_url)
        self.assertEqual(xlsx_res.status_code, 200)
        self.assertTrue('spreadsheetml' in xlsx_res['Content-Type'])
        self.assertTrue(xlsx_res.content.startswith(b'PK'))

    def test_customer_statement_views(self):
        # 1. HTML View
        url = reverse('report_customer_statement') + f'?debtor_id={self.debtor.id}&start_date={self.test_date}&end_date={self.test_date}'
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Customer Fleet Invoice')
        self.assertEqual(res.context['selected_debtor'].id, self.debtor.id)
        self.assertEqual(res.context['closing_balance'], Decimal('2500.00'))

        # 2. Print View
        purl = reverse('report_customer_statement_print') + f'?debtor_id={self.debtor.id}&start_date={self.test_date}&end_date={self.test_date}'
        pres = self.client.get(purl)
        self.assertEqual(pres.status_code, 200)

        # 3. PDF Export
        pdf_url = reverse('report_customer_statement_pdf') + f'?debtor_id={self.debtor.id}&start_date={self.test_date}&end_date={self.test_date}'
        pdf_res = self.client.get(pdf_url)
        self.assertEqual(pdf_res.status_code, 200)
        self.assertEqual(pdf_res['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_res.content.startswith(b'%PDF'))

    def test_tank_loss_gain_views(self):
        # 1. HTML View
        url = reverse('report_tank_loss_gain') + f'?tank_id={self.tank_ms.id}&start_date={self.test_date}&end_date={self.test_date}'
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Tank Stock Loss / Gain Register')
        self.assertIn('report_rows', res.context)
        self.assertGreater(len(res.context['report_rows']), 0)

        # 2. Print View
        purl = reverse('report_tank_loss_gain_print') + f'?tank_id={self.tank_ms.id}&start_date={self.test_date}&end_date={self.test_date}'
        pres = self.client.get(purl)
        self.assertEqual(pres.status_code, 200)

        # 3. PDF Export
        pdf_url = reverse('report_tank_loss_gain_pdf') + f'?tank_id={self.tank_ms.id}&start_date={self.test_date}&end_date={self.test_date}'
        pdf_res = self.client.get(pdf_url)
        self.assertEqual(pdf_res.status_code, 200)
        self.assertEqual(pdf_res['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_res.content.startswith(b'%PDF'))

    def test_profit_loss_views(self):
        # 1. HTML View
        url = reverse('report_profit_loss') + f'?start_date={self.test_date}&end_date={self.test_date}'
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Dealership Profit')
        self.assertGreater(res.context['total_gross_margin'], Decimal('0'))
        self.assertEqual(res.context['total_expenses'], Decimal('450.00'))
        self.assertEqual(res.context['net_operating_profit'], res.context['total_gross_margin'] - Decimal('450.00'))

        # 2. Print View
        purl = reverse('report_profit_loss_print') + f'?start_date={self.test_date}&end_date={self.test_date}'
        pres = self.client.get(purl)
        self.assertEqual(pres.status_code, 200)

        # 3. PDF Export
        pdf_url = reverse('report_profit_loss_pdf') + f'?start_date={self.test_date}&end_date={self.test_date}'
        pdf_res = self.client.get(pdf_url)
        self.assertEqual(pdf_res.status_code, 200)
        self.assertEqual(pdf_res['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_res.content.startswith(b'%PDF'))

        # 4. Excel Export
        xlsx_url = reverse('report_profit_loss_xlsx') + f'?start_date={self.test_date}&end_date={self.test_date}'
        xlsx_res = self.client.get(xlsx_url)
        self.assertEqual(xlsx_res.status_code, 200)
        self.assertTrue('spreadsheetml' in xlsx_res['Content-Type'])
        self.assertTrue(xlsx_res.content.startswith(b'PK'))

    def test_credit_customers_views(self):
        # 1. HTML View
        url = reverse('report_credit_customers') + f'?start_date={self.test_date}&end_date={self.test_date}'
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Credit Customer Master')
        self.assertContains(res, 'National Logistics Fleet')
        self.assertEqual(res.context['total_customers_count'], 1)
        self.assertEqual(res.context['total_period_sales'], Decimal('4500.00'))
        self.assertEqual(res.context['total_period_payments'], Decimal('2000.00'))
        self.assertEqual(res.context['total_closing_balance'], Decimal('2500.00'))

        # 2. Print View
        purl = reverse('report_credit_customers_print') + f'?start_date={self.test_date}&end_date={self.test_date}'
        pres = self.client.get(purl)
        self.assertEqual(pres.status_code, 200)
        self.assertContains(pres, 'National Logistics Fleet')

        # 3. PDF Export
        pdf_url = reverse('report_credit_customers_pdf') + f'?start_date={self.test_date}&end_date={self.test_date}'
        pdf_res = self.client.get(pdf_url)
        self.assertEqual(pdf_res.status_code, 200)
        self.assertEqual(pdf_res['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_res.content.startswith(b'%PDF'))

        # 4. Excel Export
        xlsx_url = reverse('report_credit_customers_xlsx') + f'?start_date={self.test_date}&end_date={self.test_date}'
        xlsx_res = self.client.get(xlsx_url)
        self.assertEqual(xlsx_res.status_code, 200)
        self.assertTrue('spreadsheetml' in xlsx_res['Content-Type'])
        self.assertTrue(xlsx_res.content.startswith(b'PK'))

    def test_drivetrack_plus_integration(self):
        # 1. Debtor payment using DRIVETRACK
        dt_payment = DebtorTransaction.objects.create(
            debtor=self.debtor,
            date=self.test_date,
            kind='PAYMENT',
            amount=Decimal('1000.00'),
            payment_method='DRIVETRACK',
            received_by=self.manager,
            reference='REC-DT-01',
            recorded_by=self.user
        )
        self.assertEqual(dt_payment.payment_method, 'DRIVETRACK')
        self.assertEqual(dt_payment.get_payment_method_display(), 'Drive Track Plus')

        # 2. Verify display in customer statement
        stmt_url = reverse('report_customer_statement') + f'?debtor_id={self.debtor.id}&start_date={self.test_date}&end_date={self.test_date}'
        res = self.client.get(stmt_url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Drive Track Plus')

        # 3. Handover with Drive Track Plus
        from .models import Handover
        ho = Handover.objects.create(
            number='HO-TEST-DT',
            shift=self.shift,
            salesperson=self.salesperson,
            submitted_to=self.manager,
            expected_sales=Decimal('7600.00'),
            cash_received=Decimal('5500.00'),
            card=Decimal('1000.00'),
            drivetrack_plus=Decimal('600.00'),
            paytm_business=Decimal('0.00'),
            phonepe_business=Decimal('0.00'),
            credit_sales=Decimal('500.00'),
            expenses=Decimal('0.00'),
            notes='DT Plus test',
            recorded_by=self.user
        )
        self.assertEqual(ho.drivetrack_plus, Decimal('600.00'))
        self.assertEqual(ho.expected_cash, Decimal('5500.00'))
        self.assertEqual(ho.variance, Decimal('0.00'))
        self.assertEqual(ho.status, 'Balanced')

        # 4. Verify in shift reconcile
        rec_url = reverse('shift_reconcile', args=[self.shift.id])
        rec_res = self.client.get(rec_url)
        self.assertEqual(rec_res.status_code, 200)
        self.assertContains(rec_res, 'Drive Track Plus (HPCL Fleet Card)')

    def test_forecourt_debtor_credit_fuel_sale_fullscreen_and_autocalc(self):
        """
        Verify the enhanced full-screen Debtor Fuel Sale screen:
        1. credit_sale_add renders full-screen forecourt template with live fuel rates.
        2. Live prices match today's selling price (MS & HSD).
        3. Bi-directional calculation and rounding tolerance in save_credit_sale.
        """
        # 1. GET credit sale screen
        url = reverse('credit_sale_add')
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertTemplateUsed(res, 'pump/credit_sale_form.html')
        self.assertIn('today_prices', res.context)
        self.assertEqual(res.context['today_prices']['PETROL'], 96.50)
        self.assertEqual(res.context['today_prices']['DIESEL'], 89.20)
        self.assertContains(res, 'forecourt-full-screen-ledger')
        self.assertContains(res, 'LIVE AUTO-CALCULATION')
        self.assertContains(res, 'SELLING RATE (₹/L)')
        self.assertContains(res, 'FUEL QUANTITY (L)')
        self.assertContains(res, 'TOTAL AMOUNT (₹)')

        # 2. Test saving a credit sale with fuel product, quantity and rate
        # Setup 8-reading shift for salesperson
        nozzles = [self.nozzle_ms, self.nozzle_hsd]
        for n in range(3, 9):
            tank = self.tank_ms if n % 2 == 1 else self.tank_hsd
            nozzles.append(Nozzle.objects.create(number=n, tank=tank))
        
        full_shift = Shift.objects.create(date=self.test_date, number=2)
        for noz in nozzles:
            price = Decimal('96.50') if noz.tank.fuel == 'PETROL' else Decimal('89.20')
            Reading.objects.create(
                shift=full_shift,
                nozzle=noz,
                salesperson=self.salesperson,
                opening_litres=Decimal('100.000'),
                closing_litres=Decimal('200.000'),
                testing_litres=Decimal('0.000'),
                unit_price=price
            )

        from .services import save_credit_sale
        payload = {
            'shift': full_shift,
            'salesperson': self.salesperson,
            'fuel_product': 'PETROL',
            'quantity': Decimal('10.000'),
            'saved_rate': Decimal('96.500'),
            'amount': Decimal('965.00'),
            'vehicle_number': 'UP 53 AB 1234',
            'reference': 'CR-TEST-AUTOCALC-1',
            'notes': 'Forecourt full-screen auto-calc test'
        }
        entry = save_credit_sale(self.debtor, payload, self.user)
        self.assertIsNotNone(entry.pk)
        self.assertEqual(entry.kind, 'SALE')
        self.assertEqual(entry.fuel_product, 'PETROL')
        self.assertEqual(entry.quantity, Decimal('10.000'))
        self.assertEqual(entry.saved_rate, Decimal('96.500'))
        self.assertEqual(entry.amount, Decimal('965.00'))
        self.assertEqual(entry.vehicle_number, 'UP 53 AB 1234')

        # 3. Test rounding tolerance (entry amount 482.52 with expected 482.50)
        payload_rounded = {
            'shift': full_shift,
            'salesperson': self.salesperson,
            'fuel_product': 'PETROL',
            'quantity': Decimal('5.000'),
            'saved_rate': Decimal('96.500'),
            'amount': Decimal('482.52'), # 5 * 96.50 = 482.50 (+2 paise difference)
            'vehicle_number': 'UP 53 XY 9999',
            'reference': 'CR-TEST-ROUNDING-TOLERANCE',
            'notes': 'Rounding tolerance verification'
        }
        entry_rounded = save_credit_sale(self.debtor, payload_rounded, self.user)
        # Should normalize to exact product: 482.50
        self.assertEqual(entry_rounded.amount, Decimal('482.50'))

    def test_handover_drivetrack_plus_deduction_and_linkage(self):
        """Verify Drive Track Plus payment deduction on the cash handover page and services."""
        from .models import DigitalCollection, Handover
        from .services import handover_adjustments
        from .operations import digital_totals
        from .forms import HandoverForm

        # 1. Create a DigitalCollection for Drive Track Plus on self.shift
        dc = DigitalCollection.objects.create(
            shift=self.shift,
            salesperson=self.salesperson,
            method='DRIVETRACK',
            amount=Decimal('750.00'),
            reference='DT-CARD-SWIPE-999',
            terminal='POS-HPCL-01',
            recorded_by=self.user
        )

        # 2. Check handover_adjustments returns collections
        adj = handover_adjustments(self.shift, self.salesperson)
        self.assertIn('collections', adj)
        self.assertEqual(len(adj['collections']), 1)
        self.assertEqual(adj['collections'][0].amount, Decimal('750.00'))
        self.assertEqual(adj['collections'][0].method, 'DRIVETRACK')

        # 3. Check digital_totals captures drivetrack_plus
        dt = digital_totals(self.shift, self.salesperson)
        self.assertIsNotNone(dt)
        self.assertEqual(dt['drivetrack_plus'], Decimal('750.00'))

        # 4. Check HandoverForm disables drivetrack_plus and pre-fills it
        ho_instance = Handover(shift=self.shift, salesperson=self.salesperson, expected_sales=Decimal('5000.00'))
        form = HandoverForm(instance=ho_instance)
        self.assertTrue(form.fields['drivetrack_plus'].disabled)
        self.assertEqual(form.initial['drivetrack_plus'], Decimal('750.00'))

        # 5. Check Handover model expected_cash calculation
        # expected_sales 5000, drivetrack_plus 750, card 500 -> expected_cash should be 3750
        ho = Handover.objects.create(
            number='HO-DT-VERIFY-1',
            shift=self.shift,
            salesperson=self.salesperson,
            submitted_to=self.manager,
            expected_sales=Decimal('5000.00'),
            cash_received=Decimal('3750.00'),
            card=Decimal('500.00'),
            drivetrack_plus=Decimal('750.00'),
            paytm_business=Decimal('0.00'),
            phonepe_business=Decimal('0.00'),
            credit_sales=Decimal('0.00'),
            expenses=Decimal('0.00'),
            notes='Drive track plus verified deduction',
            recorded_by=self.user
        )
        self.assertEqual(ho.expected_cash, Decimal('3750.00'))
        self.assertEqual(ho.variance, Decimal('0.00'))
        self.assertEqual(ho.status, 'Balanced')
        # Total collections includes cash + card + drivetrack = 3750 + 500 + 750 = 5000
        self.assertEqual(ho.total_collections, Decimal('5000.00'))

        # 6. Verify handover_detail view GET renders Drive Track Plus in receipt
        url = reverse('handover_detail', kwargs={'shift_id': self.shift.pk, 'person_id': self.salesperson.pk})
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Drive Track Plus')
        self.assertContains(res, 'Collections (cash + card + Drive Track + UPI)')
        self.assertContains(res, '750.00')

