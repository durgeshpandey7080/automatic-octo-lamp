from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from django.utils import timezone
from django.conf import settings
from django.db.models.functions import Round

def meter(**kwargs):
    return models.DecimalField(max_digits=16, decimal_places=3,
        validators=[MinValueValidator(Decimal('0'))], **kwargs)

class Tank(models.Model):
    name = models.CharField(max_length=60, unique=True)
    fuel = models.CharField(max_length=10, choices=[('PETROL', 'Petrol'), ('DIESEL', 'Diesel')])
    capacity_litres = models.DecimalField(max_digits=12, decimal_places=3,
        validators=[MinValueValidator(Decimal('0.001'))])
    low_stock_litres = models.DecimalField(max_digits=12, decimal_places=3, default=Decimal('5000'),
        validators=[MinValueValidator(Decimal('0'))], verbose_name='Low stock warning (litres)')
    def __str__(self):
        return f'{self.name} ({self.get_fuel_display()})'

class Nozzle(models.Model):
    number = models.PositiveSmallIntegerField(unique=True,
        validators=[MinValueValidator(1), MaxValueValidator(8)])
    tank = models.ForeignKey(Tank, on_delete=models.PROTECT)
    class Meta:
        ordering = ['number']
        constraints = [models.CheckConstraint(condition=models.Q(number__gte=1, number__lte=8), name='nozzle_1_to_8')]
    def __str__(self):
        return f'Nozzle {self.number} - {self.tank.get_fuel_display()}'

class Shift(models.Model):
    date = models.DateField(default=timezone.localdate)
    number = models.PositiveSmallIntegerField(choices=[(1, 'Shift 1'), (2, 'Shift 2')])
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    remarks = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ['-date', '-number']
        constraints = [models.UniqueConstraint(fields=['date', 'number'], name='one_shift_per_slot'),
            models.CheckConstraint(condition=models.Q(number__in=[1, 2]), name='two_shifts_only')]
    def clean(self):
        if self.date and self.date > timezone.localdate():
            raise ValidationError({'date': 'Future shifts are not allowed.'})
    def __str__(self):
        return f'{self.date} / Shift {self.number}'

class Salesperson(models.Model):
    name = models.CharField(max_length=100, unique=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class DailyFuelPrice(models.Model):
    date = models.DateField()
    fuel = models.CharField(max_length=10, choices=Tank._meta.get_field('fuel').choices)
    price_per_litre = models.DecimalField(max_digits=8, decimal_places=3,
        validators=[MinValueValidator(Decimal('0.001'))])

    class Meta:
        ordering = ['-date', 'fuel']
        constraints = [models.UniqueConstraint(fields=['date', 'fuel'], name='one_daily_fuel_price'),
            models.CheckConstraint(condition=models.Q(price_per_litre__gt=0), name='positive_fuel_price')]

    def __str__(self):
        return f'{self.date} / {self.get_fuel_display()} / Rs {self.price_per_litre}'


class Reading(models.Model):
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name='readings')
    nozzle = models.ForeignKey(Nozzle, on_delete=models.PROTECT)
    opening_litres = meter()
    closing_litres = meter()
    testing_litres = meter(default=Decimal('0.000'))
    returned_test_litres = meter(default=Decimal('0.000'))
    opening_rupees = meter(null=True, blank=True)
    closing_rupees = meter(null=True, blank=True)
    salesperson = models.ForeignKey(Salesperson, on_delete=models.PROTECT, null=True, blank=True)
    unit_price = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True,
        validators=[MinValueValidator(Decimal('0.001'))])
    remarks = models.CharField(max_length=255, blank=True)
    is_rollover = models.BooleanField(default=False)
    meter_max_capacity = models.DecimalField(max_digits=16, decimal_places=3, null=True, blank=True,
        validators=[MinValueValidator(Decimal('100.000'))])
    rollover_reason = models.CharField(max_length=500, blank=True)
    rupee_is_rollover = models.BooleanField(default=False)
    rupee_max_capacity = models.DecimalField(max_digits=16, decimal_places=3, null=True, blank=True,
        validators=[MinValueValidator(Decimal('100.000'))])
    class Meta:
        ordering = ['nozzle__number']
        constraints = [models.UniqueConstraint(fields=['shift', 'nozzle'], name='one_reading_per_nozzle_shift'),
            models.CheckConstraint(condition=models.Q(opening_litres__gte=0) &
                (models.Q(opening_rupees__isnull=True) | models.Q(opening_rupees__gte=0)) &
                (models.Q(is_rollover=True) | models.Q(closing_litres__gte=models.F('opening_litres'))) &
                (models.Q(rupee_is_rollover=True) | models.Q(closing_rupees__isnull=True) | models.Q(closing_rupees__gte=models.F('opening_rupees'))),
                name='nonnegative_increasing_meters'),
            models.CheckConstraint(condition=models.Q(unit_price__isnull=True) | models.Q(unit_price__gt=0),
                name='positive_reading_price')]
    def clean(self):
        errors = {}
        if self.opening_litres is not None and self.closing_litres is not None:
            if self.is_rollover:
                if not self.meter_max_capacity:
                    errors['meter_max_capacity'] = 'Specify meter capacity for rollover calculation.'
                elif self.opening_litres > self.meter_max_capacity:
                    errors['opening_litres'] = 'Opening reading cannot exceed meter capacity.'
                if not self.rollover_reason or not self.rollover_reason.strip():
                    errors['rollover_reason'] = 'Reason is required for meter rollover or reset.'
                if self.meter_max_capacity and self.meter_max_capacity >= self.opening_litres:
                    dispensed = (self.meter_max_capacity - self.opening_litres) + self.closing_litres if self.closing_litres < self.opening_litres else (self.closing_litres - self.opening_litres)
                    if self.testing_litres < 0 or self.returned_test_litres < 0 or self.returned_test_litres > self.testing_litres or self.testing_litres > dispensed:
                        errors['testing_litres'] = 'Testing must fit dispensed litres; returned testing cannot exceed testing.'
            else:
                if self.closing_litres < self.opening_litres:
                    errors['closing_litres'] = 'Closing must be at least opening; check rollover box if meter reset or rolled over.'
                elif self.testing_litres < 0 or self.returned_test_litres < 0 or self.returned_test_litres > self.testing_litres or self.testing_litres > (self.closing_litres - self.opening_litres):
                    errors['testing_litres'] = 'Testing must fit dispensed litres; returned testing cannot exceed testing.'
        if self.opening_rupees is not None or self.closing_rupees is not None:
            if self.opening_rupees is None:
                errors['opening_rupees'] = 'Enter opening rupees when closing rupees is provided.'
            elif self.closing_rupees is None:
                errors['closing_rupees'] = 'Enter closing rupees when opening rupees is provided.'
            else:
                if self.rupee_is_rollover:
                    if not self.rupee_max_capacity:
                        errors['rupee_max_capacity'] = 'Specify rupee meter capacity for rollover calculation.'
                    elif self.opening_rupees > self.rupee_max_capacity:
                        errors['opening_rupees'] = 'Opening rupees cannot exceed meter capacity.'
                elif self.closing_rupees < self.opening_rupees:
                    errors['closing_rupees'] = 'Closing rupees must be at least opening rupees.'
        if errors:
            raise ValidationError(errors)
    @property
    def litres_sold(self):
        if self.is_rollover and self.meter_max_capacity and self.closing_litres < self.opening_litres:
            return (self.meter_max_capacity - self.opening_litres) + self.closing_litres - self.testing_litres
        return self.closing_litres - self.opening_litres - self.testing_litres
    @property
    def rupees_sold(self):
        if self.opening_rupees is None or self.closing_rupees is None:
            return None
        if self.rupee_is_rollover and self.rupee_max_capacity and self.closing_rupees < self.opening_rupees:
            return (self.rupee_max_capacity - self.opening_rupees) + self.closing_rupees
        return self.closing_rupees - self.opening_rupees
    @property
    def expected_amount(self):
        if self.unit_price is None:
            return None
        return (self.litres_sold * self.unit_price).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    @property
    def meter_difference(self):
        if self.expected_amount is None or self.rupees_sold is None:
            return None
        return self.rupees_sold - self.expected_amount
    def __str__(self):
        return f'{self.shift} / {self.nozzle}'


