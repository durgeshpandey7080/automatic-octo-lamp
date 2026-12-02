from decimal import Decimal
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import transaction
from django.utils import timezone

from .models import (
    Shift, Reading, Handover, OtherIncome, ShiftDiscount, LubeSale,
    AuditEvent, BusinessDayClose
)
from .access import can_manage

ZERO = Decimal('0.00')
ZERO_LITRE = Decimal('0.000')


def shift_reconciliation_summary(shift):
    """
    Computes automatic reconciliation between recorded nozzle sales, lube sales,
    other incomes, discounts, and physical payment collections for a shift.
    """
    readings = list(shift.readings.select_related('nozzle__tank', 'salesperson').order_by('nozzle__number'))
    handovers = list(shift.handovers.select_related('salesperson', 'submitted_to'))
    discounts = list(shift.discounts.filter(voided=False).select_related('salesperson', 'recorded_by'))
    lube_sales = list(shift.lube_sales.select_related('product', 'salesperson'))
    other_incomes = list(OtherIncome.objects.filter(shift=shift, voided=False))

    total_litres = sum((r.litres_sold for r in readings), ZERO_LITRE)
    petrol_litres = sum((r.litres_sold for r in readings if r.nozzle.tank.fuel == 'PETROL'), ZERO_LITRE)
    diesel_litres = sum((r.litres_sold for r in readings if r.nozzle.tank.fuel == 'DIESEL'), ZERO_LITRE)
    total_testing = sum((r.testing_litres for r in readings), ZERO_LITRE)

    petrol_sales = sum((r.expected_amount for r in readings if r.nozzle.tank.fuel == 'PETROL' and r.expected_amount is not None), ZERO)
    diesel_sales = sum((r.expected_amount for r in readings if r.nozzle.tank.fuel == 'DIESEL' and r.expected_amount is not None), ZERO)
    fuel_sales_total = petrol_sales + diesel_sales

    rupee_meter_total = sum((r.rupees_sold for r in readings if r.rupees_sold is not None), ZERO)
    has_rupee_meters = any(r.rupees_sold is not None for r in readings)
    meter_discrepancies = [
        {'nozzle': r.nozzle.number, 'diff': r.meter_difference}
        for r in readings if r.meter_difference is not None and abs(r.meter_difference) > Decimal('1.00')
    ]

    lube_total = sum((s.amount for s in lube_sales), ZERO)
    income_total = sum((i.amount for i in other_incomes), ZERO)
    discount_total = sum((d.amount for d in discounts), ZERO)

    gross_sales = fuel_sales_total + lube_total + income_total
    net_sales = gross_sales - discount_total

    # Salesperson assignments vs submitted handovers
    assigned_salespeople = {r.salesperson for r in readings if r.salesperson} | {s.salesperson for s in lube_sales if s.salesperson}
    submitted_salespeople = {h.salesperson for h in handovers}
    pending_salespeople = assigned_salespeople - submitted_salespeople

    # Handover collections
    cash_collected = sum((h.cash_received for h in handovers), ZERO)
    card_collected = sum((h.card for h in handovers), ZERO)
    upi_collected = sum((h.total_upi for h in handovers), ZERO)
    drivetrack_collected = sum((getattr(h, 'drivetrack_plus', ZERO) for h in handovers), ZERO)
    credit_sales = sum((h.credit_sales for h in handovers), ZERO)
    expenses_total = sum((h.expenses for h in handovers), ZERO)
    expected_cash = sum((h.expected_cash for h in handovers), ZERO)
    cash_variance = cash_collected - expected_cash

    total_shortages = sum((-h.variance for h in handovers if h.variance < 0), ZERO)
    total_excess = sum((h.variance for h in handovers if h.variance > 0), ZERO)

    # Missing / unpriced items
    unassigned_nozzles = [r.nozzle.number for r in readings if not r.salesperson]
    unpriced_nozzles = [r.nozzle.number for r in readings if r.unit_price is None]

    # Issues list
    issues = []
    if len(readings) < 8:
        issues.append(f"Only {len(readings)} of 8 nozzle readings are recorded.")
    if unassigned_nozzles:
        issues.append(f"Unassigned operators on nozzles: {', '.join(map(str, unassigned_nozzles))}.")
    if unpriced_nozzles:
        issues.append(f"Missing fuel unit price on nozzles: {', '.join(map(str, unpriced_nozzles))}.")
    if pending_salespeople:
        names = ', '.join(str(p) for p in pending_salespeople)
        issues.append(f"Pending handovers for: {names}.")
    if total_shortages > 0:
        issues.append(f"Cash shortage of ₹{total_shortages:.2f} recorded on handovers.")
    if total_excess > 0:
        issues.append(f"Cash excess of ₹{total_excess:.2f} recorded on handovers.")
    if meter_discrepancies:
        disc_text = ', '.join([f"Nozzle {d['nozzle']} (₹{d['diff']:.2f})" for d in meter_discrepancies])
        issues.append(f"Meter counter discrepancies: {disc_text}.")

    # Check if shift has supervisor approval logged in AuditEvent
    approval_event = AuditEvent.objects.filter(
        model_name='pump.Shift',
        object_id=shift.pk,
        action='APPROVE_SHIFT'
    ).order_by('-created_at').first()

    return {
        'shift': shift,
        'readings': readings,
        'handovers': handovers,
        'discounts': discounts,
        'lube_sales': lube_sales,
        'other_incomes': other_incomes,
        'total_litres': total_litres,
        'petrol_litres': petrol_litres,
        'diesel_litres': diesel_litres,
        'total_testing': total_testing,
        'petrol_sales': petrol_sales,
        'diesel_sales': diesel_sales,
        'fuel_sales_total': fuel_sales_total,
        'rupee_meter_total': rupee_meter_total,
        'has_rupee_meters': has_rupee_meters,
        'lube_total': lube_total,
        'income_total': income_total,
        'discount_total': discount_total,
        'gross_sales': gross_sales,
        'net_sales': net_sales,
        'cash_collected': cash_collected,
        'card_collected': card_collected,
        'upi_collected': upi_collected,
        'drivetrack_collected': drivetrack_collected,
        'credit_sales': credit_sales,
        'expenses_total': expenses_total,
        'expected_cash': expected_cash,
        'cash_variance': cash_variance,
        'total_shortages': total_shortages,
        'total_excess': total_excess,
        'pending_salespeople': list(pending_salespeople),
        'issues': issues,
        'is_reconciled': len(issues) == 0,
        'approval_event': approval_event,
        'is_approved': approval_event is not None,
    }


