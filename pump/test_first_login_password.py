from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from pump.models import StaffAccess, AuditEvent


class FirstLoginPasswordChangeTests(TestCase):
    def setUp(self):
        self.user_model = get_user_model()
        self.owner = self.user_model.objects.create_superuser('owner_admin', password='OwnerSecurePass123!')

    def test_owner_can_set_any_password_when_creating_staff_user(self):
        self.client.force_login(self.owner)
        # Superadmin can set any password format/length (e.g. '1234' or 'simple')
        response = self.client.post('/staff-access/', {
            'action': 'create_user',
            'username': 'operator_raj',
            'password': '123',
            'role': 'CASHIER',
            'organisation': 'station1',
            'must_change_password': 'on',
        })
        self.assertEqual(response.status_code, 302)
        created_user = self.user_model.objects.get(username='operator_raj')
        self.assertTrue(created_user.check_password('123'))
        access = StaffAccess.objects.get(user=created_user)
        self.assertEqual(access.role, 'CASHIER')
        self.assertEqual(access.organisation, 'station1')
        self.assertTrue(access.must_change_password)

    def test_first_login_redirects_to_password_change_and_blocks_operational_views(self):
        # Create cashier with default password and must_change_password=True
        cashier = self.user_model.objects.create_user('cashier_sunil', password='default_pwd_123')
        StaffAccess.objects.create(
            user=cashier,
            role='CASHIER',
            organisation='station1',
            must_change_password=True,
            active=True
        )

        # 1. Login with default password
        login_resp = self.client.post('/login/', {'username': 'cashier_sunil', 'password': 'default_pwd_123'})
        self.assertRedirects(login_resp, '/change-password/')

        # 2. Attempt to bypass and visit operational routes directly
        self.assertRedirects(self.client.get('/'), '/change-password/')
        self.assertRedirects(self.client.get('/stock/'), '/change-password/')
        self.assertRedirects(self.client.get('/workspace/'), '/change-password/')

        # 3. Change password page is accessible
        change_page = self.client.get('/change-password/')
        self.assertEqual(change_page.status_code, 200)
        self.assertContains(change_page, 'Set Your Personal Password')

    def test_password_change_form_validation_and_successful_completion(self):
        cashier = self.user_model.objects.create_user('cashier_mismatch', password='temp_password')
        StaffAccess.objects.create(
            user=cashier,
            role='CASHIER',
            organisation='station1',
            must_change_password=True,
            active=True
        )
        self.client.force_login(cashier)

        # 1. Mismatched passwords
        mismatch_resp = self.client.post('/change-password/', {
            'new_password': 'NewPassword123',
            'confirm_password': 'DifferentPassword456'
        })
        self.assertEqual(mismatch_resp.status_code, 200)
        self.assertContains(mismatch_resp, 'The two password fields did not match')
        cashier.refresh_from_db()
        self.assertTrue(cashier.station_access.must_change_password)

        # 2. Matching passwords
        success_resp = self.client.post('/change-password/', {
            'new_password': 'MySecurePersonalPass#2026',
            'confirm_password': 'MySecurePersonalPass#2026'
        })
        self.assertEqual(success_resp.status_code, 302)
        self.assertRedirects(success_resp, '/')

        cashier.refresh_from_db()
        self.assertFalse(cashier.station_access.must_change_password)
        self.assertTrue(cashier.check_password('MySecurePersonalPass#2026'))

        # 3. Can now freely access station dashboard without redirection
        dash_resp = self.client.get('/')
        self.assertEqual(dash_resp.status_code, 200)

    def test_superadmin_can_reset_password_and_rearm_first_login_prompt(self):
        staff = self.user_model.objects.create_user('staff_reset_test', password='initial_password')
        StaffAccess.objects.create(
            user=staff,
            role='CASHIER',
            organisation='station1',
            must_change_password=False,
            active=True
        )

        self.client.force_login(self.owner)
        reset_resp = self.client.post('/staff-access/', {
            'action': 'reset_password',
            'user': staff.pk,
            'new_password': 'super_admin_reset_777',
            'must_change_password': 'on',
        })
        self.assertEqual(reset_resp.status_code, 302)

        staff.refresh_from_db()
        self.assertTrue(staff.check_password('super_admin_reset_777'))
        self.assertTrue(staff.station_access.must_change_password)

        # Verify audit log
        audit = AuditEvent.objects.filter(model_name='pump.StaffAccess', action='RESET_STAFF_PASSWORD').first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.actor, self.owner)

    def test_demo_manager_account_lifecycle(self):
        # 1. Execute management command to create demo manager
        call_command('create_demo_manager', username='demo_manager_test', password='managerDefault99', station='station1')
        manager = self.user_model.objects.get(username='demo_manager_test')
        self.assertTrue(manager.is_staff)
        self.assertEqual(manager.station_access.role, 'MANAGER')
        self.assertTrue(manager.station_access.must_change_password)

        # 2. Manager logs in with default password
        login_resp = self.client.post('/login/', {'username': 'demo_manager_test', 'password': 'managerDefault99'})
        self.assertRedirects(login_resp, '/change-password/')

        # 3. Manager tries visiting shift management before password change -> redirected
        self.client.force_login(manager)
        self.assertRedirects(self.client.get('/managers/'), '/change-password/')

        # 4. Manager completes first-login password change
        change_resp = self.client.post('/change-password/', {
            'new_password': 'NewManagerSecret#2026',
            'confirm_password': 'NewManagerSecret#2026'
        })
        self.assertEqual(change_resp.status_code, 302)

        manager.refresh_from_db()
        self.assertFalse(manager.station_access.must_change_password)

        # 5. Manager now has full operational access on Station 1
        self.assertEqual(self.client.get('/').status_code, 200)
        self.assertEqual(self.client.get('/stock/').status_code, 200)
        self.assertEqual(self.client.get('/managers/').status_code, 200)

        # 6. Manager is strictly blocked from Station 2 and Admin
        self.assertEqual(self.client.get('/admin/').status_code, 403)
        self.assertEqual(self.client.get('/staff-access/').status_code, 403)
        with self.settings(STATION_CODE='station2'):
            # Accessing station 2 returns 403
            self.assertEqual(self.client.get('/').status_code, 403)
