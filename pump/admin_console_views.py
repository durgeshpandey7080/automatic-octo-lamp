from functools import wraps
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.contrib import messages
from django.db import transaction
from django.utils import timezone
from .models import (
    Handover, DebtorTransaction, Expense, DigitalCollection,
    Reading, Shift, AuditEvent, BusinessDayClose
)
from .admin_console_forms import (
    AdminHandoverForm, AdminDebtorTransactionForm, AdminExpenseForm,
    AdminDigitalCollectionForm, AdminReadingForm, AdminDeleteConfirmForm
)

def require_admin(view_func):
    """Restricts access strictly to Admin and Superadmin accounts."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('login')
        if not request.user.is_superuser:
            raise PermissionDenied("Only Administrator and Superadmin accounts have authority to perform this operation.")
        return view_func(request, *args, **kwargs)
    return _wrapped


def snapshot_model(obj, fields):
    """Captures a clean dictionary snapshot of model fields for audit trails."""
    data = {}
    for f in fields:
        val = getattr(obj, f, None)
        data[f] = str(val) if val is not None else None
    return data


@login_required
@require_admin
def admin_console(request):
    """Central Station Administration Control Room for Admin and Superadmin."""
    tab = request.GET.get('tab', 'handovers')
    q = (request.GET.get('q') or '').strip()

    handovers = Handover.objects.select_related('shift', 'salesperson', 'submitted_to', 'recorded_by').order_by('-pk')
    debtors = DebtorTransaction.objects.select_related('debtor', 'shift', 'salesperson', 'received_by').order_by('-pk')
    readings = Reading.objects.select_related('shift', 'nozzle__tank', 'salesperson').order_by('-pk')
    expenses = Expense.objects.select_related('shift', 'salesperson').order_by('-pk')
    collections = DigitalCollection.objects.select_related('shift', 'salesperson').order_by('-pk')
    audit_events = AuditEvent.objects.select_related('actor').order_by('-created_at')

    if q:
        handovers = handovers.filter(number__icontains=q) | handovers.filter(salesperson__name__icontains=q)
        debtors = debtors.filter(reference__icontains=q) | debtors.filter(debtor__name__icontains=q) | debtors.filter(vehicle_number__icontains=q)
        readings = readings.filter(salesperson__name__icontains=q) | readings.filter(shift__date__icontains=q)
        expenses = expenses.filter(voucher__icontains=q) | expenses.filter(description__icontains=q)
        collections = collections.filter(reference__icontains=q) | collections.filter(salesperson__name__icontains=q)
        audit_events = audit_events.filter(reason__icontains=q) | audit_events.filter(action__icontains=q)

    context = {
        'page_name': 'Admin Control Console',
        'tab': tab,
        'q': q,
        'handovers': list(handovers[:60]),
        'debtors': list(debtors[:60]),
        'readings': list(readings[:60]),
        'expenses': list(expenses[:60]),
        'collections': list(collections[:60]),
        'audit_events': list(audit_events[:60]),
        'counts': {
            'handovers': handovers.count(),
            'debtors': debtors.count(),
            'readings': readings.count(),
            'expenses': expenses.count(),
            'collections': collections.count(),
            'audit': audit_events.count(),
        }
    }
    return render(request, 'pump/admin_console.html', context)


# ==============================================================================
# 1. CASH HANDOVER ADMIN ACTIONS
# ==============================================================================

@login_required
@require_admin
@transaction.atomic
def admin_handover_edit(request, pk):
    handover = get_object_or_404(
        Handover.objects.select_related('shift', 'salesperson', 'submitted_to'),
        pk=pk
    )
    handover_fields = [
        'cash_received', 'card', 'drivetrack_plus', 'paytm_business',
        'phonepe_business', 'credit_sales', 'expenses', 'notes', 'submitted_to_id'
    ]
    before = snapshot_model(handover, handover_fields)

    form = AdminHandoverForm(request.POST or None, instance=handover)
    if request.method == 'POST' and form.is_valid():
        try:
            reason = form.cleaned_data['reason']
            updated_ho = form.save(commit=False)
            updated_ho.full_clean()
            updated_ho.save()

            after = snapshot_model(updated_ho, handover_fields)
            AuditEvent.objects.create(
                actor=request.user,
                model_name='pump.Handover',
                object_id=updated_ho.pk,
                action='ADMIN_EDIT_HANDOVER',
                reason=reason,
                before=before,
                after=after
            )
            messages.success(request, f"Handover #{updated_ho.number or updated_ho.pk} updated successfully by Admin. Audit trail recorded.")
            return redirect('handover_detail', shift_id=updated_ho.shift_id, person_id=updated_ho.salesperson_id)
        except ValidationError as exc:
            form.add_error(None, exc)

    return render(request, 'pump/admin_edit_form.html', {
        'page_name': 'Admin Edit Handover',
        'title': f'Admin Edit: Handover #{handover.number or handover.pk}',
        'subtitle': f'Shift {handover.shift} · Salesperson: {handover.salesperson.name}',
        'form': form,
        'item': handover,
        'item_type': 'Handover',
        'back_url': f'/handovers/{handover.shift_id}/{handover.salesperson_id}/'
    })


@login_required
@require_admin
@transaction.atomic
def admin_handover_delete(request, pk):
    handover = get_object_or_404(
        Handover.objects.select_related('shift', 'salesperson'),
        pk=pk
    )
    form = AdminDeleteConfirmForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        reason = form.cleaned_data['reason']
        before = {
            'number': handover.number,
            'shift': str(handover.shift),
            'salesperson': handover.salesperson.name,
            'expected_sales': str(handover.expected_sales),
            'cash_received': str(handover.cash_received),
            'expected_cash': str(handover.expected_cash),
        }
        shift_id = handover.shift_id
        person_name = handover.salesperson.name
        handover_num = handover.number or f'#{handover.pk}'

        AuditEvent.objects.create(
            actor=request.user,
            model_name='pump.Handover',
            object_id=handover.pk,
            action='ADMIN_DELETE_HANDOVER',
            reason=reason,
            before=before,
            after={'deleted': True}
        )
        handover.delete()
        messages.success(request, f"Handover {handover_num} for {person_name} deleted by Admin. Shift entry unlocked.")
        return redirect('handovers')

    return render(request, 'pump/admin_confirm_delete.html', {
        'page_name': 'Admin Delete Handover',
        'title': f'Confirm Deletion: Handover #{handover.number or handover.pk}',
        'item_title': f'Handover for {handover.salesperson.name} ({handover.shift})',
        'details': [
            ('Bill Number', handover.number or 'LEGACY'),
            ('Shift', str(handover.shift)),
            ('Salesperson', handover.salesperson.name),
            ('Net Sales', f'₹ {handover.expected_sales}'),
            ('Cash Received', f'₹ {handover.cash_received}'),
            ('Expected Cash', f'₹ {handover.expected_cash}'),
            ('Status', handover.status),
        ],
        'warning_message': 'Deleting this handover will unlock this salesperson\'s shift and permit re-entry of the handover receipt.',
        'form': form,
        'back_url': f'/handovers/{handover.shift_id}/{handover.salesperson_id}/'
    })


# ==============================================================================
# 2. DEBTOR / CREDIT TRANSACTION ADMIN ACTIONS
# ==============================================================================

@login_required
@require_admin
@transaction.atomic
def admin_debtor_transaction_edit(request, pk):
    tx = get_object_or_404(DebtorTransaction.objects.select_related('debtor', 'shift', 'salesperson'), pk=pk)
    tx_fields = ['debtor_id', 'amount', 'quantity', 'saved_rate', 'vehicle_number', 'reference', 'payment_method', 'notes']
    before = snapshot_model(tx, tx_fields)

    form = AdminDebtorTransactionForm(request.POST or None, instance=tx)
    if request.method == 'POST' and form.is_valid():
        try:
            reason = form.cleaned_data['reason']
            updated_tx = form.save(commit=False)
            updated_tx.full_clean()
            updated_tx.save()

            after = snapshot_model(updated_tx, tx_fields)
            AuditEvent.objects.create(
                actor=request.user,
                model_name='pump.DebtorTransaction',
                object_id=updated_tx.pk,
                action='ADMIN_EDIT_DEBTOR_TRANSACTION',
                reason=reason,
                before=before,
                after=after
            )
            messages.success(request, f"Debtor transaction {updated_tx.reference} updated successfully by Admin.")
            return redirect('debtor_detail', debtor_id=updated_tx.debtor_id)
        except ValidationError as exc:
            form.add_error(None, exc)

    return render(request, 'pump/admin_edit_form.html', {
        'page_name': 'Admin Edit Debtor Transaction',
        'title': f'Admin Edit: {tx.get_kind_display()} ({tx.reference})',
        'subtitle': f'Customer: {tx.debtor.name} · Date: {tx.date}',
        'form': form,
        'item': tx,
        'item_type': 'Debtor Transaction',
        'back_url': f'/debtors/{tx.debtor_id}/'
    })


@login_required
@require_admin
@transaction.atomic
def admin_debtor_transaction_delete(request, pk):
    tx = get_object_or_404(DebtorTransaction.objects.select_related('debtor', 'shift'), pk=pk)
    form = AdminDeleteConfirmForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        reason = form.cleaned_data['reason']
        before = {
            'reference': tx.reference,
            'debtor': tx.debtor.name,
            'kind': tx.kind,
            'amount': str(tx.amount),
            'quantity': str(tx.quantity) if tx.quantity else None,
            'date': str(tx.date),
        }
        debtor_id = tx.debtor_id
        ref = tx.reference

        AuditEvent.objects.create(
            actor=request.user,
            model_name='pump.DebtorTransaction',
            object_id=tx.pk,
            action='ADMIN_DELETE_DEBTOR_TRANSACTION',
            reason=reason,
            before=before,
            after={'deleted': True}
        )
        tx.delete()
        messages.success(request, f"Transaction {ref} deleted. Customer balance recalculated automatically.")
        return redirect('debtor_detail', debtor_id=debtor_id)

    return render(request, 'pump/admin_confirm_delete.html', {
        'page_name': 'Admin Delete Debtor Transaction',
        'title': f'Confirm Deletion: {tx.get_kind_display()} ({tx.reference})',
        'item_title': f'{tx.debtor.name} - ₹ {tx.amount}',
        'details': [
            ('Customer', tx.debtor.name),
            ('Kind', tx.get_kind_display()),
            ('Reference', tx.reference),
            ('Amount', f'₹ {tx.amount}'),
            ('Litres', f'{tx.quantity} L' if tx.quantity else '-'),
            ('Date', str(tx.date)),
        ],
        'warning_message': 'Deleting this entry will automatically update the customer outstanding balance.',
        'form': form,
        'back_url': f'/debtors/{tx.debtor_id}/'
    })


# ==============================================================================
# 3. EXPENSES ADMIN ACTIONS
# ==============================================================================

@login_required
@require_admin
@transaction.atomic
def admin_expense_edit(request, pk):
    expense = get_object_or_404(Expense.objects.select_related('shift', 'salesperson'), pk=pk)
    exp_fields = ['voucher', 'amount', 'category', 'description', 'source', 'salesperson_id', 'status']
    before = snapshot_model(expense, exp_fields)

    form = AdminExpenseForm(request.POST or None, instance=expense)
    if request.method == 'POST' and form.is_valid():
        try:
            reason = form.cleaned_data['reason']
            updated_exp = form.save(commit=False)
            updated_exp.full_clean()
            updated_exp.save()

            after = snapshot_model(updated_exp, exp_fields)
            AuditEvent.objects.create(
                actor=request.user,
                model_name='pump.Expense',
                object_id=updated_exp.pk,
                action='ADMIN_EDIT_EXPENSE',
                reason=reason,
                before=before,
                after=after
            )
            messages.success(request, f"Expense voucher {updated_exp.voucher} updated successfully by Admin.")
            return redirect('expenses')
        except ValidationError as exc:
            form.add_error(None, exc)

    return render(request, 'pump/admin_edit_form.html', {
        'page_name': 'Admin Edit Expense',
        'title': f'Admin Edit: Expense Voucher {expense.voucher}',
        'subtitle': f'Category: {expense.get_category_display()} · Amount: ₹ {expense.amount}',
        'form': form,
        'item': expense,
        'item_type': 'Expense',
        'back_url': '/expenses/'
    })


@login_required
@require_admin
@transaction.atomic
def admin_expense_delete(request, pk):
    expense = get_object_or_404(Expense, pk=pk)
    form = AdminDeleteConfirmForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        reason = form.cleaned_data['reason']
        before = {
            'voucher': expense.voucher,
            'amount': str(expense.amount),
            'category': expense.category,
            'source': expense.source,
            'description': expense.description,
        }
        voucher = expense.voucher
        AuditEvent.objects.create(
            actor=request.user,
            model_name='pump.Expense',
            object_id=expense.pk,
            action='ADMIN_DELETE_EXPENSE',
            reason=reason,
            before=before,
            after={'deleted': True}
        )
        expense.delete()
        messages.success(request, f"Expense voucher {voucher} deleted by Admin.")
        return redirect('expenses')

    return render(request, 'pump/admin_confirm_delete.html', {
        'page_name': 'Admin Delete Expense',
        'title': f'Confirm Deletion: Expense Voucher {expense.voucher}',
        'item_title': f'{expense.description} - ₹ {expense.amount}',
        'details': [
            ('Voucher', expense.voucher),
            ('Category', expense.get_category_display()),
            ('Amount', f'₹ {expense.amount}'),
            ('Source', expense.get_source_display()),
            ('Description', expense.description),
        ],
        'warning_message': 'Deleting this expense will adjust station expense totals accordingly.',
        'form': form,
        'back_url': '/expenses/'
    })


# ==============================================================================
# 4. DIGITAL COLLECTION ADMIN ACTIONS
# ==============================================================================

@login_required
@require_admin
@transaction.atomic
def admin_digital_collection_edit(request, pk):
    dc = get_object_or_404(DigitalCollection.objects.select_related('shift', 'salesperson'), pk=pk)
    dc_fields = ['method', 'amount', 'reference', 'terminal', 'salesperson_id', 'voided']
    before = snapshot_model(dc, dc_fields)

    form = AdminDigitalCollectionForm(request.POST or None, instance=dc)
    if request.method == 'POST' and form.is_valid():
        try:
            reason = form.cleaned_data['reason']
            updated_dc = form.save(commit=False)
            updated_dc.full_clean()
            updated_dc.save()

            after = snapshot_model(updated_dc, dc_fields)
            AuditEvent.objects.create(
                actor=request.user,
                model_name='pump.DigitalCollection',
                object_id=updated_dc.pk,
                action='ADMIN_EDIT_DIGITAL_COLLECTION',
                reason=reason,
                before=before,
                after=after
            )
            messages.success(request, f"Digital collection {updated_dc.reference} updated successfully by Admin.")
            return redirect('admin_console')
        except ValidationError as exc:
            form.add_error(None, exc)

    return render(request, 'pump/admin_edit_form.html', {
        'page_name': 'Admin Edit Digital Collection',
        'title': f'Admin Edit: Digital Collection ({dc.reference})',
        'subtitle': f'Method: {dc.get_method_display()} · Amount: ₹ {dc.amount}',
        'form': form,
        'item': dc,
        'item_type': 'Digital Collection',
        'back_url': '/admin-console/?tab=collections'
    })


@login_required
@require_admin
@transaction.atomic
def admin_digital_collection_delete(request, pk):
    dc = get_object_or_404(DigitalCollection, pk=pk)
    form = AdminDeleteConfirmForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        reason = form.cleaned_data['reason']
        before = {
            'reference': dc.reference,
            'method': dc.method,
            'amount': str(dc.amount),
            'terminal': dc.terminal,
        }
        ref = dc.reference
        AuditEvent.objects.create(
            actor=request.user,
            model_name='pump.DigitalCollection',
            object_id=dc.pk,
            action='ADMIN_DELETE_DIGITAL_COLLECTION',
            reason=reason,
            before=before,
            after={'deleted': True}
        )
        dc.delete()
        messages.success(request, f"Digital collection {ref} deleted by Admin.")
        return redirect('/admin-console/?tab=collections')

    return render(request, 'pump/admin_confirm_delete.html', {
        'page_name': 'Admin Delete Digital Collection',
        'title': f'Confirm Deletion: Digital Collection {dc.reference}',
        'item_title': f'{dc.get_method_display()} - ₹ {dc.amount}',
        'details': [
            ('Reference', dc.reference),
            ('Method', dc.get_method_display()),
            ('Amount', f'₹ {dc.amount}'),
            ('Terminal', dc.terminal or '-'),
        ],
        'warning_message': 'Deleting this digital transaction removes it from shift collections.',
        'form': form,
        'back_url': '/admin-console/?tab=collections'
    })


# ==============================================================================
# 5. NOZZLE METER READING ADMIN EDIT
# ==============================================================================

@login_required
@require_admin
@transaction.atomic
def admin_reading_edit(request, pk):
    reading = get_object_or_404(
        Reading.objects.select_related('shift', 'nozzle__tank', 'salesperson'),
        pk=pk
    )
    r_fields = ['opening_litres', 'closing_litres', 'testing_litres', 'unit_price', 'salesperson_id', 'remarks']
    before = snapshot_model(reading, r_fields)

    form = AdminReadingForm(request.POST or None, instance=reading)
    if request.method == 'POST' and form.is_valid():
        try:
            reason = form.cleaned_data['reason']
            updated_reading = form.save(commit=False)
            updated_reading.full_clean()
            updated_reading.save()

            after = snapshot_model(updated_reading, r_fields)
            AuditEvent.objects.create(
                actor=request.user,
                model_name='pump.Reading',
                object_id=updated_reading.pk,
                action='ADMIN_EDIT_READING',
                reason=reason,
                before=before,
                after=after
            )
            messages.success(request, f"Nozzle {updated_reading.nozzle.number} reading updated successfully by Admin.")
            return redirect('shift_reconcile', shift_id=updated_reading.shift_id)
        except ValidationError as exc:
            form.add_error(None, exc)

    return render(request, 'pump/admin_edit_form.html', {
        'page_name': 'Admin Edit Meter Reading',
        'title': f'Admin Edit: Nozzle {reading.nozzle.number} Meter Reading',
        'subtitle': f'Shift {reading.shift} · Tank: {reading.nozzle.tank.name} ({reading.nozzle.tank.get_fuel_display()})',
        'form': form,
        'item': reading,
        'item_type': 'Meter Reading',
        'back_url': f'/shifts/{reading.shift_id}/reconcile/'
    })
