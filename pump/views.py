import datetime
from decimal import Decimal, InvalidOperation
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render, get_object_or_404
from django.db.models import Sum, Count
from django.utils import timezone
from .forms import (ShiftForm, ReadingFormSet, get_reading_formset, HandoverShiftForm, HandoverForm, ManagerProfileForm,
    DebtorForm, DebtorProfileForm, CreditSaleForm, DebtorPaymentForm, ExpenseForm, LubeProductForm, LubeSaleForm)
from .models import (Nozzle, Shift, Reading, DailyFuelPrice, Salesperson, ManagerProfile, Handover,
    Debtor, DebtorTransaction, Expense, LubeProduct, LubeSale)
from .services import (latest_shift, next_slot, save_shift, get_effective_fuel_prices, staff_shift_sales, save_handover,
    handover_adjustments, create_debtor, save_credit_sale, save_debtor_payment, save_expense, save_lube_sale)

@login_required
def entry(request):
    nozzles = list(Nozzle.objects.select_related('tank').order_by('number'))
    nozzle_count = len(nozzles)
    for n in nozzles:
        if nozzle_count == 4:
            n.du_label = 'DU-1' if n.number <= 2 else 'DU-2'
            n.du_unit_name = 'Dispensing Unit 1' if n.number <= 2 else 'Dispensing Unit 2'
        else:
            n.du_label = 'DU-1' if n.number <= 4 else 'DU-2'
            n.du_unit_name = 'Dispensing Unit 1' if n.number <= 4 else 'Dispensing Unit 2'
    previous = latest_shift()
    old = {r.nozzle_id: r for r in previous.readings.all()} if previous else {}
    initial = []
    for nozzle in nozzles:
        row = old.get(nozzle.pk)
        data = {}
        if row:
            data['opening_litres'] = row.closing_litres
            if row.closing_rupees is not None:
                data['opening_rupees'] = row.closing_rupees
        initial.append(data)
    date, number = next_slot(previous) if previous else (timezone.localdate(), 1)
    from .models import Duty
    open_duty = Duty.objects.filter(closed_shift=None, cancelled=False).first()
    if open_duty:
        date, number = open_duty.date, open_duty.number
        assignments = {a.nozzle_id: a for a in open_duty.assignments.all()}
        initial = []
        for n in nozzles:
            if n.pk in assignments:
                asg = assignments[n.pk]
                item = {'opening_litres': asg.opening_litres, 'salesperson': asg.salesperson_id}
                if asg.opening_rupees is not None:
                    item['opening_rupees'] = asg.opening_rupees
                initial.append(item)
            else:
                initial.append({})
    prices = get_effective_fuel_prices(date)
    if open_duty:
        prices = {'petrol_price': open_duty.petrol_price, 'diesel_price': open_duty.diesel_price}
    shift_form = ShiftForm(request.POST if request.method == 'POST' else None,
        initial={'date': date, 'number': number, **prices})
    fuels = {n.tank.fuel for n in nozzles}
    for fuel in ['PETROL', 'DIESEL']:
        shift_form.fields[fuel.lower() + '_price'].required = fuel in fuels
    FormSetClass = get_reading_formset(nozzle_count if nozzle_count in (4, 8) else 8)
    formset = FormSetClass(request.POST if request.method == 'POST' else None, initial=initial)
    configured = [n.number for n in nozzles] == list(range(1, nozzle_count + 1)) and nozzle_count in (4, 8)
    if request.method == 'POST':
        valid_shift = shift_form.is_valid()
        valid_rows = formset.is_valid()
        if valid_shift and valid_rows:
            try:
                saved = save_shift(
                    shift_form.cleaned_data['date'],
                    shift_form.cleaned_data['number'],
                    [f.cleaned_data for f in formset],
                    prices={
                        'PETROL': shift_form.cleaned_data.get('petrol_price'),
                        'DIESEL': shift_form.cleaned_data.get('diesel_price'),
                    },
                    start_time=shift_form.cleaned_data.get('start_time'),
                    end_time=shift_form.cleaned_data.get('end_time'),
                    remarks=shift_form.cleaned_data.get('remarks', ''),
                )
            except ValidationError as exc:
                shift_form.add_error(None, ValidationError(exc.messages))
            except IntegrityError:
                shift_form.add_error(None, 'This shift was already saved. Refresh the page before continuing.')
            else:
                success_msg = f'Saved {saved}: all eight nozzles.' if nozzle_count == 8 else f'Saved {saved}: all {nozzle_count} nozzles.'
                messages.success(request, success_msg)
                return redirect('entry')
    history = list(Shift.objects.prefetch_related('readings__nozzle', 'readings__salesperson', 'lube_sales__product').all()[:10])
    for shift in history:
        shift.total_litres = sum((r.litres_sold for r in shift.readings.all()), Decimal('0'))
        shift.total_due = sum((r.expected_amount for r in shift.readings.all() if r.expected_amount is not None), Decimal('0'))
        shift.lube_total = sum((sale.amount for sale in shift.lube_sales.all()), Decimal('0.00'))
        shift.total_due += shift.lube_total - sum((d.amount for d in shift.discounts.filter(voided=False)),Decimal("0.00"))
        shift.has_unpriced = any(r.unit_price is None for r in shift.readings.all())
    summary_date = previous.date if previous else timezone.localdate()
    daily_rows = list(Reading.objects.filter(shift__date=summary_date).select_related('salesperson', 'nozzle__tank'))
    daily_lubes = list(LubeSale.objects.filter(shift__date=summary_date).select_related('salesperson', 'product'))
    people = {}
    for reading in daily_rows:
        key = reading.salesperson_id
        person = people.setdefault(key, {'name': str(reading.salesperson) if key else 'Unassigned (older entry)',
            'litres': Decimal('0'), 'petrol': Decimal('0'), 'diesel': Decimal('0'),
            'lubes': Decimal('0.00'), 'amount': Decimal('0'), 'unpriced': False})
        person['litres'] += reading.litres_sold
        person[reading.nozzle.tank.fuel.lower()] += reading.litres_sold
        person['unpriced'] |= reading.expected_amount is None
        if reading.expected_amount is not None:
            person['amount'] += reading.expected_amount
    for sale in daily_lubes:
        person = people.setdefault(sale.salesperson_id, {'name': str(sale.salesperson), 'litres': Decimal('0'),
            'petrol': Decimal('0'), 'diesel': Decimal('0'), 'lubes': Decimal('0.00'), 'amount': Decimal('0'), 'unpriced': False})
        person['lubes'] += sale.amount
        person['amount'] += sale.amount
    from .models import OtherIncome, ShiftDiscount
    incomes=list(OtherIncome.objects.filter(shift__date=summary_date,voided=False))
    for income in incomes:
        if income.salesperson_id in people:people[income.salesperson_id]['amount']+=income.amount
    discounts=list(ShiftDiscount.objects.filter(shift__date=summary_date,voided=False))
    for d in discounts:
        if d.salesperson_id in people:people[d.salesperson_id]['amount']-=d.amount
    discount_total=sum((d.amount for d in discounts),Decimal('0.00'))
    income_total=sum((e.amount for e in incomes),Decimal('0.00'))
    from .models import Debtor, BusinessDayClose
    petrol_amount = sum((r.expected_amount for r in daily_rows if r.nozzle.tank.fuel == 'PETROL' and r.expected_amount is not None), Decimal('0.00'))
    diesel_amount = sum((r.expected_amount for r in daily_rows if r.nozzle.tank.fuel == 'DIESEL' and r.expected_amount is not None), Decimal('0.00'))
    debtor_total = sum((d.balance for d in Debtor.objects.prefetch_related('transactions').all()), Decimal('0.00'))
    day_close_record = BusinessDayClose.objects.filter(date=summary_date).first()
    total_sales_calc = income_total - discount_total + sum((r.expected_amount for r in daily_rows if r.expected_amount is not None), Decimal('0')) + sum((sale.amount for sale in daily_lubes), Decimal('0.00'))
    petrol_pct = round((petrol_amount / total_sales_calc * 100), 1) if total_sales_calc > Decimal('0') else Decimal('45.2')
    diesel_pct = round((diesel_amount / total_sales_calc * 100), 1) if total_sales_calc > Decimal('0') else Decimal('54.8')
    from .dashboard import dashboard_graphics
    return render(request, 'pump/entry.html', {**dashboard_graphics(summary_date), 'shift_form': shift_form, 'formset': formset,
        'rows': list(zip(nozzles, formset)), 'configured': configured, 'history': history,
        'summary_date': summary_date, 'total_litres': sum((r.litres_sold for r in daily_rows), Decimal('0')),
        'income_total':income_total,'discount_total':discount_total,
        'petrol_amount': petrol_amount, 'diesel_amount': diesel_amount,
        'petrol_pct': petrol_pct, 'diesel_pct': diesel_pct, 'daily_rows': daily_rows, 'nozzles_list': nozzles,
        'debtor_total': debtor_total, 'day_close_record': day_close_record,
        'total_due': total_sales_calc,
        'petrol_litres': sum((r.litres_sold for r in daily_rows if r.nozzle.tank.fuel == 'PETROL'), Decimal('0')),
        'diesel_litres': sum((r.litres_sold for r in daily_rows if r.nozzle.tank.fuel == 'DIESEL'), Decimal('0')),
        'lube_amount': sum((sale.amount for sale in daily_lubes), Decimal('0.00')),
        'has_unpriced': any(r.unit_price is None for r in daily_rows),
        'completed_shifts': Shift.objects.filter(date=summary_date).count(),
        'people': sorted(people.values(), key=lambda p: p['name']),
        'nozzle_count': len(nozzles), 'next_date': date, 'next_number': number,
        'has_people': Salesperson.objects.filter(active=True).exists(), 'previous': previous,
        'active_prices': DailyFuelPrice.objects.filter(date=summary_date),
        'active_petrol_price': prices.get('petrol_price') or Decimal('102.500'),
        'active_diesel_price': prices.get('diesel_price') or Decimal('91.200'),
        'uses_petrol': 'PETROL' in fuels, 'uses_diesel': 'DIESEL' in fuels})


