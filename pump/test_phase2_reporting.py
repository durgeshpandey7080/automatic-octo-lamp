import datetime
from decimal import Decimal as D
import io
import openpyxl

from django.test import TestCase, Client
from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .models import Shift, Reading, Salesperson, Nozzle, Tank, DailyFuelPrice, Handover, ManagerProfile
from .services import save_shift


class Phase2ReportingTests(TestCase):
    def setUp(self):
        call_command('seed_demo', verbosity=0)
        self.user = get_user_model().objects.create_user('testowner', is_staff=True, is_superuser=True)
        self.client = Client()
        self.person = Salesperson.objects.create(name='Mohan Lal', active=True)
        self.manager = ManagerProfile.objects.create(name='Ashok Singh', phone='9876543210')
        self.date = timezone.localdate() - datetime.timedelta(days=1)

        # Create a test shift with full rupee & litre readings
        rows = [
            dict(
                salesperson=self.person,
                opening_litres=D('100.000'),
                closing_litres=D('150.000'),
                testing_litres=D('5.000'),
                opening_rupees=D('10000.000'),
                closing_rupees=D('15000.000'),
                remarks=f'Nozzle {i} regular',
            )
            for i in range(1, 9)
        ]
        self.shift = save_shift(
            self.date, 1, rows,
            prices={'PETROL': D('100.000'), 'DIESEL': D('90.000')},
            start_time=datetime.time(6, 0),
            end_time=datetime.time(14, 0),
            remarks='Morning shift completed'
        )

        # Record a handover for the shift
        Handover.objects.create(
            number='HO-TEST-001',
            shift=self.shift,
            salesperson=self.person,
            submitted_to=self.manager,
            expected_sales=D('35000.00'),
            cash_received=D('25000.00'),
            card=D('3000.00'),
            upi=D('5000.00'),
            credit_sales=D('1500.00'),
            expenses=D('500.00'),
            notes='All collections tallied',
            recorded_by=self.user
        )

    def test_unauthenticated_requests_redirect(self):
        # Unauthenticated users should be redirected to login
        endpoints = [
            reverse('print_shift_sheet', args=[self.shift.pk]),
            reverse('print_shift_pdf', args=[self.shift.pk]),
            reverse('print_shift_xlsx', args=[self.shift.pk]),
            reverse('print_daily_sheet'),
            reverse('print_daily_pdf'),
            reverse('print_daily_xlsx'),
        ]
        for url in endpoints:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302, f"Expected 302 redirect for {url}")
            self.assertIn('/login/', response.url)

    def test_print_shift_sheet_html(self):
        self.client.force_login(self.user)
        url = reverse('print_shift_sheet', args=[self.shift.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "SHIFT CLOSING &amp; NOZZLE METER REPORT")
        self.assertContains(response, "Shift 1")
        self.assertContains(response, "Mohan Lal")
        self.assertContains(response, "Morning shift completed")
        self.assertContains(response, "Download PDF")
        self.assertContains(response, "Download Excel")
        self.assertContains(response, "Print Sheet")

    def test_print_shift_pdf(self):
        self.client.force_login(self.user)
        url = reverse('print_shift_pdf', args=[self.shift.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.has_header('Content-Disposition'))
        self.assertIn('.pdf', response['Content-Disposition'])
        # Valid PDF header
        content = response.content
        self.assertTrue(content.startswith(b'%PDF-'))
        self.assertGreater(len(content), 1000)

    def test_print_shift_xlsx(self):
        self.client.force_login(self.user)
        url = reverse('print_shift_xlsx', args=[self.shift.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response['Content-Type'],
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        self.assertTrue(response.has_header('Content-Disposition'))
        self.assertIn('.xlsx', response['Content-Disposition'])

        # Verify workbook contents using openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(response.content))
        self.assertIn(f"Shift 1", wb.sheetnames[0])
        ws = wb.active
        self.assertIn("SHIFT CLOSING REPORT", ws['A2'].value)
        # Check total row exists
        found_total = any(cell.value == "TOTAL" for row in ws.rows for cell in row)
        self.assertTrue(found_total)

    def test_print_daily_sheet_html(self):
        self.client.force_login(self.user)
        url = f"{reverse('print_daily_sheet')}?date={self.date.strftime('%Y-%m-%d')}"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "DAILY CLOSING &amp; BUSINESS RECONCILIATION REPORT")
        self.assertContains(response, "Motor Spirit")
        self.assertContains(response, "High Speed Diesel")
        self.assertContains(response, "Download PDF")
        self.assertContains(response, "Download Excel")

    def test_print_daily_pdf(self):
        self.client.force_login(self.user)
        url = f"{reverse('print_daily_pdf')}?date={self.date.strftime('%Y-%m-%d')}"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        content = response.content
        self.assertTrue(content.startswith(b'%PDF-'))
        self.assertGreater(len(content), 1000)

    def test_print_daily_xlsx(self):
        self.client.force_login(self.user)
        url = f"{reverse('print_daily_xlsx')}?date={self.date.strftime('%Y-%m-%d')}"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response['Content-Type'],
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        wb = openpyxl.load_workbook(io.BytesIO(response.content))
        ws = wb.active
        self.assertIn("DAILY CLOSING", ws['A2'].value)
        found_petrol = any("Motor Spirit" in str(cell.value) for row in ws.rows for cell in row)
        self.assertTrue(found_petrol)
