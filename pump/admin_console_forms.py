from decimal import Decimal
from django import forms
from django.core.exceptions import ValidationError
from .models import Handover, DebtorTransaction, Expense, DigitalCollection, Reading, ManagerProfile, Salesperson, Debtor

class ReasonMixin(forms.Form):
    reason = forms.CharField(
        label='Reason for Admin Action (Mandatory Audit Trail)',
        widget=forms.Textarea(attrs={
            'rows': 2,
            'placeholder': 'State the exact operational reason for this correction/action...',
            'class': 'form-input',
            'required': True
        }),
        help_text='This explanation is permanently logged in the station audit trail.'
    )

    def clean_reason(self):
        val = (self.cleaned_data.get('reason') or '').strip()
        if len(val) < 5:
            raise ValidationError('Please provide a meaningful reason of at least 5 characters for the audit log.')
        return val


class AdminHandoverForm(forms.ModelForm, ReasonMixin):
    submitted_to = forms.ModelChoiceField(
        queryset=ManagerProfile.objects.filter(active=True),
        label='Cash submitted to',
        empty_label='Choose the receiving manager'
    )
    drivetrack_plus = forms.DecimalField(
        required=False, initial=Decimal('0.00'), min_value=Decimal('0.00'),
        label='Drive Track Plus (₹)',
        widget=forms.NumberInput(attrs={'step': '0.01', 'min': '0'})
    )

    class Meta:
        model = Handover
        fields = [
            'submitted_to', 'cash_received', 'card', 'drivetrack_plus',
            'paytm_business', 'phonepe_business', 'credit_sales', 'expenses', 'notes'
        ]
        labels = {
            'cash_received': 'Cash submitted (₹)',
            'card': 'Card collections (₹)',
            'drivetrack_plus': 'Drive Track Plus (₹)',
            'paytm_business': 'Paytm for Business (₹)',
            'phonepe_business': 'PhonePe Business (₹)',
            'credit_sales': 'Debtor / credit sales (₹)',
            'expenses': 'Expenses (₹)',
            'notes': 'References and explanation'
        }
        widgets = {
            name: forms.NumberInput(attrs={'step': '0.01', 'min': '0'})
            for name in ['cash_received', 'card', 'drivetrack_plus', 'paytm_business', 'phonepe_business', 'credit_sales', 'expenses']
        }
        widgets['notes'] = forms.Textarea(attrs={'rows': 2, 'maxlength': 1000})


class AdminDebtorTransactionForm(forms.ModelForm, ReasonMixin):
    class Meta:
        model = DebtorTransaction
        fields = [
            'debtor', 'kind', 'amount', 'quantity', 'saved_rate',
            'vehicle_number', 'reference', 'payment_method', 'received_by', 'notes'
        ]
        widgets = {
            'amount': forms.NumberInput(attrs={'step': '0.01', 'min': '0.01'}),
            'quantity': forms.NumberInput(attrs={'step': '0.001', 'min': '0.001'}),
            'saved_rate': forms.NumberInput(attrs={'step': '0.001', 'min': '0.001'}),
            'notes': forms.Textarea(attrs={'rows': 2, 'maxlength': 1000}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            if self.instance.kind == 'SALE':
                self.fields['payment_method'].widget = forms.HiddenInput()
                self.fields['payment_method'].required = False
                self.fields['received_by'].widget = forms.HiddenInput()
                self.fields['received_by'].required = False
            elif self.instance.kind == 'PAYMENT':
                self.fields['quantity'].widget = forms.HiddenInput()
                self.fields['quantity'].required = False
                self.fields['saved_rate'].widget = forms.HiddenInput()
                self.fields['saved_rate'].required = False
                self.fields['vehicle_number'].widget = forms.HiddenInput()
                self.fields['vehicle_number'].required = False


class AdminExpenseForm(forms.ModelForm, ReasonMixin):
    class Meta:
        model = Expense
        fields = ['voucher', 'amount', 'category', 'description', 'source', 'salesperson', 'payment_method', 'status']
        widgets = {
            'amount': forms.NumberInput(attrs={'step': '0.01', 'min': '0.01'}),
            'description': forms.Textarea(attrs={'rows': 2, 'maxlength': 200}),
        }


class AdminDigitalCollectionForm(forms.ModelForm, ReasonMixin):
    class Meta:
        model = DigitalCollection
        fields = ['method', 'amount', 'reference', 'terminal', 'salesperson', 'voided']
        widgets = {
            'amount': forms.NumberInput(attrs={'step': '0.01', 'min': '0.01'}),
        }


class AdminReadingForm(forms.ModelForm, ReasonMixin):
    class Meta:
        model = Reading
        fields = ['salesperson', 'opening_litres', 'closing_litres', 'testing_litres', 'unit_price', 'remarks']
        widgets = {
            'opening_litres': forms.NumberInput(attrs={'step': '0.001', 'min': '0'}),
            'closing_litres': forms.NumberInput(attrs={'step': '0.001', 'min': '0'}),
            'testing_litres': forms.NumberInput(attrs={'step': '0.001', 'min': '0'}),
            'unit_price': forms.NumberInput(attrs={'step': '0.01', 'min': '0.01'}),
            'remarks': forms.Textarea(attrs={'rows': 2, 'maxlength': 200}),
        }


class AdminDeleteConfirmForm(ReasonMixin):
    pass