@login_required
def handovers(request):
    latest = latest_shift()
    data = None
    if request.GET:
        data = request.GET.copy()
        if ('date' in data or 'shift_number' in data) and not data.get('shift'):
            d = data.get('date')
            s_num = data.get('shift_number')
            if d and s_num:
                s_obj = Shift.objects.filter(date=d, number=s_num).first()
                if s_obj:
                    data['shift'] = s_obj.pk
    elif latest:
        data = {'date': str(latest.date), 'shift_number': latest.number, 'shift': latest.pk}

    selection = HandoverShiftForm(data)
    selected = selection.cleaned_data['shift'] if selection.is_valid() else None
    groups = {}
    if selected:
        saved = {h.salesperson_id: h for h in selected.handovers.select_related('submitted_to')}
        for reading in selected.readings.select_related('salesperson', 'nozzle__tank'):
            key = reading.salesperson_id
            group = groups.setdefault(key, {'person': reading.salesperson, 'litres': Decimal('0'),
                'amount': Decimal('0.00'), 'petrol': Decimal('0'), 'diesel': Decimal('0'),
                'lubes': Decimal('0.00'), 'unpriced': False, 'handover': saved.get(key)})
            group['litres'] += reading.litres_sold
            group[reading.nozzle.tank.fuel.lower()] += reading.litres_sold
            group['unpriced'] |= reading.expected_amount is None
            if reading.expected_amount is not None:
                group['amount'] += reading.expected_amount
        for sale in selected.lube_sales.select_related('salesperson'):
            group = groups.setdefault(sale.salesperson_id, {'person': sale.salesperson, 'litres': Decimal('0'),
                'petrol': Decimal('0'), 'diesel': Decimal('0'), 'lubes': Decimal('0.00'),
                'amount': Decimal('0.00'), 'unpriced': False, 'handover': saved.get(sale.salesperson_id)})
            group['lubes'] += sale.amount
            group['amount'] += sale.amount
    if selected:
        from .models import OtherIncome
        for income in OtherIncome.objects.filter(shift=selected,voided=False):
            if income.salesperson_id in groups:groups[income.salesperson_id]['amount']+=income.amount
    if selected:
        from .models import ShiftDiscount
        for discount in ShiftDiscount.objects.filter(shift=selected,voided=False):
            if discount.salesperson_id in groups:groups[discount.salesperson_id]['amount']-=discount.amount
    return render(request, 'pump/handovers.html', {'selection': selection, 'selected': selected,
        'groups': list(groups.values()), 'page_name': 'Salesperson handover'})


