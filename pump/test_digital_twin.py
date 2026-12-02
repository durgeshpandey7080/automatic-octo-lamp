from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from .models import Tank, Nozzle, Reading, Shift, Salesperson
from decimal import Decimal

class DigitalTwinTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('manager', is_staff=True)
        self.tank = Tank.objects.create(name='Tank 1 - MS', fuel='PETROL', capacity_litres=20000)
        self.nozzle = Nozzle.objects.create(number=1, tank=self.tank)
        self.person = Salesperson.objects.create(name='Ramesh Kumar')

    def test_unauthenticated_redirects(self):
        response = self.client.get(reverse('digital_twin'))
        self.assertEqual(response.status_code, 302)

    def test_authenticated_renders_twin(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('digital_twin'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Station Spatial Infrastructure')
        self.assertContains(response, 'Tank 1 - MS')
        self.assertContains(response, 'PETROL')
        self.assertContains(response, 'DISPENSER ISLAND #01')
        self.assertContains(response, 'Financial Safe Vault')
