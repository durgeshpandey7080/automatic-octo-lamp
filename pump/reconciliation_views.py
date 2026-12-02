from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError, PermissionDenied
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse

from .models import Shift, Reading, AuditEvent, BusinessDayClose
from .access import can_manage
from .forms import ReadingCorrectionForm, ShiftApprovalForm
from .reconciliation import shift_reconciliation_summary, approve_shift, correct_reading


@login_required
def shift_reconcile(request, shift_id):
    """
    Automatic reconciliation screen between recorded meter sales and payment collections.
    Provides validation indicators and supervisor-approved exception sign-off.
    """
    shift = get_object_or_404(Shift.objects.prefetch_related('readings__nozzle__tank', 'readings__salesperson'), pk=shift_id)
    summary = shift_reconciliation_summary(shift)
    is_closed = BusinessDayClose.objects.filter(date=shift.date, status='CLOSED').exists()

    approval_form = ShiftApprovalForm(request.POST or None)

    if request.method == 'POST' and 'approve_shift' in request.POST:
        if not can_manage(request.user):
            raise PermissionDenied("Only supervisors, managers, or owners can approve shifts.")
        if is_closed:
            messages.error(request, "This business date is closed and locked. Reopen the date first.")
            return redirect('shift_reconcile', shift_id=shift.pk)

        if approval_form.is_valid():
            try:
                approve_shift(
                    shift,
                    request.user,
                    supervisor_notes=approval_form.cleaned_data.get('supervisor_notes', ''),
                    exception_reason=approval_form.cleaned_data.get('exception_reason', '')
                )
            except ValidationError as exc:
                messages.error(request, '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc))
            else:
                messages.success(request, f"Shift {shift.number} ({shift.date}) reconciliation has been approved and logged.")
                return redirect('shift_reconcile', shift_id=shift.pk)

    # Shift audit events
    audit_events = list(AuditEvent.objects.filter(
        model_name='pump.Shift',
        object_id=shift.pk
    ).order_by('-created_at')[:20])

    reading_audits = list(AuditEvent.objects.filter(
        model_name='pump.Reading',
        object_id__in=[r.pk for r in summary['readings']]
    ).order_by('-created_at')[:20])

    return render(request, 'pump/shift_reconcile.html', {
        'shift': shift,
        'summary': summary,
        'approval_form': approval_form,
        'is_closed': is_closed,
        'can_manage': can_manage(request.user),
        'audit_events': audit_events,
        'reading_audits': reading_audits,
        'page_name': f"Shift {shift.number} Reconciliation",
    })


@login_required
def reading_correct(request, reading_id):
    """
    Authorized correction workflow for a nozzle meter reading.
    Guarantees that historical readings are never silently altered without an audit trail.
    """
    reading = get_object_or_404(
        Reading.objects.select_related('shift', 'nozzle__tank', 'salesperson'),
        pk=reading_id
    )

    if not can_manage(request.user):
        raise PermissionDenied("Only managers and supervisors can perform authorized meter corrections.")

    is_closed = BusinessDayClose.objects.filter(date=reading.shift.date, status='CLOSED').exists()
    if is_closed:
        messages.error(request, "This business date is closed and locked. Reopen the date before making corrections.")
        return redirect('shift_reconcile', shift_id=reading.shift_id)

    initial_data = {
        'closing_litres': reading.closing_litres,
        'testing_litres': reading.testing_litres,
        'closing_rupees': reading.closing_rupees,
        'is_rollover': reading.is_rollover,
        'meter_max_capacity': reading.meter_max_capacity,
        'rollover_reason': reading.rollover_reason,
        'rupee_is_rollover': reading.rupee_is_rollover,
        'rupee_max_capacity': reading.rupee_max_capacity,
        'remarks': reading.remarks,
    }

    form = ReadingCorrectionForm(request.POST or None, initial=initial_data)

    if request.method == 'POST' and form.is_valid():
        try:
            correct_reading(
                reading,
                form.cleaned_data,
                request.user,
                reason=form.cleaned_data['reason']
            )
        except ValidationError as exc:
            form.add_error(None, '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc))
        else:
            messages.success(
                request,
                f"Nozzle {reading.nozzle.number} reading corrected successfully. Audit log entry recorded."
            )
            return redirect('shift_reconcile', shift_id=reading.shift_id)

    # Fetch audit trail for this specific reading
    audit_history = list(AuditEvent.objects.filter(
        model_name='pump.Reading',
        object_id=reading.pk
    ).order_by('-created_at'))

    return render(request, 'pump/reading_correct.html', {
        'reading': reading,
        'shift': reading.shift,
        'form': form,
        'audit_history': audit_history,
        'page_name': f"Correct Nozzle {reading.nozzle.number} Reading",
    })
