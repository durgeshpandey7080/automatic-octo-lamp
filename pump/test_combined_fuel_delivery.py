from decimal import Decimal as D
from datetime import timedelta
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.utils import timezone
from .models import Tank, FuelDelivery
from .stock import save_stock_entry


class CombinedFuelDeliveryTests(TestCase):
    def setUp(self):
        call_command('seed_demo', verbosity=0)
        self.user = get_user_model().objects.create_user('delivery-manager', is_staff=True)
        self.petrol_tank = Tank.objects.filter(fuel='PETROL').order_by('pk').first()
        self.diesel_tank = Tank.objects.filter(fuel='DIESEL').order_by('pk').first()
        self.date = timezone.localdate()

        # Ensure opening stock is set for both tanks so deliveries can be decanted
        save_stock_entry('opening', {'tank': self.petrol_tank, 'date': self.date - timedelta(days=2), 'litres': D('5000.000')}, self.user)
        save_stock_entry('opening', {'tank': self.diesel_tank, 'date': self.date - timedelta(days=2), 'litres': D('5000.000')}, self.user)

    def test_combined_delivery_page_renders_200(self):
        self.client.force_login(self.user)
        response = self.client.get('/stock/delivery/add/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Record Fuel Tanker Delivery')
        self.assertContains(response, 'Shared Invoice & Tanker Details')
        self.assertContains(response, 'Petrol (MS) Received')
        self.assertContains(response, 'Diesel (HSD) Received')

    def test_simultaneous_petrol_and_diesel_delivery_same_invoice(self):
        self.client.force_login(self.user)
        payload = {
            'date': str(self.date),
            'invoice': 'HPCL-TT-2026-90412',
            'supplier': 'Hindustan Petroleum Corporation Ltd',
            'tt_number': 'UP 53 BT 9182',
            'notes': 'Driver: Rajendra Yadav · Both TT compartments decanted simultaneously',
            'petrol_tank': self.petrol_tank.pk,
            'petrol_litres': '4000.000',
            'diesel_tank': self.diesel_tank.pk,
            'diesel_litres': '8000.000',
        }
        response = self.client.post('/stock/delivery/add/', payload)
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, '/stock/')

        deliveries = FuelDelivery.objects.filter(invoice='HPCL-TT-2026-90412')
        self.assertEqual(deliveries.count(), 2)

        p_del = deliveries.get(tank=self.petrol_tank)
        self.assertEqual(p_del.litres, D('4000.000'))
        self.assertEqual(p_del.invoice, 'HPCL-TT-2026-90412')
        self.assertIn('UP 53 BT 9182', p_del.notes)

        d_del = deliveries.get(tank=self.diesel_tank)
        self.assertEqual(d_del.litres, D('8000.000'))
        self.assertEqual(d_del.invoice, 'HPCL-TT-2026-90412')
        self.assertIn('UP 53 BT 9182', d_del.notes)

    def test_delivery_petrol_only(self):
        self.client.force_login(self.user)
        payload = {
            'date': str(self.date),
            'invoice': 'HPCL-MS-ONLY-101',
            'supplier': 'HPCL',
            'petrol_tank': self.petrol_tank.pk,
            'petrol_litres': '3500.000',
            'diesel_litres': '',
        }
        response = self.client.post('/stock/delivery/add/', payload)
        self.assertEqual(response.status_code, 302)

        deliveries = FuelDelivery.objects.filter(invoice='HPCL-MS-ONLY-101')
        self.assertEqual(deliveries.count(), 1)
        self.assertEqual(deliveries.first().tank, self.petrol_tank)
        self.assertEqual(deliveries.first().litres, D('3500.000'))

    def test_delivery_diesel_only(self):
        self.client.force_login(self.user)
        payload = {
            'date': str(self.date),
            'invoice': 'HPCL-HSD-ONLY-202',
            'supplier': 'HPCL',
            'petrol_litres': '0.000',
            'diesel_tank': self.diesel_tank.pk,
            'diesel_litres': '9000.000',
        }
        response = self.client.post('/stock/delivery/add/', payload)
        self.assertEqual(response.status_code, 302)

        deliveries = FuelDelivery.objects.filter(invoice='HPCL-HSD-ONLY-202')
        self.assertEqual(deliveries.count(), 1)
        self.assertEqual(deliveries.first().tank, self.diesel_tank)
        self.assertEqual(deliveries.first().litres, D('9000.000'))

    def test_delivery_validation_zero_litres(self):
        self.client.force_login(self.user)
        payload = {
            'date': str(self.date),
            'invoice': 'ZERO-TEST',
            'supplier': 'HPCL',
            'petrol_litres': '0.000',
            'diesel_litres': '',
        }
        response = self.client.post('/stock/delivery/add/', payload)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Please enter received litres for Petrol (MS), Diesel (HSD), or both.')
        self.assertEqual(FuelDelivery.objects.filter(invoice='ZERO-TEST').count(), 0)

    def test_duplicate_invoice_same_tank_blocked(self):
        self.client.force_login(self.user)
        FuelDelivery.objects.create(
            tank=self.petrol_tank,
            date=self.date,
            litres=D('1000.000'),
            invoice='DUP-INV-TEST',
            supplier='HPCL',
            recorded_by=self.user
        )
        payload = {
            'date': str(self.date),
            'invoice': 'DUP-INV-TEST',
            'supplier': 'HPCL',
            'petrol_tank': self.petrol_tank.pk,
            'petrol_litres': '2000.000',
        }
        response = self.client.post('/stock/delivery/add/', payload)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'already exists')

    def test_legacy_single_tank_post_still_works(self):
        self.client.force_login(self.user)
        payload = {
            'tank': self.petrol_tank.pk,
            'date': str(self.date),
            'litres': '1500.000',
            'invoice': 'LEGACY-POST-001',
            'supplier': 'HPCL',
            'notes': 'Legacy single-tank call',
        }
        response = self.client.post('/stock/delivery/add/', payload)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(FuelDelivery.objects.filter(invoice='LEGACY-POST-001').exists())
