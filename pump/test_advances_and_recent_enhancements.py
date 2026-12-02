import uuid
from datetime import timedelta
from decimal import Decimal as D
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from .models import (
    Salesperson,
    SalaryRecord,
    SalaryAdvance,
    AdvanceRecovery,
    MoneyAccount,
    Shift,
    Nozzle,
)
from .services import save_shift


class AdvancesAndRecentEnhancementsTests(TestCase):
    def setUp(self):
        call_command('seed_demo', verbosity=0)
        self.User = get_user_model()
        self.owner = self.User.objects.create_superuser('adv-owner', '', 'ownerpass123')
        self.staff_user = self.User.objects.create_user('adv-staff', is_staff=True)
        self.normal_user = self.User.objects.create_user('adv-regular')

        self.date = timezone.localdate()
        self.month = self.date.replace(day=1)
        self.person = Salesperson.objects.create(name='Ramesh Forecourt Staff', active=True)
        self.salary = SalaryRecord.objects.create(
            salesperson=self.person,
            month=self.month,
            base_salary=D('15000.00'),
            shortage_deduction=D('0.00'),
            recorded_by=self.owner,
        )
        self.cash_account = MoneyAccount.objects.create(
            name='Office Petty Cash',
            kind='CASH',
            opening_date=self.date,
            opening_balance=D('25000.00'),
            recorded_by=self.owner,
        )

        # Create Shift 1 for yesterday to test shift workspace & reconciliation
        self.past_date = self.date - timedelta(days=1)
        self.shift = save_shift(
            self.past_date,
            1,
            [
                dict(salesperson=self.person, opening_litres=D('100'), closing_litres=D('120'))
                for _ in range(8)
            ],
            {'PETROL': D('100'), 'DIESEL': D('90')},
        )

    # -------------------------------------------------------------------------
    # 1. Staff Salary Advances Tests (/salaries/advances/)
    # -------------------------------------------------------------------------

    def test_advances_page_authenticated_get_elements(self):
        self.client.force_login(self.owner)
        res = self.client.get(reverse('staff_advances'))
        self.assertEqual(res.status_code, 200)
        content = res.content.decode('utf-8')
        self.assertIn('Staff advances', content)
        self.assertIn('Record advance already paid', content)
        self.assertIn('Clear an advance against salary', content)
        self.assertIn('Advance history', content)

    def test_record_advance_post_creates_salary_advance(self):
        self.client.force_login(self.owner)
        req_id = uuid.uuid4()
        post_data = {
            'action': 'advance',
            'advance-employee': str(self.person.pk),
            'advance-account': str(self.cash_account.pk),
            'advance-date': self.date.isoformat(),
            'advance-amount': '3000.00',
            'advance-reference': 'ADV-TEST-001',
            'advance-notes': 'DEMO festival advance for staff',
            'advance-request_id': str(req_id),
        }
        res = self.client.post(reverse('staff_advances'), post_data)
        self.assertEqual(res.status_code, 302)

        # Verify record created
        adv = SalaryAdvance.objects.filter(salesperson=self.person).first()
        self.assertIsNotNone(adv)
        self.assertEqual(adv.amount, D('3000.00'))
        self.assertEqual(adv.remaining_amount, D('3000.00'))
        self.assertEqual(adv.cleared_amount, D('0.00'))
        self.assertFalse(adv.voided)

    def test_clear_advance_against_salary_post(self):
        self.client.force_login(self.owner)
        # 1. Create advance
        from .advances import record_advance
        adv = record_advance(
            self.person.pk,
            self.cash_account.pk,
            self.date,
            D('2000.00'),
            'ADV-REF-002',
            'DEMO advance test',
            uuid.uuid4(),
            self.owner,
        )

        # 2. Clear advance against salary
        rec_req_id = uuid.uuid4()
        post_data = {
            'action': 'recovery',
            'recovery-advance': str(adv.pk),
            'recovery-salary': str(self.salary.pk),
            'recovery-date': self.date.isoformat(),
            'recovery-amount': '1500.00',
            'recovery-reason': 'DEMO clearing monthly advance installment',
            'recovery-request_id': str(rec_req_id),
        }
        res = self.client.post(reverse('staff_advances'), post_data)
        self.assertEqual(res.status_code, 302)

        # Verify clearing
        adv.refresh_from_db()
        self.assertEqual(adv.cleared_amount, D('1500.00'))
        self.assertEqual(adv.remaining_amount, D('500.00'))

        self.salary.refresh_from_db()
        self.assertEqual(self.salary.outstanding_salary, D('13500.00'))

    def test_reverse_recovery_and_advance_endpoints(self):
        self.client.force_login(self.owner)
        from .advances import record_advance, apply_advance
        adv = record_advance(
            self.person.pk,
            self.cash_account.pk,
            self.date,
            D('1000.00'),
            'ADV-REV-001',
            'DEMO advance test',
            uuid.uuid4(),
            self.owner,
        )
        rec = apply_advance(
            adv.pk,
            self.salary.pk,
            self.date,
            D('600.00'),
            'DEMO clearing installment',
            uuid.uuid4(),
            self.owner,
        )

        # Reverse recovery first
        res_rec = self.client.post(
            reverse('advance_reverse', kwargs={'kind': 'recovery', 'pk': rec.pk}),
            {'reason': 'DEMO wrong salary clearing reversal'},
        )
        self.assertEqual(res_rec.status_code, 302)
        rec.refresh_from_db()
        self.assertTrue(rec.voided)

        # Reverse advance
        res_adv = self.client.post(
            reverse('advance_reverse', kwargs={'kind': 'advance', 'pk': adv.pk}),
            {'reason': 'DEMO cancel erroneous advance record'},
        )
        self.assertEqual(res_adv.status_code, 302)
        adv.refresh_from_db()
        self.assertTrue(adv.voided)

    def test_advance_permissions_enforced(self):
        # 1. Non-staff user gets 403
        self.client.force_login(self.normal_user)
        res1 = self.client.get(reverse('staff_advances'))
        self.assertEqual(res1.status_code, 403)

        # 2. Staff user without superuser gets 403 on POST
        self.client.force_login(self.staff_user)
        res2 = self.client.post(reverse('staff_advances'), {'action': 'advance'})
        self.assertEqual(res2.status_code, 403)

    # -------------------------------------------------------------------------
    # 2. Handover Count/Number Removal Tests
    # -------------------------------------------------------------------------

    def test_no_handover_counts_in_shift_workspace(self):
        self.client.force_login(self.owner)
        url = reverse('shift_workspace') + f'?shift={self.shift.id}'
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        content = res.content.decode('utf-8')

        # Assert no numeric counts of handovers
        self.assertNotIn('1 Pending · Cash Handovers', content)
        self.assertNotIn('1 awaiting submission', content)
        self.assertNotIn('1 operator handover(s) pending', content)

        # Assert qualitative labels exist
        self.assertIn('Pending', content)
        self.assertIn('Awaiting staff submission', content)

    def test_no_handover_counts_in_daily_workbench(self):
        self.client.force_login(self.owner)
        url = reverse('daily_workbench') + f'?date={self.past_date.isoformat()}'
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        content = res.content.decode('utf-8')

        # Assert no numeric missing handover count
        self.assertNotIn('missing handover(s)', content)
        # Assert qualitative replacement
        self.assertTrue(
            'Staff handovers pending submission' in content
            or 'All staff handovers accounted' in content
        )

    def test_no_handover_counts_in_daily_closing(self):
        self.client.force_login(self.owner)
        url = reverse('daily_closing') + f'?date={self.past_date.isoformat()}'
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        content = res.content.decode('utf-8')

        # Assert no numeric count preceding missing handovers
        self.assertNotIn('missing handovers.', content)
        self.assertTrue(
            'Staff handovers pending.' in content
            or 'All staff handovers recorded.' in content
        )

    # -------------------------------------------------------------------------
    # 3. Software Name & Submenu Visibility Tests
    # -------------------------------------------------------------------------

    def test_software_name_branding_in_base_and_login(self):
        # 1. Base template authenticated page
        self.client.force_login(self.owner)
        res = self.client.get(reverse('entry'))
        self.assertEqual(res.status_code, 200)
        content = res.content.decode('utf-8')
        from django.conf import settings
        self.assertIn('Pandey Petrol Pump', content)
        self.assertIn(settings.STATION_NAME, content)
        # Placeholder PDX OS should not be the brand title
        self.assertNotIn('<span class="brand-title">PDX <span class="brand-title-accent"', content)

        # 2. Login page
        res_login = self.client.get(reverse('login'))
        self.assertEqual(res_login.status_code, 200)
        login_content = res_login.content.decode('utf-8')
        self.assertIn('Sign in to Pandey Petrol Pump', login_content)
        self.assertIn('alt="Pandey Petrol Pump"', login_content)

    def test_sidebar_dropdown_groups_and_submenus_rendered(self):
        self.client.force_login(self.owner)
        res = self.client.get(reverse('handovers'))
        self.assertEqual(res.status_code, 200)
        content = res.content.decode('utf-8')

        # Verify dropdown groups and submenus
        self.assertIn('class="sidebar-dropdown-group', content)
        self.assertIn('class="sidebar-submenu"', content)
        self.assertIn('Shift Management', content)
        self.assertIn('Sales & Collections', content)
        self.assertIn('Tank Stock', content)
        self.assertIn('Debtors / Credit Sales', content)