@login_required
def handover_detail(request, shift_id, person_id):
    shift = get_object_or_404(Shift, pk=shift_id)
    person = get_object_or_404(Salesperson, pk=person_id)
    saved = Handover.objects.select_related('submitted_to', 'recorded_by').filter(shift=shift, salesperson=person).first()
    summary = None
    source_error = None
    try:
        summary = staff_shift_sales(shift, person)
    except ValidationError as exc:
        source_error = ' '.join(exc.messages)
    form = None
    linked = handover_adjustments(shift, person)
    if saved and request.method == 'POST':
        messages.info(request, 'This handover is already recorded and was left unchanged.')
        return redirect('handover_detail', shift_id=shift.pk, person_id=person.pk)
    if not saved and summary:
        references = [f'Credit {entry.reference}: {entry.debtor}' for entry in linked['credits']]
        references += [f'Expense {entry.voucher}' for entry in linked['expenses']]
        from .operations import cash_adjustment
        form = HandoverForm(request.POST if request.method == 'POST' else None,
            instance=Handover(cash_adjustment=cash_adjustment(shift,person),shift=shift, salesperson=person, expected_sales=summary['amount'],
                notes='; '.join(references)[:1000], **linked['totals']))
        if request.method == 'POST' and form.is_valid():
            try:
                save_handover(shift, person, form.cleaned_data, request.user)
            except ValidationError as exc:
                # Preserve useful field errors when the service catches a late validation change.
                form.add_error(None, ValidationError(exc.messages))
            except IntegrityError:
                form.add_error(None, 'Handover was already recorded. Refresh to view the saved record.')
            else:
                messages.success(request, f'Handover recorded for {person}.')
                return redirect('handover_detail', shift_id=shift.pk, person_id=person.pk)
    return render(request, 'pump/handover_detail.html', {'shift': shift, 'person': person, 'summary': summary,
        'record': saved, 'source_error': source_error, 'form': form,
        'cash_adjustment': form.instance.cash_adjustment if form else (saved.cash_adjustment if saved else Decimal('0')),
        'linked': linked, 'legacy_adjustments': saved and (saved.credit_sales != linked['totals']['credit_sales']
            or saved.expenses != linked['totals']['expenses']),
        'has_managers': ManagerProfile.objects.filter(active=True).exists(), 'page_name': 'Salesperson handover'})


@login_required
def managers(request):
    profiles = list(ManagerProfile.objects.annotate(receipt_count=Count('handovers'),
        total_cash=Sum('handovers__cash_received', default=Decimal('0.00')))
    )
    cash_receipts = {row['received_by']: row for row in DebtorTransaction.objects.filter(kind='PAYMENT', payment_method='CASH')
        .values('received_by').annotate(amount=Sum('amount'), count=Count('pk'))}
    from .models import CashMovement
    for profile in profiles:
        profile.total_cash+=sum((m.amount for m in CashMovement.objects.filter(manager=profile,kind='RETURN',voided=False)),Decimal('0.00'))
        extra = cash_receipts.get(profile.pk, {})
        profile.total_cash += extra.get('amount', Decimal('0.00'))
        profile.receipt_count += extra.get('count', 0)
    return render(request, 'pump/managers.html', {'profiles': profiles, 'page_name': 'Manager profiles'})


@login_required
def manager_detail(request, manager_id):
    profile = get_object_or_404(ManagerProfile, pk=manager_id)
    receipts = profile.handovers.select_related('shift', 'salesperson', 'recorded_by')
    repayments = profile.debtor_receipts.filter(kind='PAYMENT').select_related('debtor').order_by('-date', '-pk')
    debtor_cash = repayments.filter(payment_method='CASH').aggregate(total=Sum('amount', default=Decimal('0.00')))['total']
    from .models import CashMovement
    transfers=list(CashMovement.objects.filter(manager=profile,voided=False).select_related('shift','salesperson'))
    returned=sum((m.amount for m in transfers if m.kind=='RETURN'),Decimal('0.00'))
    issued=sum((m.amount for m in transfers if m.kind!='RETURN'),Decimal('0.00'))
    return render(request, 'pump/manager_detail.html', {'profile': profile,
        'total_cash': receipts.aggregate(total=Sum('cash_received', default=Decimal('0.00')))['total'] + debtor_cash + returned,
        'cash_transfers':transfers,'cash_issued':issued,'cash_returned':returned,
        'receipt_count': receipts.count() + repayments.filter(payment_method='CASH').count(),
        'debtor_cash': debtor_cash, 'debtor_receipts': repayments[:20],
        'receipts': receipts[:20], 'page_name': 'Manager profile'})


@login_required
def manager_edit(request, manager_id=None):
    permission = 'pump.change_managerprofile' if manager_id else 'pump.add_managerprofile'
    if not request.user.has_perm(permission):
        raise PermissionDenied
    profile = get_object_or_404(ManagerProfile, pk=manager_id) if manager_id else None
    form = ManagerProfileForm(request.POST if request.method == 'POST' else None, instance=profile)
    if request.method == 'POST' and form.is_valid():
        saved = form.save()
        messages.success(request, f'Manager profile saved: {saved.name}.')
        return redirect('manager_detail', manager_id=saved.pk)
    return render(request, 'pump/manager_form.html', {'form': form, 'profile': profile, 'page_name': 'Manager profile'})


def ledger_initial(request):
    latest = latest_shift()
    initial = {'shift': latest.pk if latest else None}
    for key in ['shift', 'salesperson', 'debtor']:
        value = request.GET.get(key, '')
        if value.isdigit() and len(value) <= 18:
            initial[key] = value
    if initial['shift']:
        shift = Shift.objects.filter(pk=initial['shift']).first()
        if shift:
            initial['date'] = shift.date
    return initial


def ledger_error(form, exc):
    if isinstance(exc, ValidationError):
        form.add_error(None, ValidationError(exc.messages))
    else:
        form.add_error(None, 'This reference already exists or a related record changed. Check existing records before resubmitting.')


@login_required
def debtors(request):
    query = request.GET.get('q', '').strip()
    accounts = Debtor.objects.prefetch_related('transactions')
    if query:
        accounts = accounts.filter(name__icontains=query)
    accounts = list(accounts)
    return render(request, 'pump/debtors.html', {'accounts': accounts, 'query': query,
        'total_due': sum((account.balance for account in accounts), Decimal('0.00')), 'page_name': 'Debtor accounts'})


@login_required
def debtor_add(request):
    form = DebtorForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            account = create_debtor(form.cleaned_data, request.user)
        except (ValidationError, IntegrityError) as exc:
            ledger_error(form, exc)
        else:
            messages.success(request, f'Debtor account created: {account}.')
            return redirect('debtor_detail', debtor_id=account.pk)
    from .forms import automatic_number_fields
    automatic_number_fields(form)
    return render(request, 'pump/ledger_form.html', {'form': form, 'page_name': 'Debtor accounts',
        'title': 'Add debtor account', 'description': 'Create a customer account for fuel sold on credit.',
        'guidance': 'Opening amount owed is optional. It creates a separate opening entry and is not counted as new fuel sales.',
        'back_url': 'debtors', 'button': 'Create debtor account'})


