from django import forms
from decimal import Decimal
from django.forms import formset_factory
from .models import Shift, Reading, Salesperson, ManagerProfile, Handover, Debtor, DebtorTransaction, Expense, LubeProduct, LubeSale
from django.utils import timezone

class ShiftForm(forms.ModelForm):
    petrol_price = forms.DecimalField(label='Petrol price (Rs/L)', max_digits=8,
        decimal_places=3, min_value=Decimal('0.001'), required=False,
        widget=forms.NumberInput(attrs={'step': '0.001', 'min': '0.001', 'inputmode': 'decimal', 'autocomplete': 'off'}))
    diesel_price = forms.DecimalField(label='Diesel price (Rs/L)', max_digits=8,
        decimal_places=3, min_value=Decimal('0.001'), required=False,
        widget=forms.NumberInput(attrs={'step': '0.001', 'min': '0.001', 'inputmode': 'decimal', 'autocomplete': 'off'}))
    start_time = forms.TimeField(label='Shift start time', required=False,
        widget=forms.TimeInput(attrs={'type': 'time'}))
    end_time = forms.TimeField(label='Shift end time', required=False,
        widget=forms.TimeInput(attrs={'type': 'time'}))
    remarks = forms.CharField(label='Shift remarks', required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Shift notes / observations (optional)', 'maxlength': '500'}))
    class Meta:
        model = Shift
        fields = ['date', 'number', 'start_time', 'end_time', 'remarks']
        widgets = {'date': forms.DateInput(attrs={'type': 'date'})}

class ReadingForm(forms.ModelForm):
    salesperson = forms.ModelChoiceField(queryset=Salesperson.objects.filter(active=True),
        empty_label='Select person', required=True)
    opening_rupees = forms.DecimalField(max_digits=16, decimal_places=3, min_value=0, required=False,
        widget=forms.NumberInput(attrs={'step': '0.001', 'min': '0', 'placeholder': 'Rupee start', 'class': 'rupee-input', 'inputmode': 'decimal', 'autocomplete': 'off'}))
    closing_rupees = forms.DecimalField(max_digits=16, decimal_places=3, min_value=0, required=False,
        widget=forms.NumberInput(attrs={'step': '0.001', 'min': '0', 'placeholder': 'Rupee close', 'class': 'rupee-input', 'inputmode': 'decimal', 'autocomplete': 'off'}))
    testing_litres = forms.DecimalField(max_digits=16, decimal_places=3, min_value=0, required=False, initial=Decimal('0.000'),
        widget=forms.NumberInput(attrs={'step': '0.001', 'min': '0', 'placeholder': '0.000', 'class': 'testing-input', 'inputmode': 'decimal', 'autocomplete': 'off'}))
    remarks = forms.CharField(max_length=255, required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Nozzle notes', 'class': 'reading-remarks'}))
    is_rollover = forms.BooleanField(required=False, label='Litre rollover',
        widget=forms.CheckboxInput(attrs={'class': 'rollover-check'}))
    meter_max_capacity = forms.DecimalField(max_digits=16, decimal_places=3, min_value=100, required=False,
        widget=forms.NumberInput(attrs={'step': '1', 'min': '100', 'placeholder': 'Litre cap (e.g. 100000)', 'class': 'rollover-cap', 'inputmode': 'decimal', 'autocomplete': 'off'}))
    rollover_reason = forms.CharField(max_length=500, required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Explain rollover/reset', 'class': 'rollover-reason'}))
    rupee_is_rollover = forms.BooleanField(required=False, label='Rupee rollover',
        widget=forms.CheckboxInput(attrs={'class': 'rupee-rollover-check'}))
    rupee_max_capacity = forms.DecimalField(max_digits=16, decimal_places=3, min_value=1000, required=False,
        widget=forms.NumberInput(attrs={'step': '1', 'min': '1000', 'placeholder': 'Rupee capacity', 'class': 'rupee-rollover-cap', 'inputmode': 'decimal', 'autocomplete': 'off'}))

    class Meta:
        model = Reading
        fields = ['salesperson', 'opening_litres', 'closing_litres', 'opening_rupees', 'closing_rupees',
                  'testing_litres', 'remarks', 'is_rollover', 'meter_max_capacity', 'rollover_reason',
                  'rupee_is_rollover', 'rupee_max_capacity']
        widgets = {
            'opening_litres': forms.NumberInput(attrs={'step': '0.001', 'min': '0', 'class': 'meter-input', 'inputmode': 'decimal', 'autocomplete': 'off'}),
            'closing_litres': forms.NumberInput(attrs={'step': '0.001', 'min': '0', 'class': 'meter-input', 'inputmode': 'decimal', 'autocomplete': 'off'}),
        }

    def clean(self):
        cleaned_data = super().clean()
        opening = cleaned_data.get('opening_litres')
        closing = cleaned_data.get('closing_litres')
        is_rollover = cleaned_data.get('is_rollover')
        capacity = cleaned_data.get('meter_max_capacity')
        reason = cleaned_data.get('rollover_reason')
        testing = cleaned_data.get('testing_litres') or Decimal('0.000')

        if opening is not None and closing is not None:
            if is_rollover:
                if not capacity:
                    self.add_error('meter_max_capacity', 'Specify meter capacity for rollover calculation.')
                elif opening > capacity:
                    self.add_error('opening_litres', 'Opening reading cannot exceed meter capacity.')
                if not reason or not reason.strip():
                    self.add_error('rollover_reason', 'Reason is required for meter rollover or reset.')
                elif capacity:
                    dispensed = (capacity - opening) + closing
                    if testing < 0 or testing > dispensed:
                        self.add_error('testing_litres', 'Testing cannot exceed dispensed litres.')
            else:
                if closing < opening:
                    self.add_error('closing_litres', 'Closing must be at least opening; check rollover box if meter reset or rolled over.')
                elif testing < 0 or testing > (closing - opening):
                    self.add_error('testing_litres', 'Testing cannot exceed dispensed litres.')

        opening_rs = cleaned_data.get('opening_rupees')
        closing_rs = cleaned_data.get('closing_rupees')
        rupee_rollover = cleaned_data.get('rupee_is_rollover')
        rupee_cap = cleaned_data.get('rupee_max_capacity')

        if opening_rs is not None or closing_rs is not None:
            if opening_rs is None:
                self.add_error('opening_rupees', 'Enter opening rupees when closing rupees is provided.')
            elif closing_rs is None:
                self.add_error('closing_rupees', 'Enter closing rupees when opening rupees is provided.')
            else:
                if rupee_rollover:
                    if not rupee_cap:
                        self.add_error('rupee_max_capacity', 'Specify rupee meter capacity for rollover calculation.')
                    elif opening_rs > rupee_cap:
                        self.add_error('opening_rupees', 'Opening rupees cannot exceed meter capacity.')
                elif closing_rs < opening_rs:
                    self.add_error('closing_rupees', 'Closing rupees must be at least opening rupees.')

        return cleaned_data

def get_reading_formset(nozzle_count=8):
    return formset_factory(ReadingForm, extra=0, min_num=nozzle_count, max_num=nozzle_count,
        validate_min=True, validate_max=True, absolute_max=8)

ReadingFormSet = get_reading_formset(8)


class HandoverShiftForm(forms.Form):
    date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'forecourt-input', 'id': 'id_shift_date'}),
        label='Business Date'
    )
    shift_number = forms.TypedChoiceField(
        coerce=int,
        choices=[(1, 'Shift 1 (Day)'), (2, 'Shift 2 (Night)')],
        required=False,
        widget=forms.Select(attrs={'class': 'forecourt-select', 'id': 'id_shift_number'}),
        label='Shift'
    )
    shift = forms.ModelChoiceField(
        queryset=Shift.objects.filter(readings__isnull=False).distinct(),
        required=False,
        label='Completed shift',
        empty_label='Choose a recorded shift'
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        s = None
        if self.is_bound:
            shift_pk = self.data.get('shift')
            if shift_pk:
                try:
                    s = Shift.objects.filter(pk=int(shift_pk)).first()
                except (ValueError, TypeError):
                    pass
        elif self.initial.get('shift'):
            init_s = self.initial['shift']
            if isinstance(init_s, int):
                s = Shift.objects.filter(pk=init_s).first()
            elif isinstance(init_s, Shift):
                s = init_s

        if s:
            if not self.initial.get('date'):
                self.fields['date'].initial = s.date
            if not self.initial.get('shift_number'):
                self.fields['shift_number'].initial = s.number

    def clean(self):
        cleaned_data = super().clean()
        shift = cleaned_data.get('shift')
        date = cleaned_data.get('date')
        shift_number = cleaned_data.get('shift_number')

        if not shift and date and shift_number:
            shift = Shift.objects.filter(date=date, number=shift_number).first()
            if not shift:
                raise forms.ValidationError(f'No shift recorded for {date} (Shift {shift_number}).')
            cleaned_data['shift'] = shift

        if shift:
            cleaned_data['date'] = shift.date
            cleaned_data['shift_number'] = shift.number
        elif not cleaned_data.get('shift'):
            raise forms.ValidationError('Please select both date and shift.')

        return cleaned_data


class HandoverForm(forms.ModelForm):
    submitted_to = forms.ModelChoiceField(queryset=ManagerProfile.objects.filter(active=True),
        label='Cash submitted to', empty_label='Choose the receiving manager')
    drivetrack_plus = forms.DecimalField(
        required=False, initial=Decimal('0.00'), min_value=Decimal('0.00'),
        label='Drive Track Plus (₹)',
        widget=forms.NumberInput(attrs={'step': '0.01', 'min': '0'})
    )

    class Meta:
        model = Handover
        fields = ['submitted_to', 'cash_received', 'card', 'drivetrack_plus', 'paytm_business', 'phonepe_business', 'credit_sales', 'expenses', 'notes']
        labels = {'cash_received': 'Cash submitted (₹)', 'card': 'Card collections (₹)',
            'drivetrack_plus': 'Drive Track Plus (₹)',
            'paytm_business': 'Paytm for Business (₹)', 'phonepe_business': 'PhonePe Business (₹)',
            'credit_sales': 'Debtor / credit sales (₹)',
            'expenses': 'Expenses (₹)', 'notes': 'References and explanation'}
        widgets = {name: forms.NumberInput(attrs={'step': '0.01', 'min': '0'}) for name in
            ['cash_received', 'card', 'drivetrack_plus', 'paytm_business', 'phonepe_business', 'credit_sales', 'expenses']}
        widgets['notes'] = forms.Textarea(attrs={'rows': 3, 'maxlength': 1000})

    def clean_drivetrack_plus(self):
        val = self.cleaned_data.get('drivetrack_plus')
        return val if val is not None else Decimal('0.00')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .operations import digital_totals
        if self.instance.shift_id and self.instance.salesperson_id:
            tracked=digital_totals(self.instance.shift,self.instance.salesperson)
            if tracked is not None:
                for name,amount in tracked.items():
                    self.fields[name].disabled=True
                    self.initial[name]=amount
                    self.fields[name].help_text='Total from saved digital transaction records.'
        for name in ['credit_sales', 'expenses']:
            self.fields[name].disabled = True
            self.fields[name].help_text = 'Total from linked records. Add records before saving this handover.'


class ManagerProfileForm(forms.ModelForm):
    class Meta:
        model = ManagerProfile
        fields = ['name', 'phone', 'notes', 'active']
        labels = {'name': 'Manager name', 'phone': 'Phone (optional)', 'notes': 'Profile notes (optional)'}
        widgets = {'notes': forms.Textarea(attrs={'rows': 3})}


class DebtorForm(forms.ModelForm):
    opening_balance = forms.DecimalField(max_digits=22, decimal_places=2, min_value=0,
        initial=Decimal('0.00'), required=False, label='Opening amount owed (₹)',
        widget=forms.NumberInput(attrs={'min': '0', 'step': '0.01'}))
    opening_date = forms.DateField(initial=timezone.localdate, required=False,
        widget=forms.DateInput(attrs={'type': 'date'}), label='Opening balance date')

    class Meta:
        model = Debtor
        fields = ['name', 'phone', 'address', 'active']
        labels = {'name': 'Customer / debtor name', 'phone': 'Phone (optional)', 'address': 'Address (optional)'}

    def clean(self):
        values = super().clean()
        if values.get('opening_balance') and not values.get('opening_date'):
            self.add_error('opening_date', 'Enter the date for the opening balance.')
        if values.get('opening_date') and values['opening_date'] > timezone.localdate():
            self.add_error('opening_date', 'Future opening balances are not allowed.')
        return values


class DebtorProfileForm(forms.ModelForm):
    class Meta:
        model = Debtor
        fields = ['name', 'phone', 'address', 'active']


class CreditSaleForm(forms.Form):
    debtor = forms.ModelChoiceField(queryset=Debtor.objects.filter(active=True), label='Debtor / customer',
        widget=forms.Select(attrs={'class': 'forecourt-select', 'id': 'id_debtor'}))
    shift = forms.ModelChoiceField(queryset=Shift.objects.filter(readings__isnull=False).distinct(), label='Recorded shift',
        widget=forms.Select(attrs={'class': 'forecourt-select', 'id': 'id_shift'}))
    salesperson = forms.ModelChoiceField(queryset=Salesperson.objects.all(),
        widget=forms.Select(attrs={'class': 'forecourt-select', 'id': 'id_salesperson'}))
    amount = forms.DecimalField(max_digits=22, decimal_places=2, min_value=Decimal('0.01'),
        label='Credit sale amount (₹)', widget=forms.NumberInput(attrs={'min': '0.01', 'step': '0.01', 'class': 'forecourt-gauge-input amount-input', 'id': 'id_amount', 'placeholder': '0.00', 'autocomplete': 'off'}))
    reference = forms.CharField(max_length=100, label='Unique credit-slip reference',
        widget=forms.TextInput(attrs={'class': 'forecourt-input', 'id': 'id_reference'}))
    notes = forms.CharField(max_length=1000, required=False, widget=forms.Textarea(attrs={'rows': 2, 'class': 'forecourt-textarea', 'id': 'id_notes', 'placeholder': 'e.g. Driver name, mobile #, meter note...'}))


class DebtorPaymentForm(forms.Form):
    date = forms.DateField(initial=timezone.localdate, widget=forms.DateInput(attrs={'type': 'date'}))
    amount = forms.DecimalField(max_digits=22, decimal_places=2, min_value=Decimal('0.01'),
        label='Repayment amount (₹)', widget=forms.NumberInput(attrs={'min': '0.01', 'step': '0.01'}))
    payment_method = forms.ChoiceField(choices=DebtorTransaction.METHODS)
    received_by = forms.ModelChoiceField(queryset=ManagerProfile.objects.filter(active=True), label='Received by manager')
    reference = forms.CharField(max_length=100, label='Unique receipt / transaction reference')
    notes = forms.CharField(max_length=1000, required=False, widget=forms.Textarea(attrs={'rows': 3}))


class ExpenseForm(forms.ModelForm):
    class Meta:
        model = Expense
        fields = ['date', 'source', 'payment_method', 'shift', 'salesperson', 'category', 'description', 'payee', 'voucher', 'amount', 'notes', 'status']
        labels = {
            'source': 'Paid from',
            'payment_method': 'Payment method',
            'shift': 'Recorded shift (shift cash only)',
            'salesperson': 'Salesperson (shift cash only)',
            'voucher': 'Unique voucher / bill reference',
            'payee': 'Paid to / Supplier (optional)',
            'amount': 'Expense amount (₹)',
            'notes': 'Notes / Remarks (optional)',
            'status': 'Approval status',
        }
        widgets = {
            'date': forms.DateInput(attrs={'type': 'date'}),
            'amount': forms.NumberInput(attrs={'min': '0.01', 'step': '0.01'}),
            'notes': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Optional notes / bill details'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk and 'status' in self.fields:
            self.fields['status'].initial = 'APPROVED'


class LubeProductForm(forms.ModelForm):
    class Meta:
        model = LubeProduct
        fields = ['name', 'unit', 'selling_price', 'reorder_level', 'active']
        labels = {'name': 'Product name and pack size', 'unit': 'Sales unit', 'selling_price': 'Current selling price per unit (₹)'}
        widgets = {'selling_price': forms.NumberInput(attrs={'min': '0.01', 'step': '0.01'})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.sales.exists():
            self.fields['unit'].disabled = True


class LubeSaleForm(forms.ModelForm):
    product = forms.ModelChoiceField(queryset=LubeProduct.objects.filter(active=True))
    salesperson = forms.ModelChoiceField(queryset=Salesperson.objects.filter(active=True))
    shift = forms.ModelChoiceField(queryset=Shift.objects.filter(readings__isnull=False).distinct())

    class Meta:
        model = LubeSale
        fields = ['shift', 'salesperson', 'product', 'quantity', 'unit_price', 'reference']
        labels = {'quantity': 'Quantity in the product\'s sales unit', 'unit_price': 'Selling price per unit (₹)',
            'reference': 'Unique sale / bill reference'}
        widgets = {'quantity': forms.NumberInput(attrs={'step': '0.001', 'min': '0.001'}),
            'unit_price': forms.NumberInput(attrs={'step': '0.01', 'min': '0.01'})}


class SalaryForm(forms.Form):
    salesperson = forms.ModelChoiceField(queryset=Salesperson.objects.all())
    month = forms.DateField(label='Salary month', input_formats=['%Y-%m'],
        widget=forms.DateInput(format='%Y-%m', attrs={'type': 'month'}))
    base_salary = forms.DecimalField(label='Fixed monthly salary (Rs)', max_digits=22,
        decimal_places=2, min_value=Decimal('0.01'))

    def clean_month(self):
        month = self.cleaned_data['month'].replace(day=1)
        if month > timezone.localdate().replace(day=1):
            raise forms.ValidationError('Choose this month or an earlier month.')
        return month


from .models import Tank, TankOpening, FuelDelivery, TankDip, FuelStockAdjustment
class TankOpeningForm(forms.ModelForm):
    class Meta:
        model = TankOpening
        fields = ['tank','date','litres']
        widgets = {'date':forms.DateInput(attrs={'type':'date'})}
        labels = {'litres':'Opening stock (litres)', 'date':'Opening business date'}

class FuelDeliveryForm(forms.ModelForm):
    class Meta:
        model = FuelDelivery
        fields = ['tank','date','litres','invoice','supplier','notes']
        widgets = {'date':forms.DateInput(attrs={'type':'date'})}
        labels = {'litres':'Litres received', 'invoice':'Unique invoice / delivery reference'}

class CombinedFuelDeliveryForm(forms.Form):
    date = forms.DateField(
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'forecourt-input', 'id': 'id_delivery_date'}),
        label='Business Date'
    )
    invoice = forms.CharField(
        max_length=100,
        widget=forms.TextInput(attrs={'class': 'forecourt-input', 'placeholder': 'e.g. HPCL-984210 / 2026/04812', 'id': 'id_invoice', 'autocomplete': 'off'}),
        label='Invoice / Challan Reference'
    )
    supplier = forms.CharField(
        max_length=100,
        widget=forms.TextInput(attrs={'class': 'forecourt-input', 'placeholder': 'e.g. Hindustan Petroleum (HPCL)', 'id': 'id_supplier', 'autocomplete': 'off'}),
        label='Oil Marketing Company / Supplier'
    )
    tt_number = forms.CharField(
        max_length=50,
        required=False,
        widget=forms.TextInput(attrs={'class': 'forecourt-input', 'placeholder': 'e.g. UP 53 BT 9182', 'id': 'id_tt_number', 'autocomplete': 'off'}),
        label='Tank Truck (TT) Vehicle No.'
    )
    notes = forms.CharField(
        max_length=500,
        required=False,
        widget=forms.Textarea(attrs={'class': 'forecourt-input', 'rows': 2, 'placeholder': 'Optional tanker decanting notes (driver name, TT seal condition, dip/density notes)', 'id': 'id_notes'}),
        label='Decanting Notes'
    )

    # Petrol (MS) Section
    petrol_tank = forms.ModelChoiceField(
        queryset=Tank.objects.none(),
        required=False,
        widget=forms.Select(attrs={'class': 'forecourt-select fuel-select', 'id': 'id_petrol_tank'}),
        label='Petrol (MS) Storage Tank'
    )
    petrol_litres = forms.DecimalField(
        max_digits=16,
        decimal_places=3,
        min_value=Decimal('0.000'),
        required=False,
        widget=forms.NumberInput(attrs={'class': 'forecourt-input rate-num-input', 'step': '0.001', 'placeholder': '0.000', 'id': 'id_petrol_litres'}),
        label='Petrol (MS) Received (Litres)'
    )

    # Diesel (HSD) Section
    diesel_tank = forms.ModelChoiceField(
        queryset=Tank.objects.none(),
        required=False,
        widget=forms.Select(attrs={'class': 'forecourt-select fuel-select', 'id': 'id_diesel_tank'}),
        label='Diesel (HSD) Storage Tank'
    )
    diesel_litres = forms.DecimalField(
        max_digits=16,
        decimal_places=3,
        min_value=Decimal('0.000'),
        required=False,
        widget=forms.NumberInput(attrs={'class': 'forecourt-input rate-num-input', 'step': '0.001', 'placeholder': '0.000', 'id': 'id_diesel_litres'}),
        label='Diesel (HSD) Received (Litres)'
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from django.utils import timezone
        if not self.initial.get('date'):
            self.initial['date'] = timezone.localdate()
        if not self.initial.get('supplier'):
            self.initial['supplier'] = 'Hindustan Petroleum Corporation Ltd'

        p_tanks = Tank.objects.filter(fuel='PETROL').order_by('pk')
        self.fields['petrol_tank'].queryset = p_tanks
        if p_tanks.exists():
            self.fields['petrol_tank'].initial = p_tanks.first()

        d_tanks = Tank.objects.filter(fuel='DIESEL').order_by('pk')
        self.fields['diesel_tank'].queryset = d_tanks
        if d_tanks.exists():
            self.fields['diesel_tank'].initial = d_tanks.first()

    def clean(self):
        cleaned_data = super().clean()
        p_litres = cleaned_data.get('petrol_litres') or Decimal('0.000')
        d_litres = cleaned_data.get('diesel_litres') or Decimal('0.000')

        if p_litres <= Decimal('0.000') and d_litres <= Decimal('0.000'):
            raise forms.ValidationError('Please enter received litres for Petrol (MS), Diesel (HSD), or both.')

        if p_litres > Decimal('0.000') and not cleaned_data.get('petrol_tank'):
            self.add_error('petrol_tank', 'Please select a Petrol (MS) storage tank.')

        if d_litres > Decimal('0.000') and not cleaned_data.get('diesel_tank'):
            self.add_error('diesel_tank', 'Please select a Diesel (HSD) storage tank.')

        return cleaned_data

class TankDipForm(forms.ModelForm):
    class Meta:
        model = TankDip
        fields = ['tank','shift','physical_litres','notes']
        labels = {'physical_litres':'Physical dip stock (litres)'}
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['shift'].queryset = Shift.objects.filter(number=2).order_by('-date')

class FuelStockAdjustmentForm(forms.ModelForm):
    class Meta:
        model = FuelStockAdjustment
        fields = ['tank', 'date', 'kind', 'direction', 'litres', 'reason', 'reference']
        labels = {
            'tank': 'Storage tank',
            'date': 'Business date',
            'kind': 'Adjustment category',
            'direction': 'Stock effect',
            'litres': 'Adjustment volume (litres)',
            'reason': 'Technical justification (min 5 chars)',
            'reference': 'Reference / authority memo number',
        }
        widgets = {
            'date': forms.DateInput(attrs={'type': 'date'}),
            'litres': forms.NumberInput(attrs={'min': '0.001', 'step': '0.001'}),
            'reason': forms.Textarea(attrs={'rows': 3, 'placeholder': 'e.g., Temperature evaporation reconciliation, density calibration difference, or approved tank transfer.'}),
        }


def automatic_number_fields(form):
    for name in ['reference','voucher','number']:
        if name in form.fields:
            field=form.fields[name]
            field.required=False;field.disabled=True;field.initial=''
            field.help_text='Generated automatically when saved.'
            field.widget.attrs['placeholder']='Auto-generated on save'

CreditSaleForm.base_fields['vehicle_number']=forms.CharField(max_length=30,required=False,label='Vehicle number',
    widget=forms.TextInput(attrs={'class': 'forecourt-input', 'id': 'id_vehicle_number', 'placeholder': 'e.g. UP 53 AB 1234', 'autocomplete': 'off'}))
CreditSaleForm.base_fields['fuel_product']=forms.ChoiceField(choices=[('','Amount-only credit'),('PETROL','Petrol (MS)'),('DIESEL','Diesel (HSD)')],required=False,
    widget=forms.Select(attrs={'class': 'forecourt-select fuel-select', 'id': 'id_fuel_product'}))
CreditSaleForm.base_fields['quantity']=forms.DecimalField(max_digits=16,decimal_places=3,min_value=Decimal('0.001'),required=False,label='Fuel quantity (litres)',
    widget=forms.NumberInput(attrs={'step': '0.001', 'min': '0.001', 'class': 'forecourt-gauge-input quantity-input', 'id': 'id_quantity', 'placeholder': '0.000', 'autocomplete': 'off'}))
CreditSaleForm.base_fields['saved_rate']=forms.DecimalField(max_digits=12,decimal_places=3,min_value=Decimal('0.001'),required=False,label='Saved shift rate (Rs/L)',
    widget=forms.NumberInput(attrs={'step': '0.001', 'min': '0.001', 'class': 'forecourt-gauge-input rate-input', 'id': 'id_saved_rate', 'placeholder': '0.00', 'autocomplete': 'off', 'readonly': 'readonly'}))


# Keep old service callers/imports compatible while browser forms always use generated numbers.
def _with_automatic_numbers(cls):
    original=cls.__init__
    def init(self,*args,**kwargs):
        original(self,*args,**kwargs)
        automatic_number_fields(self)
    cls.__init__=init
for _form in [CreditSaleForm,DebtorPaymentForm,ExpenseForm,LubeSaleForm,FuelDeliveryForm]:
    _with_automatic_numbers(_form)


class ReadingCorrectionForm(forms.Form):
    closing_litres = forms.DecimalField(
        label='Corrected closing litres',
        max_digits=16, decimal_places=3, min_value=0,
        widget=forms.NumberInput(attrs={'step': '0.001', 'min': '0', 'class': 'meter-input'})
    )
    testing_litres = forms.DecimalField(
        label='Testing litres',
        max_digits=16, decimal_places=3, min_value=0, required=False, initial=Decimal('0.000'),
        widget=forms.NumberInput(attrs={'step': '0.001', 'min': '0', 'class': 'testing-input'})
    )
    closing_rupees = forms.DecimalField(
        label='Corrected closing rupees',
        max_digits=16, decimal_places=3, min_value=0, required=False,
        widget=forms.NumberInput(attrs={'step': '0.001', 'min': '0', 'class': 'rupee-input'})
    )
    is_rollover = forms.BooleanField(
        label='Dispenser metre rollover / reset',
        required=False,
        widget=forms.CheckboxInput(attrs={'class': 'rollover-check'})
    )
    meter_max_capacity = forms.DecimalField(
        label='Litre metre capacity',
        max_digits=16, decimal_places=3, min_value=100, required=False,
        widget=forms.NumberInput(attrs={'step': '1', 'min': '100', 'class': 'rollover-cap', 'placeholder': 'e.g. 100000'})
    )
    rollover_reason = forms.CharField(
        label='Rollover / reset reason',
        max_length=500, required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Explain rollover or technician repair'})
    )
    rupee_is_rollover = forms.BooleanField(
        label='Rupee metre rollover',
        required=False,
        widget=forms.CheckboxInput(attrs={'class': 'rupee-rollover-check'})
    )
    rupee_max_capacity = forms.DecimalField(
        label='Rupee metre capacity',
        max_digits=16, decimal_places=3, min_value=1000, required=False,
        widget=forms.NumberInput(attrs={'step': '1', 'min': '1000', 'class': 'rupee-rollover-cap', 'placeholder': 'e.g. 10000000'})
    )
    remarks = forms.CharField(
        label='Nozzle remarks',
        max_length=255, required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Operational notes'})
    )
    reason = forms.CharField(
        label='Supervisor authorization reason (Mandatory audit trail)',
        min_length=10, max_length=500, required=True,
        widget=forms.Textarea(attrs={'rows': 3, 'placeholder': 'Enter detailed reason for this correction (at least 10 characters)...', 'class': 'audit-reason'})
    )


class ShiftApprovalForm(forms.Form):
    supervisor_notes = forms.CharField(
        label='Supervisor remarks',
        max_length=500, required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Optional supervisor notes on this shift'})
    )
    exception_reason = forms.CharField(
        label='Exception override explanation',
        max_length=500, required=False,
        widget=forms.Textarea(attrs={'rows': 2, 'placeholder': 'Mandatory if approving with shortages, excess, or pending handovers (min 10 chars)...'})
    )

