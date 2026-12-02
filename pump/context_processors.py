import datetime
from decimal import Decimal
from django.conf import settings
from django.utils import timezone

def station(request):
    is_prod = getattr(settings, 'PUMP_ENVIRONMENT', 'local') == 'production'
    from .services import get_effective_fuel_prices
    from .views import latest_shift, next_slot

    today = timezone.localdate()
    prev = latest_shift()
    active_date = next_slot(prev)[0] if prev else today

    effective = get_effective_fuel_prices(active_date)
    if not effective or not effective.get('petrol_price'):
        effective = get_effective_fuel_prices(today)
    if not effective or not effective.get('petrol_price'):
        effective = get_effective_fuel_prices()

    return {
        'software_name': 'Pandey Petrol Pump',
        'software_subname': 'Pandey Pump Management',
        'station_name': settings.STATION_NAME,
        'station_code': settings.STATION_CODE,
        'station_links': settings.STATION_LINKS,
        'is_production': is_prod,
        'release_version': 'v1.0.0-rc1',
        'live_petrol_price': effective.get('petrol_price') or Decimal('102.500'),
        'live_diesel_price': effective.get('diesel_price') or Decimal('91.200'),
        'today_date': today,
        'today_date_str': today.isoformat(),
        'active_business_date': active_date,
        'latest_shift_obj': prev,
        'latest_shift_id': prev.pk if prev else None,
    }

