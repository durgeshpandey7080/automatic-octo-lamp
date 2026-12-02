"""Physical Digital Twin & Spatial Telemetry Cockpit (Option 3).
Maps physical underground tanks, fuel pipelines, dispensers, and cash vaults in real-time.
"""
from decimal import Decimal
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils import timezone
from .models import Tank, Nozzle, Reading, TankDip, MoneyAccount, DigitalCollection, Handover
from .stock import stock_summary
from .money_book import statement

ZERO = Decimal('0.000')

@login_required
def digital_twin(request):
    as_of = timezone.localdate()
    
    # 1. Underground Storage Tanks (UST)
    tanks_data = []
    for tank in Tank.objects.all().order_by('pk'):
        summary = stock_summary(tank)
        stock = summary['expected'] if summary else Decimal('0.000')
        cap = tank.capacity_litres or Decimal('20000')
        fill_pct = min(max(float((stock / cap) * 100), 0.0), 100.0) if cap > 0 else 0.0
        latest_dip = tank.dips.select_related('shift').first()
        is_low = stock <= (tank.low_stock_litres or Decimal('2000'))
        
        tanks_data.append({
            'obj': tank,
            'id': tank.pk,
            'name': tank.name,
            'fuel': tank.fuel,
            'capacity': cap,
            'stock': stock,
            'fill_pct': round(fill_pct, 1),
            'threshold': tank.low_stock_litres or Decimal('2000'),
            'is_low': is_low,
            'status': 'CRITICAL' if is_low else 'OPTIMAL',
            'latest_dip': latest_dip.physical_litres if latest_dip else None,
            'dip_date': latest_dip.shift.date if latest_dip and latest_dip.shift else None,
            'dip_variance': latest_dip.variance if latest_dip and latest_dip.variance is not None else None,
        })

    # 2. Dispensers & Nozzles (MPD)
    nozzles_data = []
    for nozzle in Nozzle.objects.select_related('tank').order_by('number'):
        latest_reading = Reading.objects.filter(nozzle=nozzle).select_related('salesperson', 'shift').order_by('-shift__date', '-shift__number').first()
        is_today = latest_reading and latest_reading.shift.date == as_of
        litres_today = (latest_reading.closing_litres - latest_reading.opening_litres) if is_today else Decimal('0.000')
        
        nozzles_data.append({
            'obj': nozzle,
            'number': nozzle.number,
            'tank_name': nozzle.tank.name,
            'fuel': nozzle.tank.fuel,
            'salesperson': latest_reading.salesperson.name if latest_reading and latest_reading.salesperson else 'Unassigned',
            'opening_litres': latest_reading.opening_litres if latest_reading else Decimal('0.000'),
            'closing_litres': latest_reading.closing_litres if latest_reading else Decimal('0.000'),
            'litres_today': litres_today,
            'unit_price': latest_reading.unit_price if latest_reading else Decimal('0.00'),
            'status': 'FLOWING' if is_today else 'STANDBY',
            'shift_num': latest_reading.shift.number if latest_reading else None,
        })

    # 3. Financial Vault & Settlement Node
    cash_accounts = list(MoneyAccount.objects.filter(kind='CASH', opening_date__lte=as_of))
    bank_accounts = list(MoneyAccount.objects.filter(kind='BANK', opening_date__lte=as_of))
    cash_balance = sum((statement(a, a.opening_date, as_of)['balance'] for a in cash_accounts), Decimal('0.00'))
    bank_balance = sum((statement(a, a.opening_date, as_of)['balance'] for a in bank_accounts), Decimal('0.00'))
    
    today_digital = DigitalCollection.objects.filter(shift__date=as_of, voided=False)
    digital_total = sum((c.amount for c in today_digital), Decimal('0.00'))
    
    handovers = Handover.objects.filter(shift__date=as_of)
    shortages = sum((-h.variance for h in handovers if h.variance < 0), Decimal('0.00'))

    vault_data = {
        'cash_balance': cash_balance,
        'bank_balance': bank_balance,
        'digital_total': digital_total,
        'shortages_today': shortages,
        'collections_count': today_digital.count(),
        'handovers_count': handovers.count(),
    }

    context = {
        'page_name': 'Physical Digital Twin',
        'as_of': as_of,
        'tanks': tanks_data,
        'nozzles': nozzles_data,
        'vault': vault_data,
    }
    return render(request, 'pump/digital_twin.html', context)