@login_required
def debtor_detail(request, debtor_id):
    account = get_object_or_404(Debtor, pk=debtor_id)
    entries = list(account.transactions.select_related('shift', 'salesperson', 'received_by', 'recorded_by'))
    balance = Decimal('0.00')
    for entry in entries:
        balance += entry.signed_amount
        entry.running_balance = balance
    return render(request, 'pump/debtor_detail.html', {'account': account, 'entries': entries,
        'balance': balance, 'page_name': 'Debtor accounts'})


@login_required
def debtor_edit(request, debtor_id):
    account = get_object_or_404(Debtor, pk=debtor_id)
    form = DebtorProfileForm(request.POST if request.method == 'POST' else None, instance=account)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Debtor profile updated; ledger entries were preserved.')
        return redirect('debtor_detail', debtor_id=account.pk)
    from .forms import automatic_number_fields
    automatic_number_fields(form)
    return render(request, 'pump/ledger_form.html', {'form': form, 'page_name': 'Debtor accounts',
        'title': 'Edit debtor profile', 'description': str(account),
        'guidance': 'Inactive accounts cannot receive new credit sales, but existing dues can still be repaid.',
        'back_url': 'debtors', 'button': 'Save profile'})


@login_required
def credit_sale_add(request):
    import json
    from .services import get_effective_fuel_prices
    
    # Effective fuel prices for current day / target date
    effective_prices = get_effective_fuel_prices()
    today_petrol = float(effective_prices.get('PETROL') or 102.47)
    today_diesel = float(effective_prices.get('DIESEL') or 95.92)
    today_prices = {
        'PETROL': today_petrol,
        'DIESEL': today_diesel,
    }

    initial = ledger_initial(request)
    if 'fuel_product' not in initial:
        initial['fuel_product'] = 'PETROL'
    if 'saved_rate' not in initial:
        initial['saved_rate'] = today_petrol

    if initial.get('shift'):
        shift_obj = Shift.objects.filter(pk=initial['shift']).prefetch_related('readings__nozzle__tank', 'readings__salesperson').first()
        if shift_obj:
            if not initial.get('salesperson'):
                first_sp = shift_obj.readings.exclude(salesperson__isnull=True).values_list('salesperson_id', flat=True).first()
                if first_sp:
                    initial['salesperson'] = first_sp
            shift_petrol = shift_obj.readings.filter(nozzle__tank__fuel='PETROL').values_list('unit_price', flat=True).first()
            if shift_petrol:
                initial['saved_rate'] = float(shift_petrol)

    form = CreditSaleForm(request.POST if request.method == 'POST' else None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        data = dict(form.cleaned_data)
        debtor = data.pop('debtor')
        
        # Ensure rate is strictly the rate of the product selected
        product = data.get('fuel_product')
        if product:
            shift_obj = data.get('shift')
            if shift_obj:
                shift_rate = shift_obj.readings.filter(nozzle__tank__fuel=product).values_list('unit_price', flat=True).first()
                if shift_rate:
                    data['saved_rate'] = shift_rate
            if not data.get('saved_rate'):
                effective = get_effective_fuel_prices(shift_obj.date if shift_obj else None)
                if effective.get(product):
                    data['saved_rate'] = effective[product]
            
            # Synchronize quantity and amount with the selected product rate
            if data.get('quantity') and data.get('saved_rate'):
                data['amount'] = (data['quantity'] * data['saved_rate']).quantize(Decimal('0.01'), rounding='ROUND_HALF_UP')
            elif data.get('amount') and data.get('saved_rate') and not data.get('quantity'):
                data['quantity'] = (data['amount'] / data['saved_rate']).quantize(Decimal('0.001'), rounding='ROUND_HALF_UP')
                data['amount'] = (data['quantity'] * data['saved_rate']).quantize(Decimal('0.01'), rounding='ROUND_HALF_UP')

        try:
            entry = save_credit_sale(debtor, data, request.user)
        except (ValidationError, IntegrityError) as exc:
            ledger_error(form, exc)
        else:
            messages.success(request, f'Credit sale of Rs {entry.amount:.2f} recorded for {entry.debtor.name} and linked to shift.')
            return redirect('debtor_detail', debtor_id=entry.debtor_id)
            
    from .forms import automatic_number_fields
    automatic_number_fields(form)

    # Pre-map shift data (rates & salesperson assignments)
    shift_rates = {}
    shift_salespeople = {}
    for s in Shift.objects.filter(readings__isnull=False).distinct().prefetch_related('readings__nozzle__tank', 'readings__salesperson'):
        s_rates = {}
        sp_fuels = {}
        for r in s.readings.all():
            fuel = r.nozzle.tank.fuel
            if fuel not in s_rates and r.unit_price:
                s_rates[fuel] = float(r.unit_price)
            if r.salesperson_id:
                if r.salesperson_id not in sp_fuels:
                    sp_fuels[r.salesperson_id] = []
                if fuel not in sp_fuels[r.salesperson_id]:
                    sp_fuels[r.salesperson_id].append(fuel)
        shift_rates[s.id] = s_rates
        shift_salespeople[s.id] = sp_fuels

    debtors_data = {}
    for d in Debtor.objects.filter(active=True):
        debtors_data[d.id] = {
            'name': d.name,
            'balance': float(d.balance),
            'phone': d.phone or '',
        }

    return render(request, 'pump/credit_sale_form.html', {
        'form': form,
        'page_name': 'Debtor accounts',
        'title': 'Record credit fuel sale',
        'description': 'Full-screen high-speed forecourt credit recording with bi-directional auto-calculation and live pricing.',
        'back_url': 'debtors',
        'button': 'Save credit sale',
        'add_debtor_link': True,
        'today_prices': today_prices,
        'today_prices_json': json.dumps(today_prices),
        'shift_rates_json': json.dumps(shift_rates),
        'shift_salespeople_json': json.dumps(shift_salespeople),
        'debtors_data_json': json.dumps(debtors_data),
        'today_date': timezone.localdate(),
    })


@login_required
def debtor_payment_add(request, debtor_id):
    account = get_object_or_404(Debtor, pk=debtor_id)
    form = DebtorPaymentForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            save_debtor_payment(account, form.cleaned_data, request.user)
        except (ValidationError, IntegrityError) as exc:
            ledger_error(form, exc)
        else:
            messages.success(request, 'Repayment recorded. The customer\'s outstanding balance has been reduced.')
            return redirect('debtor_detail', debtor_id=account.pk)
    from .forms import automatic_number_fields
    automatic_number_fields(form)
    return render(request, 'pump/ledger_form.html', {'form': form, 'page_name': 'Debtor accounts',
        'title': 'Record debtor repayment', 'description': f'{account} · Outstanding Rs {account.balance:.2f}',
        'guidance': 'This repays an existing debt. Do not enter it again as current-shift fuel collections. Cash repayments also appear in the receiving manager\'s cash total.',
        'back_url': 'debtors', 'button': 'Save repayment'})


@login_required
def expenses(request):
    entries = Expense.objects.select_related('shift', 'salesperson', 'recorded_by', 'approved_by')
    category = request.GET.get('category', '').strip()
    payment_method = request.GET.get('payment_method', '').strip()
    status = request.GET.get('status', '').strip()
    from_date = request.GET.get('from_date', '').strip()
    to_date = request.GET.get('to_date', '').strip()
    q = request.GET.get('q', '').strip()

    if category:
        entries = entries.filter(category=category)
    if payment_method:
        entries = entries.filter(payment_method=payment_method)
    if status:
        entries = entries.filter(status=status)
    if from_date:
        entries = entries.filter(date__gte=from_date)
    if to_date:
        entries = entries.filter(date__lte=to_date)
    if q:
        from django.db.models import Q
        entries = entries.filter(Q(description__icontains=q) | Q(payee__icontains=q) | Q(voucher__icontains=q))

    all_expenses = list(entries)
    total = sum((e.amount for e in all_expenses), Decimal('0.00'))
    cash_total = sum((e.amount for e in all_expenses if e.payment_method == 'CASH'), Decimal('0.00'))
    bank_total = sum((e.amount for e in all_expenses if e.payment_method == 'BANK'), Decimal('0.00'))
    upi_total = sum((e.amount for e in all_expenses if e.payment_method == 'UPI'), Decimal('0.00'))
    pos_total = sum((e.amount for e in all_expenses if e.payment_method == 'POS'), Decimal('0.00'))
    cheque_total = sum((e.amount for e in all_expenses if e.payment_method == 'CHEQUE'), Decimal('0.00'))
    pending_count = sum(1 for e in all_expenses if e.status == 'PENDING')

    return render(request, 'pump/expenses.html', {
        'entries': all_expenses[:100],
        'entry_count': len(all_expenses),
        'total': total,
        'cash_total': cash_total,
        'digital_total': bank_total + upi_total + pos_total + cheque_total,
        'bank_total': bank_total,
        'upi_total': upi_total,
        'pos_total': pos_total,
        'cheque_total': cheque_total,
        'pending_count': pending_count,
        'categories': Expense.CATEGORIES,
        'payment_methods': Expense.PAYMENT_METHODS,
        'statuses': Expense.STATUS_CHOICES,
        'selected_category': category,
        'selected_method': payment_method,
        'selected_status': status,
        'from_date': from_date,
        'to_date': to_date,
        'q': q,
        'page_name': 'Expenses',
    })


@login_required
def expense_approve(request, pk):
    if request.method != 'POST':
        messages.error(request, 'Invalid request method.')
        return redirect('expenses')
    expense = get_object_or_404(Expense, pk=pk)
    if expense.status == 'APPROVED':
        messages.info(request, f'Expense {expense.voucher} is already approved.')
        return redirect('expenses')
    expense.status = 'APPROVED'
    expense.approved_by = request.user
    expense.approved_at = timezone.now()
    expense.save()
    from .models import AuditEvent
    AuditEvent.objects.create(
        action='APPROVE_EXPENSE',
        model_name='Expense',
        object_id=expense.pk,
        reason='Supervisor / Owner expense approval',
        before={'status': 'PENDING'},
        after={'status': 'APPROVED', 'approved_by': request.user.username},
        actor=request.user
    )
    messages.success(request, f'Expense {expense.voucher} has been approved.')
    return redirect('expenses')


@login_required
def expense_add(request):
    form = ExpenseForm(request.POST if request.method == 'POST' else None, initial=ledger_initial(request))
    if request.method == 'POST' and form.is_valid():
        try:
            save_expense(form.cleaned_data, request.user)
        except (ValidationError, IntegrityError) as exc:
            ledger_error(form, exc)
        else:
            messages.success(request, 'Expense saved. Shift-cash expenses are included in the linked handover.')
            return redirect('expenses')
    from .forms import automatic_number_fields
    automatic_number_fields(form)
    return render(request, 'pump/ledger_form.html', {'form': form, 'page_name': 'Expenses',
        'title': 'Record expense', 'description': 'Keep the voucher, category and payment source together.',
        'guidance': 'Choose Salesperson shift cash only when paid out of that shift\'s cash; select its shift, salesperson and matching business date. For other payment sources, leave shift and salesperson blank. Saved records are read-only.',
        'back_url': 'expenses', 'button': 'Save expense'})


@login_required
def lubes(request):
    sales = LubeSale.objects.select_related('product', 'shift', 'salesperson')
    return render(request, 'pump/lubes.html', {'products': LubeProduct.objects.all(),
        'sales': sales[:100], 'total_sales': sum((sale.amount for sale in sales), Decimal('0.00')),
        'page_name': 'Lube sales'})


@login_required
def lube_product_edit(request, product_id=None):
    product = get_object_or_404(LubeProduct, pk=product_id) if product_id else None
    form = LubeProductForm(request.POST if request.method == 'POST' else None, instance=product)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Lube product saved. Existing sale rates were preserved.')
        return redirect('lubes')
    from .forms import automatic_number_fields
    automatic_number_fields(form)
    return render(request, 'pump/ledger_form.html', {'form': form, 'page_name': 'Lube sales',
        'title': 'Edit lube product' if product else 'Add lube product',
        'description': 'Each product and pack size has its own price and sales unit.',
        'guidance': 'For example, record different oil grades or pack sizes as separate products. Price changes apply to new sales only. A used sales unit cannot be changed.',
        'back_url': 'lubes', 'button': 'Save lube product'})


@login_required
def lube_sale_add(request):
    form = LubeSaleForm(request.POST if request.method == 'POST' else None, initial=ledger_initial(request))
    if request.method == 'POST' and form.is_valid():
        try:
            save_lube_sale(form.cleaned_data, request.user)
        except (ValidationError, IntegrityError) as exc:
            ledger_error(form, exc)
        else:
            messages.success(request, 'Lube sale saved and included in the salesperson\'s handover amount.')
            return redirect('lubes')
    products = [{'id': str(p.pk), 'price': str(p.selling_price), 'unit': p.get_unit_display()}
        for p in LubeProduct.objects.filter(active=True)]
    from .forms import automatic_number_fields
    automatic_number_fields(form)
    return render(request, 'pump/ledger_form.html', {'form': form, 'page_name': 'Lube sales',
        'title': 'Record lube sale', 'description': 'Choose the product, quantity, rate and salesperson.',
        'guidance': 'Record the fuel shift first, then lube sales, then credit/expenses and handover. The product price fills automatically; confirm the actual selling rate. Lube quantities use the product\'s unit, not nozzle litres.',
        'back_url': 'lubes', 'button': 'Save lube sale', 'lube_products': products})


@login_required
def salaries(request):
    from .models import SalaryRecord
    if not request.user.is_staff:
        raise PermissionDenied
    records = SalaryRecord.objects.select_related('salesperson').prefetch_related('deductions__handover__shift','deductions__adjustments__recorded_by','payments__account','payments__recorded_by','advance_recoveries')
    from .shortages import collectible
    pending = []
    for h in Handover.objects.filter(salary_deduction__isnull=True).select_related('shift','salesperson'):
        h.pending_shortage = collectible(h)
        if h.pending_shortage > 0:pending.append(h)
    return render(request, 'pump/salaries.html', {'page_name': 'Salaries', 'records': records,
        'pending': pending, 'pending_total': sum((h.pending_shortage for h in pending), Decimal('0.00'))})

@login_required
def salary_add(request):
    from .forms import SalaryForm
    from .services import save_salary
    if not request.user.is_staff:
        raise PermissionDenied
    form = SalaryForm(request.POST or None, initial={'month': timezone.localdate().replace(day=1)})
    if request.method == 'POST' and form.is_valid():
        try:
            save_salary(form.cleaned_data['salesperson'], form.cleaned_data['month'], form.cleaned_data['base_salary'], request.user)
        except (ValidationError, IntegrityError) as exc:
            form.add_error(None, '; '.join(exc.messages) if isinstance(exc, ValidationError) else 'Salary or shortage already recorded. Refresh and retry.')
        else:
            messages.success(request, 'Salary recorded with linked shortage deductions. No payment has been transferred.')
            return redirect('salaries')
    from .forms import automatic_number_fields
    automatic_number_fields(form)
    return render(request, 'pump/ledger_form.html', {'page_name': 'Salaries', 'title': 'Record monthly salary',
        'description': 'Fixed salary minus saved cash shortages.', 'back_url': 'salaries', 'form': form,
        'guidance': 'All undeducted shortages through the selected month are included automatically, including earlier pending shortages. Excess cash does not cancel shortages. Saved salary records are read-only. This records salary due, not payment.',
        'button': 'Save salary calculation'})


@login_required
def tank_stock(request):
    from .models import Tank, FuelDelivery, TankDip, FuelStockAdjustment
    from .stock import stock_summary
    tanks = list(Tank.objects.all().order_by('fuel', 'name'))
    rows = []
    product_summaries = {}
    ZERO = Decimal('0.000')

    for fuel_code, fuel_label in [('PETROL', 'Petrol (MS)'), ('DIESEL', 'Diesel (HSD)')]:
        product_summaries[fuel_code] = {
            'code': fuel_code,
            'label': fuel_label,
            'capacity': ZERO,
            'opening': ZERO,
            'delivered': ZERO,
            'sold': ZERO,
            'adjustments_in': ZERO,
            'adjustments_out': ZERO,
            'net_adjustments': ZERO,
            'expected': ZERO,
            'physical': ZERO,
            'variance': ZERO,
            'has_opening': True,
            'has_dip': False,
        }

    for tank in tanks:
        summary = stock_summary(tank)
        dip = tank.dips.select_related('shift').first()
        recent_adj = list(tank.stock_adjustments.select_related('authorized_by')[:5])
        rows.append({
            'tank': tank,
            'stock': summary,
            'dip': dip,
            'recent_adjustments': recent_adj,
        })
        p = product_summaries.get(tank.fuel)
        if p:
            p['capacity'] += tank.capacity_litres
            if summary:
                p['opening'] += summary['opening'].litres
                p['delivered'] += summary['delivered']
                p['sold'] += summary['sold']
                p['adjustments_in'] += summary.get('adjustments_in', ZERO)
                p['adjustments_out'] += summary.get('adjustments_out', ZERO)
                p['net_adjustments'] += summary.get('net_adjustments', ZERO)
                p['expected'] += summary['expected']
            else:
                p['has_opening'] = False
            if dip:
                p['has_dip'] = True
                p['physical'] += dip.physical_litres
                p['variance'] += dip.variance

    adjustments = FuelStockAdjustment.objects.select_related('tank', 'authorized_by', 'recorded_by')[:100]

    return render(request, 'pump/tank_stock.html', {
        'page_name': 'Tank stock',
        'rows': rows,
        'product_summaries': list(product_summaries.values()),
        'deliveries': FuelDelivery.objects.select_related('tank')[:100],
        'dips': TankDip.objects.select_related('tank', 'shift')[:100],
        'adjustments': adjustments,
    })

@login_required
def stock_add(request, kind):
    from .forms import TankOpeningForm, FuelDeliveryForm, CombinedFuelDeliveryForm, TankDipForm, FuelStockAdjustmentForm
    from .models import Tank
    from .stock import save_stock_entry, stock_summary
    from django.db import transaction

    if kind == 'delivery':
        p_tank = Tank.objects.filter(fuel='PETROL').order_by('pk').first()
        d_tank = Tank.objects.filter(fuel='DIESEL').order_by('pk').first()
        p_summary = stock_summary(p_tank, timezone.localdate()) if p_tank else None
        d_summary = stock_summary(d_tank, timezone.localdate()) if d_tank else None
        p_stock = p_summary['expected'] if p_summary else Decimal('0.000')
        d_stock = d_summary['expected'] if d_summary else Decimal('0.000')
        p_capacity = p_tank.capacity_litres if p_tank else Decimal('0.000')
        d_capacity = d_tank.capacity_litres if d_tank else Decimal('0.000')
        p_ullage = max(Decimal('0.000'), p_capacity - p_stock)
        d_ullage = max(Decimal('0.000'), d_capacity - d_stock)

        # Backward compatibility for automated tests or legacy single-tank post
        if request.method == 'POST' and 'tank' in request.POST and 'petrol_litres' not in request.POST and 'diesel_litres' not in request.POST:
            form = FuelDeliveryForm(request.POST)
            if form.is_valid():
                try:
                    save_stock_entry(kind, form.cleaned_data, request.user)
                except ValidationError as exc:
                    form.add_error(None, '; '.join(exc.messages))
                except IntegrityError:
                    form.add_error(None, 'This stock record already exists for this tank and invoice.')
                else:
                    messages.success(request, 'Tank stock entry saved.')
                    return redirect('tank_stock')
            return render(request, 'pump/ledger_form.html', {
                'page_name': 'Tank stock',
                'title': 'Record fuel delivery',
                'description': 'Stock belongs only to the current organisation.',
                'back_url': 'tank_stock',
                'form': form,
                'guidance': 'Enter actual litres received into this tank and a unique invoice reference. Record deliveries before saving that day dip.',
                'button': 'Save stock entry',
            })

        # Unified Forecourt Delivery: Petrol & Diesel decanted simultaneously under the same invoice
        form = CombinedFuelDeliveryForm(request.POST or None, initial={'date': timezone.localdate()})
        if request.method == 'POST' and form.is_valid():
            p_litres = form.cleaned_data.get('petrol_litres') or Decimal('0.000')
            d_litres = form.cleaned_data.get('diesel_litres') or Decimal('0.000')
            invoice = form.cleaned_data['invoice'].strip()
            supplier = form.cleaned_data['supplier'].strip()
            date = form.cleaned_data['date']
            tt_number = form.cleaned_data.get('tt_number', '').strip()
            notes_text = form.cleaned_data.get('notes', '').strip()

            notes_parts = []
            if tt_number:
                notes_parts.append(f"TT: {tt_number}")
            if notes_text:
                notes_parts.append(notes_text)
            combined_notes = ' · '.join(notes_parts)

            saved_entries = []
            try:
                with transaction.atomic():
                    if p_litres > Decimal('0.000'):
                        target_p_tank = form.cleaned_data['petrol_tank']
                        save_stock_entry('delivery', {
                            'tank': target_p_tank,
                            'date': date,
                            'litres': p_litres,
                            'invoice': invoice,
                            'supplier': supplier,
                            'notes': combined_notes,
                        }, request.user)
                        saved_entries.append(f"Petrol: {p_litres} L → {target_p_tank.name}")

                    if d_litres > Decimal('0.000'):
                        target_d_tank = form.cleaned_data['diesel_tank']
                        save_stock_entry('delivery', {
                            'tank': target_d_tank,
                            'date': date,
                            'litres': d_litres,
                            'invoice': invoice,
                            'supplier': supplier,
                            'notes': combined_notes,
                        }, request.user)
                        saved_entries.append(f"Diesel: {d_litres} L → {target_d_tank.name}")
            except ValidationError as exc:
                form.add_error(None, '; '.join(exc.messages))
            except IntegrityError:
                form.add_error(None, f'A delivery under Invoice {invoice} has already been decanted into one of these tanks.')
            else:
                messages.success(request, f"Fuel tanker delivery recorded under Invoice {invoice}: {', '.join(saved_entries)}.")
                return redirect('tank_stock')

        return render(request, 'pump/fuel_delivery_form.html', {
            'page_name': 'Tank stock',
            'title': 'Record Fuel Tanker Delivery',
            'form': form,
            'petrol_tank': p_tank,
            'diesel_tank': d_tank,
            'petrol_stock': p_stock,
            'diesel_stock': d_stock,
            'petrol_capacity': p_capacity,
            'diesel_capacity': d_capacity,
            'petrol_ullage': p_ullage,
            'diesel_ullage': d_ullage,
            'back_url': 'tank_stock',
        })

    configs = {
        'opening': (TankOpeningForm, 'Set opening stock', 'Opening stock is measured at the START of the chosen date, before that day sales and deliveries. Earlier sales are excluded. Set it once per tank.'),
        'dip': (TankDipForm, 'Record closing dip', 'End-of-day dip requires completed Shift 2. Enter calibrated stock in LITRES, not centimetres or millimetres. Physical minus calculated stock is shown as variance; dips do not reset book stock.'),
        'adjustment': (FuelStockAdjustmentForm, 'Record stock adjustment', 'Authorized adjustments (gain, loss, evaporation, calibration, transfer) adjust the calculated book stock with an audit trail. Requires supervisor or owner authorization.'),
    }
    if kind not in configs:
        from django.http import Http404
        raise Http404
    cls, title, guidance = configs[kind]
    form = cls(request.POST or None, initial={'date': timezone.localdate()})
    if request.method == 'POST' and form.is_valid():
        try:
            save_stock_entry(kind, form.cleaned_data, request.user)
        except ValidationError as exc:
            form.add_error(None, '; '.join(exc.messages))
        except IntegrityError:
            form.add_error(None, 'This stock record already exists. Refresh and check the saved records.')
        else:
            messages.success(request, 'Tank stock entry saved.')
            return redirect('tank_stock')
    return render(request, 'pump/ledger_form.html', {
        'page_name': 'Tank stock',
        'title': title,
        'description': 'Stock belongs only to the current organisation.',
        'back_url': 'tank_stock',
        'form': form,
        'guidance': guidance,
        'button': 'Save stock entry',
    })


@login_required
def daily_closing(request):
    from django import forms
    from .reports import daily_report
    class DateFilter(forms.Form):
        date=forms.DateField(widget=forms.DateInput(attrs={'type':'date'}))
        def clean_date(self):
            date=self.cleaned_data['date']
            if date>timezone.localdate():
                raise forms.ValidationError('Choose today or a past business date.')
            return date
    last=latest_shift()
    form=DateFilter(request.GET or {'date':last.date if last else timezone.localdate()})
    context={'page_name':'Daily closing','date_form':form}
    if form.is_valid():
        context.update(daily_report(form.cleaned_data['date']))
    return render(request,'pump/daily_closing.html',context,status=200 if form.is_valid() else 400)


@login_required
def shift_workspace(request):
    last = latest_shift()
    data = None
    if request.GET:
        data = request.GET.copy()
        if ('date' in data or 'shift_number' in data) and not data.get('shift'):
            d = data.get('date')
            s_num = data.get('shift_number')
            if d and s_num:
                s_obj = Shift.objects.filter(date=d, number=s_num).first()
                if s_obj:
                    data['shift'] = s_obj.pk
    elif last:
        data = {'date': str(last.date), 'shift_number': last.number, 'shift': last.pk}

    form = HandoverShiftForm(data)
    shift = None
    rows = []
    total = Decimal('0.00')
    pending = 0
    total_litres = Decimal('0.000')
    petrol_litres = Decimal('0.000')
    diesel_litres = Decimal('0.000')
    total_collected = Decimal('0.00')
    total_cash_submitted = Decimal('0.00')
    total_drivetrack = Decimal('0.00')
    readings_count = 0
    receipts = {}

    if form.is_valid():
        shift = form.cleaned_data['shift']
        readings_count = shift.readings.count()
        total_litres = sum((r.litres_sold for r in shift.readings.all()), Decimal('0.000'))
        petrol_litres = sum((r.litres_sold for r in shift.readings.filter(nozzle__tank__fuel='PETROL')), Decimal('0.000'))
        diesel_litres = sum((r.litres_sold for r in shift.readings.filter(nozzle__tank__fuel='DIESEL')), Decimal('0.000'))

        ids = set(shift.readings.exclude(salesperson=None).values_list('salesperson_id', flat=True))
        ids.update(shift.lube_sales.values_list('salesperson_id', flat=True))
        receipts = {h.salesperson_id: h for h in shift.handovers.select_related('submitted_to')}

        for person in Salesperson.objects.filter(pk__in=ids).order_by('name'):
            row = {'person': person, 'receipt': receipts.get(person.pk)}
            try:
                summary = staff_shift_sales(shift, person)
                adjustments = handover_adjustments(shift, person)
                row['sales'] = summary
                row['credit'] = adjustments['totals']['credit_sales']
                row['expenses'] = adjustments['totals']['expenses']
                total += summary['amount']
            except ValidationError:
                row['unavailable'] = True
            if not row['receipt']:
                pending += 1
            rows.append(row)

        total_collected = sum((h.total_collections for h in receipts.values()), Decimal('0.00'))
        total_cash_submitted = sum((h.cash_received for h in receipts.values()), Decimal('0.00'))
        total_drivetrack = sum((h.drivetrack_plus for h in receipts.values()), Decimal('0.00'))

    is_balanced = (pending == 0 and len(rows) > 0 and all(h.status == 'Balanced' for h in receipts.values()))

    context = {
        'page_name': 'Shift Operations Hub',
        'shift_form': form,
        'shift': shift,
        'work_rows': rows,
        'workspace_total': total,
        'pending_count': pending,
        'total_litres': total_litres,
        'petrol_litres': petrol_litres,
        'diesel_litres': diesel_litres,
        'total_collected': total_collected,
        'total_cash_submitted': total_cash_submitted,
        'total_drivetrack': total_drivetrack,
        'readings_count': readings_count,
        'is_balanced': is_balanced,
        'recent_shifts': Shift.objects.order_by('-date', '-number')[:15],
        'workspace_discounts': shift.discounts.select_related('salesperson', 'recorded_by').all() if shift else []
    }
    return render(request, 'pump/shift_workspace.html', context)


@login_required
def update_fuel_prices(request):
    if request.method == 'POST':
        date_str = request.POST.get('date')
        petrol_str = request.POST.get('petrol_price', '').strip()
        diesel_str = request.POST.get('diesel_price', '').strip()
        next_url = request.POST.get('next') or request.META.get('HTTP_REFERER') or '/'

        try:
            target_date = datetime.date.fromisoformat(date_str) if date_str else timezone.localdate()
        except (ValueError, TypeError):
            target_date = timezone.localdate()

        from .close_guards import validate_not_closed
        try:
            validate_not_closed(target_date)
        except ValidationError as e:
            messages.error(request, str(e.messages[0] if hasattr(e, 'messages') else e))
            return redirect(next_url)

        existing_shifts = Shift.objects.filter(date=target_date)
        first_shift = existing_shifts.first()

        errors = []
        prices_to_save = {}
        for fuel, raw_val in [('PETROL', petrol_str), ('DIESEL', diesel_str)]:
            try:
                val = Decimal(raw_val)
                if val <= Decimal('0'):
                    errors.append(f'{fuel.title()} price must be positive.')
                elif val > Decimal('9999.999'):
                    errors.append(f'{fuel.title()} price exceeds maximum allowable limit.')
                else:
                    prices_to_save[fuel] = val
            except (InvalidOperation, ValueError):
                errors.append(f'Enter a valid numeric price for {fuel.title()}.')

        if errors:
            for err in errors:
                messages.error(request, err)
            return redirect(next_url)

        for fuel, val in prices_to_save.items():
            existing = DailyFuelPrice.objects.filter(date=target_date, fuel=fuel).first()
            if existing and first_shift and existing.price_per_litre != val:
                errors.append(f'Cannot change {fuel.title()} price for {target_date} because shift readings were already recorded at Rs {existing.price_per_litre}/L.')

        if errors:
            for err in errors:
                messages.error(request, err)
            return redirect(next_url)

        with transaction.atomic():
            prev_shift = latest_shift()
            active_next_date = next_slot(prev_shift)[0] if prev_shift else timezone.localdate()
            today = timezone.localdate()

            for fuel, val in prices_to_save.items():
                DailyFuelPrice.objects.update_or_create(date=target_date, fuel=fuel, defaults={'price_per_litre': val})

                # Ensure active upcoming shift receives the new price
                if not Shift.objects.filter(date=active_next_date).exists():
                    DailyFuelPrice.objects.update_or_create(date=active_next_date, fuel=fuel, defaults={'price_per_litre': val})

                # Ensure today receives the new price if no shifts are recorded on today
                if not Shift.objects.filter(date=today).exists():
                    DailyFuelPrice.objects.update_or_create(date=today, fuel=fuel, defaults={'price_per_litre': val})

                # Auto carry-forward: synchronize any intermediate/future unshifted dates
                DailyFuelPrice.objects.filter(fuel=fuel, date__gt=target_date).exclude(
                    date__in=Shift.objects.values_list('date', flat=True)
                ).update(price_per_litre=val)

        messages.success(request, f'Fuel rates updated: Petrol ₹{prices_to_save.get("PETROL"):.2f}/L, Diesel ₹{prices_to_save.get("DIESEL"):.2f}/L. Applied to {target_date} and active dashboard.')
        return redirect(next_url)

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        prices = get_effective_fuel_prices()
        return JsonResponse({
            'petrol_price': str(prices.get('petrol_price', '')),
            'diesel_price': str(prices.get('diesel_price', '')),
            'date': timezone.localdate().isoformat()
        })

    return redirect('/')
