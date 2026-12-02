from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from pump.models import StaffAccess


class MultiStationAccessTests(TestCase):
    def setUp(self):
        call_command('seed_demo', verbosity=0)
        User = get_user_model()
        self.admin = User.objects.create_superuser('admin_owner', 'admin@example.com', 'Pass123!')
        self.cashier1 = User.objects.create_user('cashier_narai', password='PassUser1!')
        self.cashier2 = User.objects.create_user('cashier_govind', password='PassUser2!')

        StaffAccess.objects.create(user=self.cashier1, role='CASHIER', organisation='station1', active=True)
        StaffAccess.objects.create(user=self.cashier2, role='CASHIER', organisation='station2', active=True)

    @override_settings(STATION_CODE='station1', STATION_NAME='Hamara Pump Narai',
                       STATION_LINKS=[{'code': 'station1', 'name': 'Hamara Pump Narai'},
                                      {'code': 'station2', 'name': 'Shree Govind KSK'}])
    def test_admin_has_full_access_to_organization_and_switcher(self):
        """Admin/owner has access to both organisations and sees the switcher."""
        client = Client()
        client.force_login(self.admin)
        res = client.get('/', HTTP_HOST='127.0.0.1')
        self.assertEqual(res.status_code, 200)
        content = res.content.decode()
        self.assertIn('Switch organisation', content)
        self.assertIn('organisation-switcher', content)

    @override_settings(STATION_CODE='station1', STATION_NAME='Hamara Pump Narai',
                       STATION_LINKS=[{'code': 'station1', 'name': 'Hamara Pump Narai'},
                                      {'code': 'station2', 'name': 'Shree Govind KSK'}])
    def test_cashier_assigned_to_station1_access_allowed_on_station1(self):
        """Cashier assigned to station1 can access station1 without organisation switcher."""
        client = Client()
        client.force_login(self.cashier1)
        res = client.get('/', HTTP_HOST='127.0.0.1')
        self.assertEqual(res.status_code, 200)
        content = res.content.decode()
        # Non-admin does not see switch organization links
        self.assertNotIn('organisation-switcher', content)
        self.assertNotIn('Switch organisation ↗', content)

    @override_settings(STATION_CODE='station1', STATION_NAME='Hamara Pump Narai',
                       STATION_LINKS=[{'code': 'station1', 'name': 'Hamara Pump Narai'},
                                      {'code': 'station2', 'name': 'Shree Govind KSK'}])
    def test_cashier_assigned_to_station2_access_forbidden_on_station1(self):
        """Cashier assigned exclusively to station2 is blocked with 403 on station1."""
        client = Client()
        client.force_login(self.cashier2)
        res = client.get('/', HTTP_HOST='127.0.0.1')
        self.assertEqual(res.status_code, 403)
        self.assertIn('Access Denied', res.content.decode())

    @override_settings(STATION_CODE='station2', STATION_NAME='Shree Govind KSK',
                       STATION_LINKS=[{'code': 'station1', 'name': 'Hamara Pump Narai'},
                                      {'code': 'station2', 'name': 'Shree Govind KSK'}])
    def test_cashier_assigned_to_station2_access_allowed_on_station2(self):
        """Cashier assigned to station2 can access station2 without organisation switcher."""
        client = Client()
        client.force_login(self.cashier2)
        res = client.get('/', HTTP_HOST='127.0.0.1')
        self.assertEqual(res.status_code, 200)
        content = res.content.decode()
        self.assertNotIn('organisation-switcher', content)

    @override_settings(STATION_CODE='station2', STATION_NAME='Shree Govind KSK',
                       STATION_LINKS=[{'code': 'station1', 'name': 'Hamara Pump Narai'},
                                      {'code': 'station2', 'name': 'Shree Govind KSK'}])
    def test_cashier_assigned_to_station1_access_forbidden_on_station2(self):
        """Cashier assigned exclusively to station1 is blocked with 403 on station2."""
        client = Client()
        client.force_login(self.cashier1)
        res = client.get('/', HTTP_HOST='127.0.0.1')
        self.assertEqual(res.status_code, 403)
        self.assertIn('Access Denied', res.content.decode())

    def test_staff_creation_with_assigned_organisation(self):
        """Owner can create new user ID with bound organisation in /staff-access/."""
        client = Client()
        client.force_login(self.admin)
        post_data = {
            'action': 'create_user',
            'username': 'new_cashier_station2',
            'password': 'SecurePassword123!',
            'role': 'CASHIER',
            'organisation': 'station2',
        }
        res = client.post(reverse('staff_access'), post_data, follow=True, HTTP_HOST='127.0.0.1')
        self.assertEqual(res.status_code, 200)
        user = get_user_model().objects.get(username='new_cashier_station2')
        self.assertEqual(user.station_access.organisation, 'station2')
        self.assertEqual(user.station_access.role, 'CASHIER')
        self.assertTrue(user.station_access.active)
