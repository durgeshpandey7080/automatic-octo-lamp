"""JSON REST API endpoints for the Flutter mobile app (Attendant, Manager, Owner)."""
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from . import models as m
from .access import can_manage, role_for
from .owner_dashboard import station_summary
from .stock import stock_summary

TOKEN_SALT = 'pump-mobile-api-v1'
TOKEN_MAX_AGE = 60 * 60 * 24 * 7  # 7 days


def _json_body(request):
    try:
        return json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _issue_token(user):
    signer = signing.TimestampSigner(salt=TOKEN_SALT)
    return signer.sign(str(user.pk))


def _user_from_token(request):
    auth = request.headers.get('Authorization', '')
    if not auth.startswith('Bearer '):
        return None
    token = auth[7:].strip()
    if not token:
        return None
    signer = signing.TimestampSigner(salt=TOKEN_SALT)
    try:
        user_id = signer.unsign(token, max_age=TOKEN_MAX_AGE)
    except signing.BadSignature:
        return None
    User = get_user_model()
    return User.objects.filter(pk=user_id, is_active=True).first()


def api_auth_required(allowed_roles=None):
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            user = request.user if request.user.is_authenticated else _user_from_token(request)
            if not user:
                return JsonResponse({'detail': 'Authentication credentials were not provided or are invalid.'}, status=401)
            role = role_for(user)
            if role == 'DISABLED':
                return JsonResponse({'detail': 'Account is disabled.'}, status=403)
            if not user.is_superuser:
                access = getattr(user, 'station_access', None)
                if access and access.organisation != settings.STATION_CODE:
                    return JsonResponse({'detail': 'Account does not belong to this station.'}, status=403)
            if allowed_roles and role not in allowed_roles:
                return JsonResponse({'detail': 'Your station role does not permit this action.'}, status=403)
            request.api_user = user
            request.api_role = role
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


def _user_payload(user):
    return {
        'id': user.pk,
        'username': user.username,
        'full_name': user.get_full_name() or user.username,
        'role': role_for(user),
        'station_code': getattr(settings, 'STATION_CODE', 'station1'),
        'station_name': getattr(settings, 'STATION_NAME', 'Fuel Station'),
    }


@csrf_exempt
@require_http_methods(['POST'])
def api_token(request):
    data = _json_body(request)
    if data is None:
        return JsonResponse({'detail': 'Invalid JSON payload.'}, status=400)
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''
    user = authenticate(request, username=username, password=password)
    if not user or not user.is_active:
        return JsonResponse({'detail': 'Invalid username or password.'}, status=401)
    role = role_for(user)
    if role == 'DISABLED':
        return JsonResponse({'detail': 'Account is disabled.'}, status=403)
    if not user.is_superuser:
        access = getattr(user, 'station_access', None)
        if access and access.organisation != settings.STATION_CODE:
            return JsonResponse({'detail': 'Account belongs to another station.'}, status=403)
    return JsonResponse({
        'access': _issue_token(user),
        'user': _user_payload(user),
    })


@require_GET
@api_auth_required()
def api_me(request):
    return JsonResponse(_user_payload(request.api_user))


@require_GET
@api_auth_required(allowed_roles={'OWNER', 'MANAGER', 'LEGACY_MANAGER', 'VIEWER', 'ACCOUNTANT'})
def api_owner_summary(request):
    date_str = request.GET.get('date')
    as_of = timezone.localdate()
    if date_str:
        try:
            as_of = date.fromisoformat(date_str)
        except ValueError:
            return JsonResponse({'detail': 'Invalid date format. Use YYYY-MM-DD.'}, status=400)

    summary = station_summary(as_of)
    tanks = []
    for t in m.Tank.objects.all():
        s = stock_summary(t, as_of)
        est = s['expected'] if s else None
        cap = float(t.capacity_litres)
        est_f = float(est) if est is not None else None
        pct = round((est_f / cap) * 100, 1) if (est_f is not None and cap > 0) else None
        tanks.append({
            'id': t.pk,
            'name': t.name,
            'fuel': t.fuel,
            'fuel_display': t.get_fuel_display(),
            'capacity_litres': str(t.capacity_litres),
            'low_stock_litres': str(t.low_stock_litres),
            'estimated_litres': str(est) if est is not None else None,
            'fill_percent': pct,
            'is_low': bool(est is not None and est <= t.low_stock_litres),
        })
    summary['tanks'] = tanks
    summary['station_code'] = getattr(settings, 'STATION_CODE', 'station1')
    return JsonResponse(summary)