class ManagerProfile(models.Model):
    name = models.CharField(max_length=100, unique=True)
    phone = models.CharField(max_length=25, blank=True)
    notes = models.CharField(max_length=500, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


def money():
    return models.DecimalField(max_digits=22, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))])


class Handover(models.Model):
    number = models.CharField(max_length=100,unique=True,null=True,blank=True)
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name='handovers')
    salesperson = models.ForeignKey(Salesperson, on_delete=models.PROTECT, related_name='handovers')
    submitted_to = models.ForeignKey(ManagerProfile, on_delete=models.PROTECT, related_name='handovers',
        verbose_name='Cash submitted to')
    cash_adjustment = models.DecimalField(max_digits=22,decimal_places=2,default=Decimal('0.00'))
    expected_sales = money()
    cash_received = money()
    card = money()
    upi = money()
    # Original unsplit UPI remains for historical receipts only.
    paytm_business = money()
    phonepe_business = money()
    drivetrack_plus = money()
    credit_sales = money()
    expenses = money()
    notes = models.CharField(max_length=1000, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-shift__date', '-shift__number', 'salesperson__name']
        constraints = [
            models.UniqueConstraint(fields=['shift', 'salesperson'], name='one_handover_per_person_shift'),
            models.CheckConstraint(condition=models.Q(expected_sales__gte=0, cash_received__gte=0,
                card__gte=0, upi__gte=0, paytm_business__gte=0, phonepe_business__gte=0, drivetrack_plus__gte=0,
                credit_sales__gte=0, expenses__gte=0), name='nonnegative_handover_amounts'),
            models.CheckConstraint(condition=models.Q(expected_sales__gte=Round(models.F('card') + models.F('upi') +
                models.F('paytm_business') + models.F('phonepe_business') + models.F('drivetrack_plus') + models.F('credit_sales') +
                models.F('expenses'), precision=2)), name='handover_adjustments_within_sales'),
        ]

    @property
    def total_upi(self):
        return self.upi + self.paytm_business + self.phonepe_business

    @property
    def expected_cash(self):
        return self.expected_sales - self.card - self.drivetrack_plus - self.total_upi - self.credit_sales - self.expenses + self.cash_adjustment

    @property
    def variance(self):
        return self.cash_received - self.expected_cash

    @property
    def difference_amount(self):
        return abs(self.variance)

    @property
    def status(self):
        if self.variance < 0:
            return 'Shortage'
        if self.variance > 0:
            return 'Excess'
        return 'Balanced'

    @property
    def total_collections(self):
        # Credit sales and expenses are adjustments, not money received.
        return self.cash_received + self.card + self.total_upi + self.drivetrack_plus

    def clean(self):
        super().clean()
        amounts = [self.expected_sales, self.cash_received, self.card, self.upi,
            self.paytm_business, self.phonepe_business, self.drivetrack_plus, self.credit_sales, self.expenses]
        if any(value is None or not value.is_finite() for value in amounts):
            raise ValidationError('Enter a valid amount in every collection field; use 0 where needed.')
        if self.expected_cash < 0:
            raise ValidationError('Card + Drive Track Plus + Paytm for Business + PhonePe Business + earlier UPI + credit sales + expenses cannot exceed recorded sales.')
        if (self.credit_sales > 0 or self.expenses > 0 or self.variance != 0) and not self.notes.strip():
            raise ValidationError({'notes': 'Add credit/expense references and explain any shortage or excess.'})

    def __str__(self):
        return f'{self.shift} / {self.salesperson} / {self.status}'


class Debtor(models.Model):
    name = models.CharField(max_length=100, unique=True)
    phone = models.CharField(max_length=25, blank=True)
    address = models.CharField(max_length=300, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    @property
    def balance(self):
        return sum((entry.signed_amount for entry in self.transactions.all()), Decimal('0.00'))

    def __str__(self):
        return self.name


def positive_money():
    return models.DecimalField(max_digits=22, decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))])