@transaction.atomic
def approve_shift(shift, user, supervisor_notes='', exception_reason=''):
    """
    Approves and locks shift reconciliation. If exceptions exist (shortages/excess/pending),
    a supervisor exception reason of at least 10 characters is mandatory.
    """
    if not can_manage(user):
        raise PermissionDenied("Only supervisors, managers, or owners can approve shift reconciliation.")

    # Check if date is closed
    closed = BusinessDayClose.objects.filter(date=shift.date, status='CLOSED').first()
    if closed:
        raise ValidationError("This shift's business date is already closed and locked.")

    summary = shift_reconciliation_summary(shift)
    issues = summary['issues']

    if issues:
        if not exception_reason or len(exception_reason.strip()) < 10:
            raise ValidationError(
                "This shift contains unresolved reconciliation exceptions. "
                "A documented supervisor exception reason of at least 10 characters is required to approve."
            )

    reason = (exception_reason.strip() if issues else supervisor_notes.strip()) or 'Shift reconciled and balanced.'

    # Log to AuditEvent
    event = AuditEvent.objects.create(
        actor=user,
        model_name='pump.Shift',
        object_id=shift.pk,
        action='APPROVE_SHIFT',
        reason=reason,
        before={'status': 'UNAPPROVED', 'issues': issues},
        after={
            'status': 'APPROVED',
            'net_sales': str(summary['net_sales']),
            'cash_variance': str(summary['cash_variance']),
            'approved_at': timezone.now().isoformat(),
            'approved_by': user.username
        }
    )
    return event