@require_GET
@api_auth_required()
def api_nozzles(request):
    today = timezone.localdate()
    prices = {p.fuel: str(p.price_per_litre) for p in m.DailyFuelPrice.objects.filter(date=today)}
    nozzles = []
    for n in m.Nozzle.objects.select_related('tank').all():
        last_reading = m.Reading.objects.filter(nozzle=n).order_by('-shift__date', '-shift__number').first()
        nozzles.append({
            'id': n.pk,
            'number': n.number,
            'tank_id': n.tank_id,
            'tank_name': n.tank.name,
            'fuel': n.tank.fuel,
            'fuel_display': n.tank.get_fuel_display(),
            'last_closing_litres': str(last_reading.closing_litres) if last_reading else '0.000',
            'last_closing_rupees': str(last_reading.closing_rupees) if (last_reading and last_reading.closing_rupees is not None) else None,
            'today_price': prices.get(n.tank.fuel),
        })
    return JsonResponse({'date': today.isoformat(), 'nozzles': nozzles})


@csrf_exempt
@require_http_methods(['GET', 'POST'])
@api_auth_required()
def api_shifts(request):
    if request.method == 'GET':
        shifts_qs = m.Shift.objects.all()[:20]
        items = []
        for s in shifts_qs:
            readings_count = s.readings.count()
            handovers_count = m.Handover.objects.filter(shift=s).count()
            items.append({
                'id': s.pk,
                'date': s.date.isoformat(),
                'number': s.number,
                'label': str(s),
                'start_time': s.start_time.isoformat() if s.start_time else None,
                'end_time': s.end_time.isoformat() if s.end_time else None,
                'remarks': s.remarks,
                'readings_count': readings_count,
                'handovers_count': handovers_count,
            })
        return JsonResponse({'shifts': items})

    data = _json_body(request)
    if data is None:
        return JsonResponse({'detail': 'Invalid JSON payload.'}, status=400)
    shift_date = timezone.localdate()
    if data.get('date'):
        try:
            shift_date = date.fromisoformat(data['date'])
        except ValueError:
            return JsonResponse({'detail': 'Invalid date format.'}, status=400)
    try:
        number = int(data.get('number', 1))
    except (TypeError, ValueError):
        return JsonResponse({'detail': 'Shift number must be 1 or 2.'}, status=400)

    shift, created = m.Shift.objects.get_or_create(
        date=shift_date,
        number=number,
        defaults={'remarks': (data.get('remarks') or '').strip()},
    )
    return JsonResponse({
        'id': shift.pk,
        'date': shift.date.isoformat(),
        'number': shift.number,
        'label': str(shift),
        'created': created,
    }, status=201 if created else 200)


@require_GET
@api_auth_required()
def api_shift_detail(request, shift_id):
    shift = m.Shift.objects.filter(pk=shift_id).first()
    if not shift:
        return JsonResponse({'detail': 'Shift not found.'}, status=404)
    readings = []
    for r in shift.readings.select_related('nozzle', 'nozzle__tank', 'salesperson').all():
        readings.append({
            'id': r.pk,
            'nozzle_id': r.nozzle_id,
            'nozzle_number': r.nozzle.number,
            'fuel': r.nozzle.tank.fuel,
            'opening_litres': str(r.opening_litres),
            'closing_litres': str(r.closing_litres),
            'testing_litres': str(r.testing_litres),
            'returned_test_litres': str(r.returned_test_litres),
            'litres_sold': str(r.litres_sold),
            'unit_price': str(r.unit_price) if r.unit_price is not None else None,
            'expected_amount': str(r.expected_amount) if r.expected_amount is not None else None,
            'salesperson': r.salesperson.name if r.salesperson else None,
            'is_rollover': r.is_rollover,
            'remarks': r.remarks,
        })
    return JsonResponse({
        'id': shift.pk,
        'date': shift.date.isoformat(),
        'number': shift.number,
        'label': str(shift),
        'remarks': shift.remarks,
        'readings': readings,
    })