class DebtorTransaction(models.Model):
    KINDS = [('OPENING', 'Opening balance'), ('SALE', 'Credit sale'), ('PAYMENT', 'Repayment')]
    METHODS = [('CASH', 'Cash'), ('CARD', 'Card'), ('PAYTM', 'Paytm for Business'),
        ('PHONEPE', 'PhonePe Business'), ('DRIVETRACK', 'Drive Track Plus'), ('BANK', 'Bank transfer')]
    debtor = models.ForeignKey(Debtor, on_delete=models.PROTECT, related_name='transactions')
    vehicle_number = models.CharField(max_length=30, blank=True)
    fuel_product = models.CharField(max_length=10, blank=True, choices=[('PETROL','Petrol'),('DIESEL','Diesel')])
    quantity = models.DecimalField(max_digits=16,decimal_places=3,null=True,blank=True,validators=[MinValueValidator(Decimal('0.001'))])
    saved_rate = models.DecimalField(max_digits=12,decimal_places=3,null=True,blank=True,validators=[MinValueValidator(Decimal('0.001'))])
    kind = models.CharField(max_length=10, choices=KINDS)
    date = models.DateField(default=timezone.localdate)
    amount = positive_money()
    reference = models.CharField(max_length=100, unique=True)
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, null=True, blank=True)
    salesperson = models.ForeignKey(Salesperson, on_delete=models.PROTECT, null=True, blank=True)
    payment_method = models.CharField(max_length=12, choices=METHODS, blank=True)
    received_by = models.ForeignKey(ManagerProfile, on_delete=models.PROTECT, null=True, blank=True,
        related_name='debtor_receipts')
    notes = models.CharField(max_length=1000, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date', 'created_at', 'pk']
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name='positive_debtor_amount'),
            models.UniqueConstraint(fields=['debtor'], condition=models.Q(kind='OPENING'), name='one_opening_per_debtor'),
            models.CheckConstraint(condition=(
                models.Q(kind='SALE', shift__isnull=False, salesperson__isnull=False,
                    payment_method='', received_by__isnull=True) |
                (models.Q(kind='PAYMENT', shift__isnull=True, salesperson__isnull=True,
                    received_by__isnull=False) & models.Q(payment_method__in=['CASH', 'CARD', 'PAYTM', 'PHONEPE', 'DRIVETRACK', 'BANK'])) |
                models.Q(kind='OPENING', shift__isnull=True, salesperson__isnull=True,
                    payment_method='', received_by__isnull=True)), name='valid_debtor_entry_type')]

    @property
    def signed_amount(self):
        return -self.amount if self.kind == 'PAYMENT' else self.amount

    def clean(self):
        super().clean()
        if self.date and self.date > timezone.localdate():
            raise ValidationError({'date': 'Future entries are not allowed.'})
        if self.kind == 'SALE' and (not self.shift_id or not self.salesperson_id):
            raise ValidationError('Credit fuel sales require a recorded shift and its salesperson.')
        if self.kind == 'PAYMENT' and (not self.received_by_id or not self.payment_method):
            raise ValidationError('Repayments require a payment method and receiving manager.')

    def __str__(self):
        return f'{self.debtor} / {self.get_kind_display()} / Rs {self.amount}'


class Expense(models.Model):
    SOURCES = [
        ('SHIFT_CASH', 'Salesperson shift cash'),
        ('STATION_CASH', 'Station cash'),
        ('BANK', 'Bank transfer'),
        ('PAYTM', 'Paytm for Business'),
        ('PHONEPE', 'PhonePe Business'),
        ('DRIVETRACK', 'Drive Track Plus'),
        ('UPI', 'UPI / QR'),
        ('POS', 'POS / Card swipe'),
        ('CHEQUE', 'Cheque payment'),
    ]
    CATEGORIES = [
        ('SALARY', 'Salaries & Wages'),
        ('ELECTRICITY', 'Electricity & Power'),
        ('GENERATOR', 'Generator / Fuel'),
        ('MAINTENANCE', 'Maintenance & Repairs'),
        ('CLEANING', 'Cleaning & Sanitation'),
        ('BANKING', 'Banking & POS Charges'),
        ('SUPPLIES', 'Supplies & Stationery'),
        ('TRANSPORT', 'Transport & Logistics'),
        ('UTILITIES', 'Utilities'),
        ('STAFF', 'Staff Welfare & Food'),
        ('OTHER', 'Miscellaneous / Other'),
    ]
    PAYMENT_METHODS = [
        ('CASH', 'Cash'),
        ('BANK', 'Bank Transfer'),
        ('UPI', 'UPI'),
        ('POS', 'POS / Card'),
        ('CHEQUE', 'Cheque'),
    ]
    STATUS_CHOICES = [
        ('APPROVED', 'Approved'),
        ('PENDING', 'Pending Approval'),
        ('REJECTED', 'Rejected'),
    ]
    date = models.DateField(default=timezone.localdate)
    category = models.CharField(max_length=20, choices=CATEGORIES)
    description = models.CharField(max_length=200)
    payee = models.CharField(max_length=100, blank=True)
    voucher = models.CharField(max_length=100, unique=True)
    amount = positive_money()
    source = models.CharField(max_length=20, choices=SOURCES, default='SHIFT_CASH')
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHODS, default='CASH')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='APPROVED')
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='approved_expenses')
    approved_at = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=500, blank=True)
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, null=True, blank=True)
    salesperson = models.ForeignKey(Salesperson, on_delete=models.PROTECT, null=True, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-created_at', '-pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='positive_expense_amount'),
            models.CheckConstraint(condition=(
                models.Q(source='SHIFT_CASH', shift__isnull=False, salesperson__isnull=False) |
                models.Q(source__in=['STATION_CASH', 'BANK', 'PAYTM', 'PHONEPE', 'DRIVETRACK', 'UPI', 'POS', 'CHEQUE'],
                    shift__isnull=True, salesperson__isnull=True)), name='expense_source_link')
        ]

    def clean(self):
        super().clean()
        if self.date and self.date > timezone.localdate():
            raise ValidationError({'date': 'Future expenses are not allowed.'})
        if self.source == 'SHIFT_CASH':
            if not self.shift_id or not self.salesperson_id:
                raise ValidationError('Choose the recorded shift and salesperson whose cash paid the expense.')
            if self.date != self.shift.date:
                raise ValidationError({'date': 'A shift-cash expense must use that shift\'s business date.'})
        elif self.shift_id or self.salesperson_id:
            raise ValidationError('For non-shift expenses (station cash, bank, Paytm, PhonePe, Drive Track Plus, UPI, POS or Cheque), leave shift and salesperson blank.')
        if not self.payment_method:
            if self.source in ['SHIFT_CASH', 'STATION_CASH']:
                self.payment_method = 'CASH'
            elif self.source == 'BANK':
                self.payment_method = 'BANK'
            elif self.source in ['PAYTM', 'PHONEPE', 'UPI']:
                self.payment_method = 'UPI'
            elif self.source == 'DRIVETRACK':
                self.payment_method = 'DRIVETRACK'
            elif self.source == 'POS':
                self.payment_method = 'POS'
            elif self.source == 'CHEQUE':
                self.payment_method = 'CHEQUE'
        if self.status == 'APPROVED' and not self.approved_at:
            self.approved_at = timezone.now()

    def __str__(self):
        return f'{self.date} / {self.voucher} / Rs {self.amount}'


