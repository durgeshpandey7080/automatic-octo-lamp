from datetime import timedelta
import time
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from .models import UserTwoFactor, LoginAttemptTracker, AuditEvent
from .totp import (
    generate_totp_secret, get_totp_code, verify_totp_code,
    generate_backup_codes, verify_and_consume_backup_code
)


class Phase5SecurityTests(TestCase):
    def setUp(self):
        call_command('seed_demo', verbosity=0)
        User = get_user_model()
        self.owner = User.objects.create_superuser('owner-sec', 'owner@example.com', 'SecureOwnerPass123!')
        self.user = User.objects.create_user('cashier-sec', password='CashierPass123!')

    def test_totp_generation_and_verification(self):
        """Verify RFC 6238 TOTP computation and validation with drift tolerance."""
        secret = generate_totp_secret()
        self.assertEqual(len(secret), 32)

        # Current code verifies
        code = get_totp_code(secret)
        self.assertEqual(len(code), 6)
        self.assertTrue(verify_totp_code(secret, code))

        # Invalid code rejected
        self.assertFalse(verify_totp_code(secret, '000000' if code != '000000' else '999999'))
        self.assertFalse(verify_totp_code(secret, 'abc'))
        self.assertFalse(verify_totp_code(secret, ''))

        # Drift tolerance (+-30s)
        code_30s_ago = get_totp_code(secret, for_time=time.time() - 30)
        self.assertTrue(verify_totp_code(secret, code_30s_ago, valid_window=1))

    def test_backup_codes_single_use(self):
        """Verify 8 emergency backup codes are generated and consumed only once."""
        plain_codes, hashed_dict = generate_backup_codes(count=8)
        self.assertEqual(len(plain_codes), 8)
        self.assertEqual(len(hashed_dict), 8)

        first_code = plain_codes[0]
        # First verification succeeds and consumes code
        self.assertTrue(verify_and_consume_backup_code(hashed_dict, first_code))

        # Second verification with same code fails
        self.assertFalse(verify_and_consume_backup_code(hashed_dict, first_code))

        # Case-insensitive entry works
        second_code = plain_codes[1]
        self.assertTrue(verify_and_consume_backup_code(hashed_dict, second_code.lower()))

    def test_two_factor_setup_and_activation(self):
        """Verify complete two-factor setup flow and backup code generation."""
        self.client.force_login(self.owner)
        res = self.client.get('/security/2fa/setup/')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Set Up Two-Factor Authentication')

        two_factor = UserTwoFactor.objects.get(user=self.owner)
        self.assertFalse(two_factor.is_enabled)
        secret = two_factor.secret

        # Post correct code
        valid_code = get_totp_code(secret)
        post_res = self.client.post('/security/2fa/setup/', {'code': valid_code})
        self.assertEqual(post_res.status_code, 200)
        self.assertContains(post_res, 'Save Your Emergency Backup Codes')

        two_factor.refresh_from_db()
        self.assertTrue(two_factor.is_enabled)
        self.assertEqual(len(two_factor.backup_codes), 8)

        # AuditEvent created
        audit = AuditEvent.objects.filter(action='ENABLE_2FA', object_id=self.owner.pk).first()
        self.assertIsNotNone(audit)

    def test_login_flow_with_two_factor(self):
        """Verify login redirects to 2FA challenge when 2FA is active."""
        # Enable 2FA for owner
        secret = generate_totp_secret()
        plain_codes, hashed_dict = generate_backup_codes(count=8)
        UserTwoFactor.objects.create(
            user=self.owner,
            secret=secret,
            is_enabled=True,
            backup_codes=hashed_dict,
        )

        # Login with password
        res = self.client.post('/login/', {
            'username': 'owner-sec',
            'password': 'SecureOwnerPass123!',
        })
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.url, '/security/2fa/verify/')

        # User is not yet authenticated in session
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(self.client.session.get('pre_2fa_user_id'), self.owner.pk)

        # Challenge view shows form
        verify_page = self.client.get('/security/2fa/verify/')
        self.assertEqual(verify_page.status_code, 200)
        self.assertContains(verify_page, 'Two-Factor Authentication')

        # Incorrect code fails
        fail_res = self.client.post('/security/2fa/verify/', {'code': '123456'})
        self.assertEqual(fail_res.status_code, 200)
        self.assertContains(fail_res, 'Invalid 6-digit verification code')

        # Valid code succeeds
        valid_code = get_totp_code(secret)
        succ_res = self.client.post('/security/2fa/verify/', {'code': valid_code})
        self.assertEqual(succ_res.status_code, 302)
        self.assertEqual(succ_res.url, '/owner/')

        # Now fully authenticated
        self.assertEqual(int(self.client.session['_auth_user_id']), self.owner.pk)
        self.assertTrue(self.client.session.get('is_2fa_verified'))

    def test_login_rate_limiting_lockout(self):
        """Verify 5 failed login attempts triggers account lockout."""
        tracker, _ = LoginAttemptTracker.objects.get_or_create(key='ip_127.0.0.1')
        self.assertFalse(tracker.is_locked())

        for _ in range(5):
            self.client.post('/login/', {
                'username': 'owner-sec',
                'password': 'WrongPassword!',
            })

        tracker.refresh_from_db()
        self.assertTrue(tracker.is_locked())
        self.assertEqual(tracker.failed_attempts, 5)

        # Next attempt is locked out
        res = self.client.get('/login/')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Temporary Access Lockout')