@csrf_exempt
@require_http_methods(['POST'])
@api_auth_required(allowed_roles={'OWNER', 'MANAGER', 'LEGACY_MANAGER', 'CASHIER', 'LEGACY_CASHIER'})
@transaction.atomic
def api_readings_create(request):
    data = _json_body(request)
    if data is None:
        return JsonResponse({'detail': 'Invalid JSON payload.'}, status=400)
    try:
        shift = m.Shift.objects.get(pk=data['shift_id'])
        nozzle = m.Nozzle.objects.select_related('tank').get(pk=data['nozzle_id'])
        opening_litres = Decimal(str(data['opening_litres']))
        closing_litres = Decimal(str(data['closing_litres']))
        testing_litres = Decimal(str(data.get('testing_litres', '0.000')))
        returned_test_litres = Decimal(str(data.get('returned_test_litres', '0.000')))
    except (KeyError, TypeError, InvalidOperation, m.Shift.DoesNotExist, m.Nozzle.DoesNotExist) as exc:
        return JsonResponse({'detail': f'Invalid reading input: {exc}'}, status=400)

    unit_price = data.get('unit_price')
    if unit_price is not None and str(unit_price).strip() != '':
        try:
            unit_price = Decimal(str(unit_price))
        except InvalidOperation:
            return JsonResponse({'detail': 'Invalid unit_price.'}, status=400)
    else:
        daily = m.DailyFuelPrice.objects.filter(date=shift.date, fuel=nozzle.tank.fuel).first()
        unit_price = daily.price_per_litre if daily else None

    salesperson = None
    if data.get('salesperson_id'):
        salesperson = m.Salesperson.objects.filter(pk=data['salesperson_id']).first()

    is_rollover = bool(data.get('is_rollover', False))
    meter_max_capacity = None
    if data.get('meter_max_capacity') not in (None, ''):
        try:
            meter_max_capacity = Decimal(str(data['meter_max_capacity']))
        except InvalidOperation:
            return JsonResponse({'detail': 'Invalid meter_max_capacity.'}, status=400)

    reading, created = m.Reading.objects.get_or_create(
        shift=shift,
        nozzle=nozzle,
        defaults={
            'opening_litres': opening_litres,
            'closing_litres': closing_litres,
            'testing_litres': testing_litres,
            'returned_test_litres': returned_test_litres,
            'unit_price': unit_price,
            'salesperson': salesperson,
            'is_rollover': is_rollover,
            'meter_max_capacity': meter_max_capacity,
            'rollover_reason': (data.get('rollover_reason') or '').strip(),
            'remarks': (data.get('remarks') or '').strip(),
        },
    )
    if not created:
        if not can_manage(request.api_user):
            return JsonResponse({'detail': 'Reading already exists for this nozzle and shift. Contact a manager to edit.'}, status=403)
        reading.opening_litres = opening_litres
        reading.closing_litres = closing_litres
        reading.testing_litres = testing_litres
        reading.returned_test_litres = returned_test_litres
        reading.unit_price = unit_price
        reading.salesperson = salesperson
        reading.is_rollover = is_rollover
        reading.meter_max_capacity = meter_max_capacity
        reading.rollover_reason = (data.get('rollover_reason') or '').strip()
        reading.remarks = (data.get('remarks') or '').strip()

    try:
        reading.full_clean()
        reading.save()
    except ValidationError as exc:
        return JsonResponse({'detail': 'Validation failed.', 'errors': exc.message_dict if hasattr(exc, 'message_dict') else exc.messages}, status=400)

    return JsonResponse({
        'id': reading.pk,
        'shift_id': reading.shift_id,
        'nozzle_id': reading.nozzle_id,
        'litres_sold': str(reading.litres_sold),
        'expected_amount': str(reading.expected_amount) if reading.expected_amount is not None else None,
        'created': created,
    }, status=201 if created else 200)


@require_GET
@api_auth_required()
def api_tanks(request):
    today = timezone.localdate()
    tanks = []
    for t in m.Tank.objects.all():
        s = stock_summary(t, today)
        latest_dip = m.TankDip.objects.filter(tank=t).order_by('-shift__date', '-pk').first()
        tanks.append({
            'id': t.pk,
            'name': t.name,
            'fuel': t.fuel,
            'fuel_display': t.get_fuel_display(),
            'capacity_litres': str(t.capacity_litres),
            'low_stock_litres': str(t.low_stock_litres),
            'expected_litres': str(s['expected']) if s else None,
            'latest_dip_litres': str(latest_dip.physical_litres) if latest_dip else None,
            'latest_dip_date': latest_dip.shift.date.isoformat() if latest_dip else None,
        })
    return JsonResponse({'tanks': tanks})