class LubeProduct(models.Model):
    inventory_started_at = models.DateTimeField(null=True,blank=True)
    reorder_level = models.DecimalField(max_digits=12,decimal_places=3,default=Decimal('0'),validators=[MinValueValidator(Decimal('0'))])
    UNITS = [('BOTTLE', 'Bottle'), ('CAN', 'Can'), ('PIECE', 'Piece'), ('LITRE', 'Litre'), ('PACK', 'Pack')]
    name = models.CharField(max_length=150, unique=True)
    unit = models.CharField(max_length=10, choices=UNITS, default='BOTTLE')
    selling_price = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']
        constraints = [models.CheckConstraint(condition=models.Q(selling_price__gt=0), name='positive_lube_product_rate')]

    def __str__(self):
        return f'{self.name} ({self.get_unit_display()})'


class LubeSale(models.Model):
    product = models.ForeignKey(LubeProduct, on_delete=models.PROTECT, related_name='sales')
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name='lube_sales')
    salesperson = models.ForeignKey(Salesperson, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=12, decimal_places=3, validators=[MinValueValidator(Decimal('0.001'))])
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    reference = models.CharField(max_length=100, unique=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-shift__date', '-shift__number', '-pk']
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0, unit_price__gt=0), name='positive_lube_sale')]

    @property
    def amount(self):
        return (self.quantity * self.unit_price).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    def __str__(self):
        return f'{self.shift} / {self.product} / Rs {self.amount}'


class SalaryRecord(models.Model):
    salesperson = models.ForeignKey(Salesperson, on_delete=models.PROTECT)
    month = models.DateField(help_text='First day of salary month')
    base_salary = money()
    shortage_deduction = money()
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-month', 'salesperson__name']
        constraints = [models.UniqueConstraint(fields=['salesperson', 'month'], name='one_salary_per_person_month'),
            models.CheckConstraint(condition=models.Q(base_salary__gte=models.F('shortage_deduction'), shortage_deduction__gte=0), name='salary_covers_shortage')]

    @property
    def net_salary(self):
        return self.base_salary - self.shortage_deduction

    @property
    def adjustment_credit(self):
        return sum((a.salary_credit for d in self.deductions.all() for a in d.adjustments.all()), Decimal('0.00'))

    @property
    def adjusted_net_salary(self):
        return self.net_salary + self.adjustment_credit + self.shortage_recovery_credit

    @property
    def shortage_recovery_credit(self):
        return sum((r.amount for r in self.shortage_receipts.all() if not r.voided), Decimal('0.00'))

    @property
    def paid_amount(self):
        return sum((p.amount for p in self.payments.all() if not p.voided), Decimal('0.00'))

    @property
    def advance_applied(self):
        return sum((a.amount for a in self.advance_recoveries.all() if not a.voided), Decimal('0.00'))

    @property
    def outstanding_salary(self):
        return self.adjusted_net_salary - self.paid_amount - self.advance_applied


class SalaryDeduction(models.Model):
    salary = models.ForeignKey(SalaryRecord, on_delete=models.PROTECT, related_name='deductions')
    handover = models.OneToOneField(Handover, on_delete=models.PROTECT, related_name='salary_deduction')
    amount = positive_money()


class TankOpening(models.Model):
    tank = models.OneToOneField(Tank, on_delete=models.PROTECT, related_name='stock_opening')
    date = models.DateField(help_text='Stock at the start of this business date, before sales and deliveries')
    litres = meter()
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

