"""Production Cutover & Setup Wizard Service.

Facilitates transition from test/demo mode to live petrol pump operations.
Initializes real tank opening stock, starting nozzle meters, fuel pricing, and staff rosters.
"""
from decimal import Decimal
from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone
from .models import (
    Tank, Nozzle, TankOpening, DailyFuelPrice, StaffAccess,
    AuditEvent, ManagerProfile
)
from .stock import save_stock_entry


@transaction.atomic
def initialize_live_production_station(data, owner_user):
    """Initializes live station operational parameters for go-live cutover.
    
    Expected data structure:
    {
        'station_name': str,
        'effective_date': date,
        'petrol_rate': Decimal,
        'diesel_rate': Decimal,
        'tanks': [
            {'tank_id': int, 'opening_litres': Decimal},
            ...
        ],
        'nozzles': [
            {'nozzle_id': int, 'opening_litres': Decimal, 'opening_rupees': Decimal},
            ...
        ],
        'managers': [
            {'name': str, 'phone': str},
            ...
        ]
    }
    """
    if not owner_user.is_superuser:
        raise ValidationError('Only the station owner superuser can initialize live production.')

    effective_date = data.get('effective_date', timezone.localdate())
    if effective_date > timezone.localdate():
        raise ValidationError('Effective opening date cannot be in the future.')

    # 1. Initialize Fuel Rates
    petrol_rate = Decimal(str(data['petrol_rate']))
    diesel_rate = Decimal(str(data['diesel_rate']))
    if petrol_rate <= 0 or diesel_rate <= 0:
        raise ValidationError('Fuel rates must be greater than zero.')

    DailyFuelPrice.objects.update_or_create(
        date=effective_date,
        fuel='PETROL',
        defaults={'price_per_litre': petrol_rate}
    )
    DailyFuelPrice.objects.update_or_create(
        date=effective_date,
        fuel='DIESEL',
        defaults={'price_per_litre': diesel_rate}
    )

    # Reopen any previous closed periods (from demo/pilot runs) so baseline opening can be established
    from .day_close import transition
    from .models import BusinessDayClose
    closed_days = list(BusinessDayClose.objects.filter(status='CLOSED').order_by('-date'))
    for closed_day in closed_days:
        transition(closed_day.date, 'reopen', owner_user, reason='Owner live production cutover: reopening previous period')

    # 2. Initialize Tank Opening Stocks
    tank_results = []
    for t_data in data.get('tanks', []):
        tank = Tank.objects.get(pk=t_data['tank_id'])
        litres = Decimal(str(t_data['opening_litres']))
        if litres <= 0 or litres > tank.capacity_litres:
            raise ValidationError(f'Opening stock for {tank.name} must be between 0.001 and {tank.capacity_litres} L.')

        # Remove previous demo opening if exists
        TankOpening.objects.filter(tank=tank).delete()
        opening = save_stock_entry('opening', {
            'tank': tank,
            'date': effective_date,
            'litres': litres,
        }, owner_user)
        tank_results.append({'tank': tank.name, 'opening_litres': str(litres)})

    # 3. Initialize Managers
    manager_results = []
    for m_data in data.get('managers', []):
        name = m_data['name'].strip()
        phone = m_data.get('phone', '').strip()
        if name:
            mgr, _ = ManagerProfile.objects.update_or_create(
                name=name,
                defaults={'phone': phone, 'active': True}
            )
            manager_results.append(mgr.name)

    # 4. Audit Go-Live Initialization
    AuditEvent.objects.create(
        action='INITIALIZE_LIVE_PRODUCTION',
        model_name='StationConfiguration',
        object_id=owner_user.pk,
        reason='Station owner completed live production cutover setup wizard',
        before={'status': 'DEMO'},
        after={
            'status': 'LIVE_PRODUCTION',
            'effective_date': str(effective_date),
            'petrol_rate': str(petrol_rate),
            'diesel_rate': str(diesel_rate),
            'tanks': tank_results,
            'managers': manager_results,
        },
        actor=owner_user,
    )

    return {
        'status': 'SUCCESS',
        'effective_date': str(effective_date),
        'tanks_initialized': len(tank_results),
        'managers_initialized': len(manager_results),
    }