@csrf_exempt
@require_http_methods(['POST'])
@api_auth_required(allowed_roles={'OWNER', 'MANAGER', 'LEGACY_MANAGER'})
@transaction.atomic
def api_tank_dips_create(request):
    data = _json_body(request)
    if data is None:
        return JsonResponse({'detail': 'Invalid JSON payload.'}, status=400)
    try:
        tank = m.Tank.objects.get(pk=data['tank_id'])
        shift = m.Shift.objects.get(pk=data['shift_id'])
        physical_litres = Decimal(str(data['physical_litres']))
    except (KeyError, TypeError, InvalidOperation, m.Tank.DoesNotExist, m.Shift.DoesNotExist) as exc:
        return JsonResponse({'detail': f'Invalid tank dip input: {exc}'}, status=400)

    summary = stock_summary(tank, shift.date)
    expected_litres = summary['expected'] if summary else Decimal('0.000')
    dip, created = m.TankDip.objects.update_or_create(
        tank=tank,
        shift=shift,
        defaults={
            'physical_litres': physical_litres,
            'expected_litres': expected_litres,
            'notes': (data.get('notes') or '').strip(),
            'recorded_by': request.api_user,
        },
    )
    return JsonResponse({
        'id': dip.pk,
        'tank_id': dip.tank_id,
        'shift_id': dip.shift_id,
        'physical_litres': str(dip.physical_litres),
        'expected_litres': str(dip.expected_litres),
        'variance': str(dip.variance),
        'created': created,
    }, status=201 if created else 200)


@require_GET
@api_auth_required()
def api_debtors(request):
    q = (request.GET.get('q') or '').strip().lower()
    debtors = []
    for d in m.Debtor.objects.filter(active=True).prefetch_related('transactions'):
        if q and q not in d.name.lower() and q not in d.phone.lower():
            continue
        debtors.append({
            'id': d.pk,
            'name': d.name,
            'phone': d.phone,
            'balance': str(d.balance),
        })
    salespersons = [{'id': sp.pk, 'name': sp.name} for sp in m.Salesperson.objects.filter(active=True)]
    return JsonResponse({'debtors': debtors, 'salespersons': salespersons})


@csrf_exempt
@require_http_methods(['POST'])
@api_auth_required(allowed_roles={'OWNER', 'MANAGER', 'LEGACY_MANAGER', 'CASHIER', 'LEGACY_CASHIER'})
@transaction.atomic
def api_debtor_slips_create(request):
    from .numbering import document_number
    data = _json_body(request)
    if data is None:
        return JsonResponse({'detail': 'Invalid JSON payload.'}, status=400)
    try:
        debtor = m.Debtor.objects.get(pk=data['debtor_id'])
        shift = m.Shift.objects.get(pk=data['shift_id'])
        salesperson = m.Salesperson.objects.get(pk=data['salesperson_id'])
        amount = Decimal(str(data['amount']))
    except (KeyError, TypeError, InvalidOperation, m.Debtor.DoesNotExist, m.Shift.DoesNotExist, m.Salesperson.DoesNotExist) as exc:
        return JsonResponse({'detail': f'Invalid credit slip input: {exc}'}, status=400)

    quantity = None
    if data.get('quantity') not in (None, ''):
        try:
            quantity = Decimal(str(data['quantity']))
        except InvalidOperation:
            return JsonResponse({'detail': 'Invalid quantity.'}, status=400)

    tx = m.DebtorTransaction(
        debtor=debtor,
        kind='SALE',
        date=shift.date,
        amount=amount,
        reference=(data.get('reference') or '').strip() or document_number('CS'),
        shift=shift,
        salesperson=salesperson,
        vehicle_number=(data.get('vehicle_number') or '').strip(),
        fuel_product=(data.get('fuel_product') or '').strip(),
        quantity=quantity,
        notes=(data.get('notes') or '').strip(),
        recorded_by=request.api_user,
    )
    try:
        tx.full_clean()
        tx.save()
    except ValidationError as exc:
        return JsonResponse({'detail': 'Validation failed.', 'errors': exc.message_dict if hasattr(exc, 'message_dict') else exc.messages}, status=400)

    return JsonResponse({
        'id': tx.pk,
        'reference': tx.reference,
        'debtor_id': tx.debtor_id,
        'amount': str(tx.amount),
    }, status=201)
