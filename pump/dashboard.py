from datetime import timedelta
from decimal import Decimal
from .models import ShiftDiscount, Shift, Reading, LubeSale, OtherIncome, Handover, Tank
from .stock import stock_summary

ZERO=Decimal('0')
def dashboard_graphics(end):
    start=end-timedelta(days=6)
    days={start+timedelta(days=i):{'date':start+timedelta(days=i),'petrol':ZERO,'diesel':ZERO,'revenue':ZERO,'shifts':0,'partial':False} for i in range(7)}
    for shift in Shift.objects.filter(date__gte=start,date__lte=end):days[shift.date]['shifts']+=1
    for row in Reading.objects.filter(shift__date__gte=start,shift__date__lte=end).select_related('shift','nozzle__tank'):
        day=days[row.shift.date];day[row.nozzle.tank.fuel.lower()]+=row.litres_sold
        if row.expected_amount is None:day['partial']=True
        else:day['revenue']+=row.expected_amount
    for sale in LubeSale.objects.filter(shift__date__gte=start,shift__date__lte=end).select_related('shift'):days[sale.shift.date]['revenue']+=sale.amount
    for income in OtherIncome.objects.filter(shift__date__gte=start,shift__date__lte=end,voided=False).select_related('shift'):days[income.shift.date]['revenue']+=income.amount
    for discount in ShiftDiscount.objects.filter(shift__date__gte=start,shift__date__lte=end,voided=False).select_related('shift'):days[discount.shift.date]['revenue']-=discount.amount
    volume_max=max([max(d['petrol'],d['diesel']) for d in days.values()]+[ZERO])
    revenue_max=max([d['revenue'] for d in days.values()]+[ZERO])
    for d in days.values():
        d['petrol_height']=d['petrol']/volume_max*100 if volume_max else ZERO
        d['diesel_height']=d['diesel']/volume_max*100 if volume_max else ZERO
        d['revenue_height']=d['revenue']/revenue_max*100 if revenue_max else ZERO
    receipts=list(Handover.objects.filter(shift__date=end))
    cash_val=sum((h.cash_received for h in receipts),ZERO)
    upi_val=sum((h.paytm_business + h.phonepe_business + h.upi for h in receipts),ZERO)
    card_val=sum((h.card for h in receipts),ZERO)
    drivetrack_val=sum((getattr(h, 'drivetrack_plus', ZERO) for h in receipts),ZERO)
    digital_val=upi_val + card_val + drivetrack_val
    methods=[('cash_received','Cash submitted','cash'),('paytm_business','Paytm Business','paytm'),('phonepe_business','PhonePe Business','phonepe'),('drivetrack_plus','Drive Track Plus','drivetrack'),('card','Card / POS','card'),('upi','Earlier unsplit UPI','legacy')]
    collections=[{'label':label,'value':sum((getattr(h,field) for h in receipts),ZERO),'color':color} for field,label,color in methods]
    collected=sum((c['value'] for c in collections),ZERO)
    for c in collections:c['percent']=c['value']/collected*100 if collected else ZERO
    tanks=[]
    for tank in Tank.objects.all().order_by('fuel','name'):
        stock=stock_summary(tank,end)
        ratio=(stock['expected']/tank.capacity_litres*100) if stock else None
        tanks.append({'tank':tank,'stock':stock,'percent':ratio,
            'fill':min(Decimal('100'),max(ZERO,ratio)) if ratio is not None else ZERO,
            'low':stock is not None and stock['expected']<=tank.low_stock_litres})
    return {'graph_days':list(days.values()),'volume_max':volume_max,'revenue_max':revenue_max,
        'has_graph_data':any(d['shifts'] for d in days.values()),
        'graph_start':start,'graph_end':end,'collection_parts':collections,'collected_total':collected,
        'cash_collected':cash_val,'digital_collected':digital_val,'upi_collected':upi_val,'card_collected':card_val,
        'collection_receipts':len(receipts),'tank_graphics':tanks}
