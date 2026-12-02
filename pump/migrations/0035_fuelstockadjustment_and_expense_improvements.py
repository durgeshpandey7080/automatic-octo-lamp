import django.core.validators
import importlib
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


TRIGGER_MIGRATIONS = [
    '0017_closed_period_triggers',
    '0019_money_book_date_locks',
    '0022_quality_date_lock',
    '0024_adjustment_guards',
    '0026_bulk_date_locks',
    '0028_salary_payment_locks',
    '0030_advance_date_locks',
    '0032_shortage_date_locks',
]


def drop_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        for mod_name in reversed(TRIGGER_MIGRATIONS):
            m = importlib.import_module(f'pump.migrations.{mod_name}')
            m.uninstall(apps, schema_editor)


def restore_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        for mod_name in TRIGGER_MIGRATIONS:
            m = importlib.import_module(f'pump.migrations.{mod_name}')
            m.install(apps, schema_editor)


def install_stock_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        table = 'fuelstockadjustment'
        for op, refs in [('INSERT', ['NEW']), ('UPDATE', ['OLD', 'NEW']), ('DELETE', ['OLD'])]:
            condition = ' OR '.join("EXISTS (SELECT 1 FROM pump_businessdayclose c WHERE c.status='CLOSED' AND c.date>=" + ref + '.date)' for ref in refs)
            schema_editor.execute(f'CREATE TRIGGER "closed_{table}_{op.lower()}" BEFORE {op} ON "pump_{table}" WHEN {condition} BEGIN SELECT RAISE(ABORT, \'Business date is locked by an approved daily close\'); END')


def uninstall_stock_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        table = 'fuelstockadjustment'
        for op in ['insert', 'update', 'delete']:
            schema_editor.execute(f'DROP TRIGGER IF EXISTS "closed_{table}_{op}"')


class Migration(migrations.Migration):

    dependencies = [
        ('pump', '0034_remove_reading_nonnegative_increasing_meters_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(drop_triggers, restore_triggers),
        migrations.CreateModel(
            name='FuelStockAdjustment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('number', models.CharField(blank=True, max_length=100, null=True, unique=True)),
                ('date', models.DateField(default=django.utils.timezone.localdate)),
                ('kind', models.CharField(choices=[('GAIN', 'Gain / Excess found'), ('LOSS', 'Loss / Leakage'), ('EVAPORATION', 'Evaporation loss'), ('CALIBRATION', 'Meter calibration / Test run'), ('TRANSFER', 'Tank transfer'), ('OTHER', 'Other authorized adjustment')], default='LOSS', max_length=20)),
                ('direction', models.CharField(choices=[('IN', 'Stock In (+)'), ('OUT', 'Stock Out (-)')], default='OUT', max_length=5)),
                ('litres', models.DecimalField(decimal_places=3, max_digits=12, validators=[django.core.validators.MinValueValidator(Decimal('0.001'))])),
                ('reason', models.CharField(max_length=500)),
                ('reference', models.CharField(max_length=100, unique=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('authorized_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='authorized_fuel_adjustments', to=settings.AUTH_USER_MODEL)),
                ('recorded_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='recorded_fuel_adjustments', to=settings.AUTH_USER_MODEL)),
                ('tank', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='stock_adjustments', to='pump.tank')),
            ],
            options={
                'ordering': ['-date', '-created_at', '-pk'],
            },
        ),
        migrations.AddConstraint(
            model_name='fuelstockadjustment',
            constraint=models.CheckConstraint(condition=models.Q(('litres__gt', 0)), name='positive_fuel_stock_adjustment'),
        ),
        migrations.AddField(
            model_name='expense',
            name='notes',
            field=models.CharField(blank=True, default='', max_length=500),
        ),
        migrations.AddField(
            model_name='expense',
            name='payment_method',
            field=models.CharField(choices=[('CASH', 'Cash'), ('BANK', 'Bank Transfer'), ('UPI', 'UPI'), ('POS', 'POS / Card'), ('CHEQUE', 'Cheque')], default='CASH', max_length=20),
        ),
        migrations.AddField(
            model_name='expense',
            name='status',
            field=models.CharField(choices=[('APPROVED', 'Approved'), ('PENDING', 'Pending Approval'), ('REJECTED', 'Rejected')], default='APPROVED', max_length=20),
        ),
        migrations.AddField(
            model_name='expense',
            name='approved_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='approved_expenses', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='expense',
            name='approved_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RemoveConstraint(
            model_name='expense',
            name='expense_source_link',
        ),
        migrations.AddConstraint(
            model_name='expense',
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(('salesperson__isnull', False), ('shift__isnull', False), ('source', 'SHIFT_CASH')),
                    models.Q(('salesperson__isnull', True), ('shift__isnull', True), ('source__in', ['STATION_CASH', 'BANK', 'PAYTM', 'PHONEPE', 'UPI', 'POS', 'CHEQUE'])),
                    _connector='OR'
                ),
                name='expense_source_link'
            ),
        ),
        migrations.RunPython(restore_triggers, drop_triggers),
        migrations.RunPython(install_stock_triggers, uninstall_stock_triggers),
    ]
