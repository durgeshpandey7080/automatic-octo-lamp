import concurrent.futures
from decimal import Decimal as D
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection, connections
from django.test import TransactionTestCase
from django.utils import timezone

from .models import (
    Tank, Salesperson, Expense, FuelStockAdjustment,
    Debtor, DebtorTransaction, AuditEvent, ManagerProfile
)
from .stock import save_stock_entry, stock_summary
from .services import save_expense, create_debtor


class Phase7ConcurrencyStressTests(TransactionTestCase):
    """Multi-threaded stress test simulating 10 concurrent users performing competing writes."""
    available_apps = ['django.contrib.auth', 'django.contrib.contenttypes', 'pump']

    def setUp(self):
        call_command('seed_demo', verbosity=0)
        User = get_user_model()
        self.owner = User.objects.create_superuser('stress-owner', 'owner@example.com', 'Pass123!')
        self.date = timezone.localdate() - timedelta(days=2)
        self.tank = Tank.objects.get(fuel='PETROL')
        save_stock_entry('opening', {'tank': self.tank, 'date': self.date, 'litres': D('5000.000')}, self.owner)
        self.manager = ManagerProfile.objects.create(name='Stress Manager', active=True)

    def test_ten_concurrent_users_competing_writes(self):
        """Simulate 10 concurrent operators logging expenses, stock adjustments, and reading stock summaries."""
        errors = []
        thread_count = 10
        records_per_thread = 4

        def worker_task(worker_id):
            # Ensure fresh per-thread connection
            connections.close_all()
            try:
                for seq in range(records_per_thread):
                    voucher_suffix = f'T{worker_id}-S{seq}'
                    if worker_id in (0, 1, 2, 3):
                        # Workers 0, 1, 2, 3 record expenses
                        save_expense({
                            'date': self.date,
                            'category': 'MAINTENANCE',
                            'description': f'Concurrent expense {voucher_suffix}',
                            'payee': f'Vendor {voucher_suffix}',
                            'voucher': f'VOUCH-{voucher_suffix}',
                            'amount': D('100.00'),
                            'source': 'STATION_CASH',
                            'payment_method': 'CASH',
                        }, self.owner)

                    elif worker_id in (4, 5, 6):
                        # Workers 4, 5, 6 record stock adjustments
                        save_stock_entry('adjustment', {
                            'tank': self.tank,
                            'date': self.date,
                            'kind': 'CALIBRATION',
                            'direction': 'OUT',
                            'litres': D('2.000'),
                            'reason': f'Concurrent calibration run {voucher_suffix}',
                            'reference': f'CALIB-{voucher_suffix}',
                            'authorized_by': self.owner,
                        }, self.owner)

                    else:
                        # Workers 7, 8, 9 read running summaries and reports concurrently
                        stock = stock_summary(self.tank, self.date)
                        self.assertIsNotNone(stock)
                        self.assertGreater(stock['expected'], D('0.000'))

            except Exception as exc:
                errors.append((worker_id, str(exc)))
            finally:
                connections.close_all()

        with concurrent.futures.ThreadPoolExecutor(max_workers=thread_count) as executor:
            futures = [executor.submit(worker_task, i) for i in range(thread_count)]
            concurrent.futures.wait(futures)

        # Assert zero thread errors
        self.assertEqual(errors, [], f"Errors occurred during concurrent execution: {errors}")

        # Assert exactly-once effects:
        # 4 expense workers * 4 records = 16 expenses of 100 = 1600
        expense_count = Expense.objects.filter(voucher__startswith='VOUCH-T').count()
        self.assertEqual(expense_count, 16)

        # 3 adjustment workers * 4 records = 12 adjustments of 2L = 24L out
        adjustment_count = FuelStockAdjustment.objects.filter(reference__startswith='CALIB-T').count()
        self.assertEqual(adjustment_count, 12)

        # Stock summary verifies exact math: 5000 opening - 24L adjustments = 4976L
        summary = stock_summary(self.tank, self.date)
        self.assertEqual(summary['adjustments_out'], D('24.000'))
        self.assertEqual(summary['expected'], D('4976.000'))