class FuelDelivery(models.Model):
    number = models.CharField(max_length=100,unique=True,null=True,blank=True)
    tank = models.ForeignKey(Tank, on_delete=models.PROTECT, related_name='deliveries')
    date = models.DateField()
    litres = models.DecimalField(max_digits=16, decimal_places=3, validators=[MinValueValidator(Decimal('0.001'))])
    invoice = models.CharField(max_length=100)
    supplier = models.CharField(max_length=100)
    notes = models.CharField(max_length=500, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ['-date', '-pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(litres__gt=0), name='positive_fuel_delivery'),
            models.UniqueConstraint(fields=['tank', 'invoice'], name='unique_tank_fuel_delivery_invoice')
        ]

class TankDip(models.Model):
    tank = models.ForeignKey(Tank, on_delete=models.PROTECT, related_name='dips')
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT)
    physical_litres = meter()
    expected_litres = models.DecimalField(max_digits=18, decimal_places=3)
    notes = models.CharField(max_length=500, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ['-shift__date', '-pk']
        constraints = [models.UniqueConstraint(fields=['tank','shift'], name='one_dip_per_tank_close')]
    @property
    def variance(self):
        return self.physical_litres - self.expected_litres


class FuelStockAdjustment(models.Model):
    KINDS = [
        ('GAIN', 'Gain / Excess found'),
        ('LOSS', 'Loss / Leakage'),
        ('EVAPORATION', 'Evaporation loss'),
        ('CALIBRATION', 'Meter calibration / Test run'),
        ('TRANSFER', 'Tank transfer'),
        ('OTHER', 'Other authorized adjustment'),
    ]
    DIRECTIONS = [
        ('IN', 'Stock In (+)'),
        ('OUT', 'Stock Out (-)'),
    ]
    number = models.CharField(max_length=100, unique=True, null=True, blank=True)
    tank = models.ForeignKey(Tank, on_delete=models.PROTECT, related_name='stock_adjustments')
    date = models.DateField(default=timezone.localdate)
    kind = models.CharField(max_length=20, choices=KINDS, default='LOSS')
    direction = models.CharField(max_length=5, choices=DIRECTIONS, default='OUT')
    litres = models.DecimalField(max_digits=12, decimal_places=3, validators=[MinValueValidator(Decimal('0.001'))])
    reason = models.CharField(max_length=500)
    reference = models.CharField(max_length=100, unique=True)
    authorized_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='authorized_fuel_adjustments')
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='recorded_fuel_adjustments')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-created_at', '-pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(litres__gt=0), name='positive_fuel_stock_adjustment'),
        ]

    @property
    def signed_litres(self):
        return self.litres if self.direction == 'IN' else -self.litres

    def clean(self):
        super().clean()
        if self.date and self.date > timezone.localdate():
            raise ValidationError({'date': 'Future stock adjustment dates are not allowed.'})
        if self.tank_id:
            opening = TankOpening.objects.filter(tank=self.tank).first()
            if not opening:
                raise ValidationError({'tank': 'Set this tank opening stock first.'})
            if self.date < opening.date:
                raise ValidationError({'date': 'Adjustment date cannot be before the tank opening date.'})
            if self.litres and self.litres > self.tank.capacity_litres:
                raise ValidationError({'litres': 'A single stock adjustment cannot exceed tank capacity.'})
        if self.reason and len(self.reason.strip()) < 5:
            raise ValidationError({'reason': 'Provide a detailed explanation for this stock adjustment (minimum 5 characters).'})

    def __str__(self):
        sign = '+' if self.direction == 'IN' else '-'
        return f'{self.date} / {self.tank.name} / {self.get_kind_display()} ({sign}{self.litres} L)'


class AuditEvent(models.Model):
    action = models.CharField(max_length=80)
    model_name = models.CharField(max_length=80)
    object_id = models.PositiveIntegerField()
    reason = models.CharField(max_length=500)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-created_at','-pk']

class Duty(models.Model):
    cancelled = models.BooleanField(default=False)
    date = models.DateField()
    number = models.PositiveSmallIntegerField(choices=[(1,'Shift 1'),(2,'Shift 2')])
    petrol_price = models.DecimalField(max_digits=8,decimal_places=3)
    diesel_price = models.DecimalField(max_digits=8,decimal_places=3)
    closed_shift = models.OneToOneField(Shift,on_delete=models.PROTECT,null=True,blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['date','number'],condition=models.Q(cancelled=False),name='one_duty_slot')]
    def __str__(self):
        return f'{self.date} / Duty {self.number}'

class DutyAssignment(models.Model):
    duty = models.ForeignKey(Duty,on_delete=models.PROTECT,related_name='assignments')
    nozzle = models.ForeignKey(Nozzle,on_delete=models.PROTECT)
    salesperson = models.ForeignKey(Salesperson,on_delete=models.PROTECT)
    opening_litres = meter()
    opening_rupees = meter(null=True, blank=True)
    class Meta:
        ordering=['nozzle__number']
        constraints=[models.UniqueConstraint(fields=['duty','nozzle'],name='one_duty_nozzle')]

class FuelTest(models.Model):
    reading = models.ForeignKey(Reading,on_delete=models.PROTECT,related_name='tests')
    litres = models.DecimalField(max_digits=16,decimal_places=3,validators=[MinValueValidator(Decimal('0.001'))])
    disposition = models.CharField(max_length=10,choices=[('RETURNED','Returned to same tank'),('CONSUMED','Consumed / disposed')])
    reference = models.CharField(max_length=100,unique=True)
    reason = models.CharField(max_length=500)
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class OtherIncome(models.Model):
    date = models.DateField()
    shift = models.ForeignKey(Shift,on_delete=models.PROTECT)
    salesperson = models.ForeignKey(Salesperson,on_delete=models.PROTECT)
    description = models.CharField(max_length=200)
    amount = positive_money()
    reference = models.CharField(max_length=100,unique=True)
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

class DigitalCollection(models.Model):
    number = models.CharField(max_length=100,unique=True,null=True,blank=True)
    shift = models.ForeignKey(Shift,on_delete=models.PROTECT)
    salesperson = models.ForeignKey(Salesperson,on_delete=models.PROTECT)
    method = models.CharField(max_length=12,choices=[('CARD','Card / POS'),('PAYTM','Paytm for Business'),('PHONEPE','PhonePe Business'),('DRIVETRACK','Drive Track Plus')])
    amount = positive_money()
    reference = models.CharField(max_length=100,unique=True)
    terminal = models.CharField(max_length=100,blank=True,help_text='Merchant/terminal identifier; no credentials')
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