@transaction.atomic
def correct_reading(reading, cleaned_data, user, reason):
    """
    Applies an authorized meter reading correction with full before/after audit trail.
    Ensures that historical financial records cannot be silently modified.
    """
    if not can_manage(user):
        raise PermissionDenied("Only supervisors, managers, or owners can perform authorized meter corrections.")

    reason = (reason or '').strip()
    if len(reason) < 10:
        raise ValidationError("A detailed authorization reason of at least 10 characters is required for audit logging.")

    # Prevent modification if the business date is closed
    closed = BusinessDayClose.objects.filter(date=reading.shift.date, status='CLOSED').first()
    if closed:
        raise ValidationError("This business date is closed and locked by date-lock security. Reopen the date before making corrections.")

    # Snapshot before state
    before = {
        'opening_litres': str(reading.opening_litres),
        'closing_litres': str(reading.closing_litres),
        'testing_litres': str(reading.testing_litres),
        'opening_rupees': str(reading.opening_rupees) if reading.opening_rupees is not None else None,
        'closing_rupees': str(reading.closing_rupees) if reading.closing_rupees is not None else None,
        'is_rollover': reading.is_rollover,
        'meter_max_capacity': str(reading.meter_max_capacity) if reading.meter_max_capacity is not None else None,
        'rollover_reason': reading.rollover_reason,
        'rupee_is_rollover': reading.rupee_is_rollover,
        'rupee_max_capacity': str(reading.rupee_max_capacity) if reading.rupee_max_capacity is not None else None,
        'remarks': reading.remarks,
        'litres_sold': str(reading.litres_sold),
        'expected_amount': str(reading.expected_amount) if reading.expected_amount is not None else None,
    }

    # Apply updates
    if 'closing_litres' in cleaned_data and cleaned_data['closing_litres'] is not None:
        reading.closing_litres = cleaned_data['closing_litres']
    if 'testing_litres' in cleaned_data and cleaned_data['testing_litres'] is not None:
        reading.testing_litres = cleaned_data['testing_litres']
    if 'closing_rupees' in cleaned_data:
        reading.closing_rupees = cleaned_data['closing_rupees']
    if 'is_rollover' in cleaned_data:
        reading.is_rollover = cleaned_data['is_rollover']
    if 'meter_max_capacity' in cleaned_data:
        reading.meter_max_capacity = cleaned_data['meter_max_capacity']
    if 'rollover_reason' in cleaned_data:
        reading.rollover_reason = cleaned_data['rollover_reason'] or ''
    if 'rupee_is_rollover' in cleaned_data:
        reading.rupee_is_rollover = cleaned_data['rupee_is_rollover']
    if 'rupee_max_capacity' in cleaned_data:
        reading.rupee_max_capacity = cleaned_data['rupee_max_capacity']
    if 'remarks' in cleaned_data:
        reading.remarks = cleaned_data['remarks'] or ''

    # Validate model constraints and business rules
    reading.full_clean()
    reading.save()

    # Snapshot after state
    after = {
        'opening_litres': str(reading.opening_litres),
        'closing_litres': str(reading.closing_litres),
        'testing_litres': str(reading.testing_litres),
        'opening_rupees': str(reading.opening_rupees) if reading.opening_rupees is not None else None,
        'closing_rupees': str(reading.closing_rupees) if reading.closing_rupees is not None else None,
        'is_rollover': reading.is_rollover,
        'meter_max_capacity': str(reading.meter_max_capacity) if reading.meter_max_capacity is not None else None,
        'rollover_reason': reading.rollover_reason,
        'rupee_is_rollover': reading.rupee_is_rollover,
        'rupee_max_capacity': str(reading.rupee_max_capacity) if reading.rupee_max_capacity is not None else None,
        'remarks': reading.remarks,
        'litres_sold': str(reading.litres_sold),
        'expected_amount': str(reading.expected_amount) if reading.expected_amount is not None else None,
    }

    # Record AuditEvent
    event = AuditEvent.objects.create(
        actor=user,
        model_name='pump.Reading',
        object_id=reading.pk,
        action='CORRECT_READING',
        reason=reason,
        before=before,
        after=after
    )
    return reading, event
