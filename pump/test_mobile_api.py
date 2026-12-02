import json
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from . import models as m


class MobileApiTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_superuser('owner1', 'owner@example.com', 'OwnerPass123!')
        self.cashier = User.objects.create_user('cashier1', 'cashier@example.com', 'CashierPass123!')
        m.StaffAccess.objects.create(user=self.cashier, role='CASHIER', organisation='station1', active=True)

        self.tank = m.Tank.objects.create(name='Petrol Tank 1', fuel='PETROL', capacity_litres=Decimal('20000.000'))
        self.nozzle = m.Nozzle.objects.create(number=1, tank=self.tank)
        self.today = timezone.localdate()
        m.DailyFuelPrice.objects.create(date=self.today, fuel='PETROL', price_per_litre=Decimal('102.500'))
        self.salesperson = m.Salesperson.objects.create(name='Ramesh')
        self.debtor = m.Debtor.objects.create(name='Kisan Travels', phone='9876543210')

    def _auth_header(self, username, password):
        resp = self.client.post(
            '/api/auth/token/',
            data=json.dumps({'username': username, 'password': password}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        token = resp.json()['access']
        return {'HTTP_AUTHORIZATION': f'Bearer {token}'}

    def test_token_and_me(self):
        headers = self._auth_header('cashier1', 'CashierPass123!')
        me = self.client.get('/api/me/', **headers)
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()['role'], 'CASHIER')

    def test_cashier_blocked_from_owner_summary(self):
        headers = self._auth_header('cashier1', 'CashierPass123!')
        resp = self.client.get('/api/owner/summary/', **headers)
        self.assertEqual(resp.status_code, 403)

    def test_owner_summary_and_shift_reading_flow(self):
        headers = self._auth_header('owner1', 'OwnerPass123!')

        # Create shift
        shift_resp = self.client.post(
            '/api/shifts/',
            data=json.dumps({'date': self.today.isoformat(), 'number': 1}),
            content_type='application/json',
            **headers,
        )
        self.assertIn(shift_resp.status_code, (200, 201))
        shift_id = shift_resp.json()['id']

        # Fetch nozzles
        nozzles_resp = self.client.get('/api/nozzles/', **headers)
        self.assertEqual(nozzles_resp.status_code, 200)
        self.assertEqual(len(nozzles_resp.json()['nozzles']), 1)

        # Submit reading
        reading_resp = self.client.post(
            '/api/readings/',
            data=json.dumps({
                'shift_id': shift_id,
                'nozzle_id': self.nozzle.pk,
                'opening_litres': '1000.000',
                'closing_litres': '1250.000',
                'testing_litres': '10.000',
                'returned_test_litres': '10.000',
                'salesperson_id': self.salesperson.pk,
            }),
            content_type='application/json',
            **headers,
        )
        self.assertEqual(reading_resp.status_code, 201)
        self.assertEqual(Decimal(reading_resp.json()['litres_sold']), Decimal('240.000'))

        # Tank dip
        dip_resp = self.client.post(
            '/api/tank-dips/',
            data=json.dumps({
                'tank_id': self.tank.pk,
                'shift_id': shift_id,
                'physical_litres': '14500.000',
            }),
            content_type='application/json',
            **headers,
        )
        self.assertEqual(dip_resp.status_code, 201)

        # Debtor slip
        slip_resp = self.client.post(
            '/api/debtor-slips/',
            data=json.dumps({
                'debtor_id': self.debtor.pk,
                'shift_id': shift_id,
                'salesperson_id': self.salesperson.pk,
                'amount': '5000.00',
                'vehicle_number': 'UP32AB1234',
                'fuel_product': 'PETROL',
            }),
            content_type='application/json',
            **headers,
        )
        self.assertEqual(slip_resp.status_code, 201)

        # Owner summary
        summary_resp = self.client.get('/api/owner/summary/', **headers)
        self.assertEqual(summary_resp.status_code, 200)
        data = summary_resp.json()
        self.assertIn('tanks', data)
        self.assertEqual(len(data['tanks']), 1)