class LubeMovement(models.Model):
    supplier_invoice = models.CharField(max_length=100,blank=True)
    product = models.ForeignKey(LubeProduct,on_delete=models.PROTECT,related_name='movements')
    date = models.DateField()
    kind = models.CharField(max_length=10,choices=[('OPENING','Opening stock'),('PURCHASE','Purchase receipt'),('WASTAGE','Wastage'),('ADJUST_IN','Stock adjustment in'),('ADJUST_OUT','Stock adjustment out')])
    quantity = models.DecimalField(max_digits=12,decimal_places=3,validators=[MinValueValidator(Decimal('0'))])
    unit_cost = models.DecimalField(max_digits=12,decimal_places=2,default=Decimal('0'),validators=[MinValueValidator(Decimal('0'))])
    reference = models.CharField(max_length=100,unique=True)
    supplier = models.CharField(max_length=100,blank=True)
    notes = models.CharField(max_length=500,blank=True)
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

class CashMovement(models.Model):
    shift = models.ForeignKey(Shift,on_delete=models.PROTECT)
    salesperson = models.ForeignKey(Salesperson,on_delete=models.PROTECT)
    manager = models.ForeignKey(ManagerProfile,on_delete=models.PROTECT)
    kind = models.CharField(max_length=10,choices=[('FLOAT','Opening cash float'),('OFFICE_IN','Cash received from office'),('RETURN','Cash returned to manager')])
    amount = positive_money()
    reference = models.CharField(max_length=100,unique=True)
    notes = models.CharField(max_length=500,blank=True)
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

class BankReconciliation(models.Model):
    voided = models.BooleanField(default=False)
    collection = models.ForeignKey(DigitalCollection,on_delete=models.PROTECT,related_name='reconciliations')
    settlement_date = models.DateField()
    bank_name = models.CharField(max_length=100)
    bank_reference = models.CharField(max_length=100,unique=True)
    net_received = money()
    fee = money()
    notes = models.CharField(max_length=500,blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints=[models.UniqueConstraint(fields=['collection'],condition=models.Q(voided=False),name='one_active_bank_match')]

class SalesReceipt(models.Model):
    number = models.CharField(max_length=100,unique=True)
    reading = models.ForeignKey(Reading,on_delete=models.PROTECT,null=True,blank=True)
    lube_sale = models.ForeignKey(LubeSale,on_delete=models.PROTECT,null=True,blank=True)
    customer_name = models.CharField(max_length=100)
    vehicle_number = models.CharField(max_length=30,blank=True)
    description = models.CharField(max_length=200)
    quantity = models.DecimalField(max_digits=16,decimal_places=3)
    rate = models.DecimalField(max_digits=12,decimal_places=3)
    amount = positive_money()
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints=[models.CheckConstraint(condition=(models.Q(reading__isnull=False,lube_sale__isnull=True)|models.Q(reading__isnull=True,lube_sale__isnull=False)),name='receipt_one_source'), models.UniqueConstraint(fields=['lube_sale'],condition=models.Q(voided=False,lube_sale__isnull=False),name='one_active_lube_receipt')]


class NumberSeries(models.Model):
    key = models.CharField(max_length=40,unique=True)
    last_number = models.PositiveIntegerField(default=0)


class Supplier(models.Model):
    name = models.CharField(max_length=120,unique=True)
    phone = models.CharField(max_length=30,blank=True)
    address = models.CharField(max_length=500,blank=True)
    active = models.BooleanField(default=True)
    class Meta:
        ordering=['name']
    def __str__(self):return self.name
    @property
    def outstanding(self):
        return sum((p.outstanding for p in self.purchases.filter(voided=False)),Decimal('0.00'))

class FuelPurchase(models.Model):
    number = models.CharField(max_length=100,unique=True)
    supplier = models.ForeignKey(Supplier,on_delete=models.PROTECT,related_name='purchases')
    delivery = models.ForeignKey(FuelDelivery,on_delete=models.PROTECT,related_name='purchases')
    date = models.DateField()
    supplier_invoice = models.CharField(max_length=100)
    invoiced_litres = models.DecimalField(max_digits=16,decimal_places=3,validators=[MinValueValidator(Decimal('0.001'))])
    unit_cost = models.DecimalField(max_digits=12,decimal_places=4,validators=[MinValueValidator(Decimal('0.0001'))])
    freight = money()
    notes = models.CharField(max_length=500,blank=True)
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-date','-pk']
        constraints=[
            models.UniqueConstraint(fields=['supplier','supplier_invoice','delivery'],condition=models.Q(voided=False),name='unique_active_supplier_invoice'),
            models.UniqueConstraint(fields=['delivery'],condition=models.Q(voided=False),name='one_active_purchase_per_delivery')
        ]
    def __str__(self):return self.number
    @property
    def fuel_cost(self):return (self.invoiced_litres*self.unit_cost).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
    @property
    def total(self):return self.fuel_cost+self.freight
    @property
    def paid(self):return sum((p.amount for p in self.payments.filter(voided=False)),Decimal('0.00'))
    @property
    def credits(self):return sum((c.amount for c in self.credit_notes.filter(voided=False)),Decimal('0.00'))
    @property
    def outstanding(self):return self.total-self.paid-self.credits
    @property
    def delivery_variance(self):return self.delivery.litres-self.invoiced_litres

class SupplierPayment(models.Model):
    METHODS=[('CASH','Station cash'),('BANK','Bank transfer'),('PAYTM','Paytm for Business'),('PHONEPE','PhonePe Business'),('CARD','Card')]
    number=models.CharField(max_length=100,unique=True)
    purchase=models.ForeignKey(FuelPurchase,on_delete=models.PROTECT,related_name='payments')
    date=models.DateField()
    amount=positive_money()
    method=models.CharField(max_length=10,choices=METHODS)
    external_reference=models.CharField(max_length=100,blank=True)
    notes=models.CharField(max_length=500,blank=True)
    voided=models.BooleanField(default=False)
    recorded_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-date','-pk']
        constraints=[models.UniqueConstraint(fields=['method','external_reference'],condition=models.Q(voided=False)&~models.Q(external_reference=''),name='unique_active_supplier_transfer')]

class SupplierCredit(models.Model):
    number=models.CharField(max_length=100,unique=True)
    purchase=models.ForeignKey(FuelPurchase,on_delete=models.PROTECT,related_name='credit_notes')
    date=models.DateField()
    supplier_credit_reference=models.CharField(max_length=100)
    amount=positive_money()
    reason=models.CharField(max_length=500)
    voided=models.BooleanField(default=False)
    recorded_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-date','-pk']
        constraints=[models.UniqueConstraint(fields=['purchase','supplier_credit_reference'],condition=models.Q(voided=False),name='unique_active_supplier_credit')]


class StaffAccess(models.Model):
    ORGANISATION_CHOICES = [
        ('station1', 'Hamara Pump Narai'),
        ('station2', 'IOCL Shree Govind KSK'),
    ]
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='station_access')
    role = models.CharField(max_length=12, choices=[('CASHIER', 'Cashier'), ('MANAGER', 'Manager'), ('ACCOUNTANT', 'Accountant'), ('VIEWER', 'Viewer')])
    organisation = models.CharField(max_length=32, choices=ORGANISATION_CHOICES, default='station1')
    must_change_password = models.BooleanField(default=False, help_text='Require password change on next login')
    active = models.BooleanField(default=True)

    def __str__(self):
        return f'{self.user} / {self.get_role_display()} ({self.get_organisation_display()})'


class BusinessDayClose(models.Model):
    date = models.DateField(unique=True)
    status = models.CharField(max_length=12, default='DRAFT', choices=[('DRAFT', 'Draft'), ('SUBMITTED', 'Submitted'), ('REVIEWED', 'Reviewed'), ('CLOSED', 'Closed')])
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='submitted_days')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='reviewed_days')
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='closed_days')
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    snapshot = models.JSONField(default=dict)
    fingerprint = models.CharField(max_length=64, blank=True)
    exception_reason = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ['-date']

    def __str__(self):
        return f'{self.date} / {self.status}'


class MoneyAccount(models.Model):
    name = models.CharField(max_length=100, unique=True)
    kind = models.CharField(max_length=8, choices=[('CASH', 'Station cash'), ('BANK', 'Bank account')])
    opening_date = models.DateField()
    opening_balance = models.DecimalField(max_digits=16, decimal_places=2)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['kind'], condition=models.Q(kind='CASH'), name='one_station_cash_pool')]

    def __str__(self):
        return self.name


class MoneyTransfer(models.Model):
    number = models.CharField(max_length=100, unique=True)
    date = models.DateField()
    source = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, related_name='transfers_out')
    destination = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, related_name='transfers_in')
    amount = positive_money()
    external_reference = models.CharField(max_length=100)
    notes = models.CharField(max_length=500)
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=~models.Q(source=models.F('destination')), name='transfer_different_accounts'),
            models.UniqueConstraint(fields=['external_reference'], condition=models.Q(voided=False), name='one_active_money_transfer_reference')]


class BankAllocation(models.Model):
    KINDS = [('SETTLEMENT', 'Digital settlement'), ('EXPENSE', 'Bank-paid expense'), ('DEBTOR', 'Debtor bank repayment'), ('SUPPLIER', 'Supplier bank payment')]
    kind = models.CharField(max_length=12, choices=KINDS)
    source_id = models.PositiveIntegerField()
    date = models.DateField()
    account = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['kind', 'source_id'], name='one_account_per_bank_source')]


class PaymentImportBatch(models.Model):
    provider = models.CharField(max_length=8, choices=[('PAYTM', 'Paytm Business'), ('PHONEPE', 'PhonePe Business')])
    merchant = models.CharField(max_length=100)
    checksum = models.CharField(max_length=64)
    new_rows = models.PositiveIntegerField(default=0)
    duplicate_rows = models.PositiveIntegerField(default=0)
    imported_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['provider', 'merchant', 'checksum'], name='one_provider_file_import')]


class PaymentEvidence(models.Model):
    batch = models.ForeignKey(PaymentImportBatch, on_delete=models.PROTECT)
    provider = models.CharField(max_length=8, choices=PaymentImportBatch._meta.get_field('provider').choices)
    merchant = models.CharField(max_length=100)
    reference = models.CharField(max_length=100)
    date = models.DateField()
    amount = positive_money()
    description = models.CharField(max_length=200, blank=True)
    collection = models.OneToOneField(DigitalCollection, on_delete=models.PROTECT, null=True, blank=True)
    matched_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True)
    matched_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['provider', 'merchant', 'reference'], name='one_provider_transaction_evidence')]


class TankQualityObservation(models.Model):
    tank = models.ForeignKey(Tank, on_delete=models.PROTECT)
    date = models.DateField()
    kind = models.CharField(max_length=10, choices=[('MORNING', 'Morning observation'), ('DELIVERY', 'After delivery observation')])
    delivery = models.ForeignKey(FuelDelivery, on_delete=models.PROTECT, null=True, blank=True)
    observed_at = models.DateTimeField()
    observed_density = models.DecimalField(max_digits=8, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    temperature_c = models.DecimalField(max_digits=5, decimal_places=2, validators=[MinValueValidator(Decimal('-50')), MaxValueValidator(Decimal('100'))])
    density_15c = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal('0.01'))])
    correction_source = models.CharField(max_length=200, blank=True)
    water_mm = models.DecimalField(max_digits=8, decimal_places=2, validators=[MinValueValidator(Decimal('0'))])
    notes = models.CharField(max_length=500, blank=True)
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-observed_at']
        constraints = [models.UniqueConstraint(fields=['tank', 'date'], condition=models.Q(kind='MORNING', voided=False), name='one_active_morning_observation'),
            models.UniqueConstraint(fields=['delivery'], condition=models.Q(kind='DELIVERY', voided=False), name='one_active_delivery_observation')]

    def clean(self):
        if self.date and self.date > timezone.localdate():
            raise ValidationError('Future observation dates are not allowed.')
        if self.observed_at and (self.observed_at > timezone.now() or timezone.localtime(self.observed_at).date() != self.date):
            raise ValidationError('Observed time must be on the selected business date and cannot be in the future.')
        if self.kind == 'DELIVERY':
            if not self.delivery_id or self.delivery.tank_id != self.tank_id or self.delivery.date != self.date:
                raise ValidationError('Choose a delivery for this tank and business date.')
        elif self.delivery_id:
            raise ValidationError('Morning observations must not be linked to a delivery.')
        if self.density_15c is not None and not self.correction_source.strip():
            raise ValidationError('Record the approved table/instrument/reference used for density at 15°C.')


class SalaryShortageAdjustment(models.Model):
    deduction = models.ForeignKey(SalaryDeduction, on_delete=models.PROTECT, related_name='adjustments')
    request_id = models.UUIDField(unique=True)
    previous_amount = money()
    revised_amount = money()
    reason = models.CharField(max_length=500)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def salary_credit(self):
        return self.previous_amount - self.revised_amount

    class Meta:
        ordering = ['pk']


class ShiftDiscount(models.Model):
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name='discounts')
    salesperson = models.ForeignKey(Salesperson, on_delete=models.PROTECT)
    request_id = models.UUIDField(unique=True)
    amount = positive_money()
    reason = models.CharField(max_length=500)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    voided = models.BooleanField(default=False)


class BulkSaleAllocation(models.Model):
    reading = models.ForeignKey(Reading, on_delete=models.PROTECT, related_name='bulk_allocations')
    customer = models.CharField(max_length=100)
    vehicle_number = models.CharField(max_length=30, blank=True)
    quantity = models.DecimalField(max_digits=16,decimal_places=3,validators=[MinValueValidator(Decimal('0.001'))])
    request_id = models.UUIDField(unique=True)
    reference = models.CharField(max_length=100,unique=True)
    reason = models.CharField(max_length=500)
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def gross_value(self):
        return (self.quantity*self.reading.unit_price).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)


class SalaryPayment(models.Model):
    salary = models.ForeignKey(SalaryRecord,on_delete=models.PROTECT,related_name='payments')
    account = models.ForeignKey(MoneyAccount,on_delete=models.PROTECT)
    date = models.DateField()
    amount = positive_money()
    number = models.CharField(max_length=100,unique=True)
    request_id = models.UUIDField(unique=True)
    external_reference = models.CharField(max_length=100,blank=True)
    notes = models.CharField(max_length=500)
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0),name='positive_salary_payment')]


class SalaryAdvance(models.Model):
    salesperson = models.ForeignKey(Salesperson,on_delete=models.PROTECT)
    account = models.ForeignKey(MoneyAccount,on_delete=models.PROTECT)
    date = models.DateField()
    amount = positive_money()
    number = models.CharField(max_length=100,unique=True)
    request_id = models.UUIDField(unique=True)
    external_reference = models.CharField(max_length=100,blank=True)
    notes = models.CharField(max_length=500)
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def cleared_amount(self):
        return sum((r.amount for r in self.recoveries.all() if not r.voided),Decimal('0.00'))

    @property
    def remaining_amount(self):
        return self.amount-self.cleared_amount if not self.voided else Decimal('0.00')

    class Meta:
        constraints=[models.CheckConstraint(condition=models.Q(amount__gt=0),name='positive_salary_advance')]


class AdvanceRecovery(models.Model):
    advance = models.ForeignKey(SalaryAdvance,on_delete=models.PROTECT,related_name='recoveries')
    salary = models.ForeignKey(SalaryRecord,on_delete=models.PROTECT,related_name='advance_recoveries')
    date = models.DateField()
    amount = positive_money()
    request_id = models.UUIDField(unique=True)
    reason = models.CharField(max_length=500)
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints=[models.CheckConstraint(condition=models.Q(amount__gt=0),name='positive_advance_recovery')]


class ShortageRecovery(models.Model):
    handover = models.ForeignKey(Handover,on_delete=models.PROTECT,related_name='shortage_recoveries')
    salary = models.ForeignKey(SalaryRecord,on_delete=models.PROTECT,related_name='shortage_receipts',null=True,blank=True)
    account = models.ForeignKey(MoneyAccount,on_delete=models.PROTECT)
    date = models.DateField()
    amount = positive_money()
    number = models.CharField(max_length=100,unique=True)
    request_id = models.UUIDField(unique=True)
    external_reference = models.CharField(max_length=100,blank=True)
    notes = models.CharField(max_length=500)
    voided = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints=[models.CheckConstraint(condition=models.Q(amount__gt=0),name='positive_shortage_recovery')]


class UserTwoFactor(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='two_factor')
    secret = models.CharField(max_length=64, blank=True)
    is_enabled = models.BooleanField(default=False)
    backup_codes = models.JSONField(default=dict)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.user.username} (2FA: {"Enabled" if self.is_enabled else "Disabled"})'


class LoginAttemptTracker(models.Model):
    key = models.CharField(max_length=150, unique=True)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(auto_now=True)

    def is_locked(self):
        if self.locked_until and timezone.now() < self.locked_until:
            return True
        return False

    def record_failure(self, max_attempts=5, lockout_minutes=15):
        now = timezone.now()
        if self.locked_until and now >= self.locked_until:
            self.failed_attempts = 0
            self.locked_until = None
        self.failed_attempts += 1
        if self.failed_attempts >= max_attempts:
            from datetime import timedelta
            self.locked_until = now + timedelta(minutes=lockout_minutes)
        self.save()

    def record_success(self):
        self.failed_attempts = 0
        self.locked_until = None
        self.save()

    def __str__(self):
        return f'{self.key} ({self.failed_attempts} fails, locked: {self.is_locked()})'
