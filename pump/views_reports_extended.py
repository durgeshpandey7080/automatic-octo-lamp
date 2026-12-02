"""
Extended Operational & Financial Reports Suite for Pandey Pump OS:
1. Monthly / Custom Date-Range Sales Summary Report (with Print, PDF, Excel)
2. Customer Monthly Fleet Invoice / Bill Statement (with Print, PDF)
3. Tank Stock Loss / Gain & Evaporation Register (with Print, PDF)
"""
import io
import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, Http404
from django.shortcuts import render, get_object_or_404
from django.utils import timezone
from django.db.models import Sum, Q, F

from .models import (
    Shift, Reading, DailyFuelPrice, Tank, Nozzle,
    Debtor, DebtorTransaction, TankDip, TankOpening,
    FuelDelivery, LubeSale, Salesperson, Expense
)

ZERO = Decimal('0.00')
ZERO_LITRE = Decimal('0.000')


def _get_date_range(request):
    """
    Parses start_date and end_date from request.GET.
    Defaults to the month of the latest shift (or current wall-clock month).
    """
    today = timezone.localdate()
    start_str = request.GET.get('start_date')
    end_str = request.GET.get('end_date')

    default_ref_date = today
    if not start_str and not end_str:
        latest = Shift.objects.order_by('-date').first()
        if latest and latest.date:
            default_ref_date = latest.date

    if start_str:
        try:
            start_date = datetime.date.fromisoformat(start_str)
        except ValueError:
            start_date = default_ref_date.replace(day=1)
    else:
        start_date = default_ref_date.replace(day=1)

    if end_str:
        try:
            end_date = datetime.date.fromisoformat(end_str)
        except ValueError:
            end_date = default_ref_date
    else:
        end_date = default_ref_date

    if start_date > end_date:
        start_date, end_date = end_date, start_date

    return start_date, end_date


# ==============================================================================
# 1. SALES SUMMARY REPORT (Date-Range & Monthly)
# ==============================================================================

def _build_sales_summary_context(request):
    start_date, end_date = _get_date_range(request)

    shifts = list(Shift.objects.filter(
        date__gte=start_date, date__lte=end_date
    ).order_by('date', 'number'))

    shift_ids = [s.id for s in shifts]

    # Pre-fetch readings and lubes in one query
    readings = list(Reading.objects.filter(
        shift_id__in=shift_ids
    ).select_related('shift', 'nozzle__tank'))

    lubes = list(LubeSale.objects.filter(
        shift_id__in=shift_ids
    ).select_related('shift', 'product'))

    # Pre-fetch fuel prices for date range fallback
    fuel_prices = {}
    for p in DailyFuelPrice.objects.filter(date__gte=start_date, date__lte=end_date):
        fuel_prices[(p.date, p.fuel)] = p.price_per_litre

    # Group by date
    days_data = {}
    curr = start_date
    while curr <= end_date:
        days_data[curr] = {
            'date': curr,
            'shifts_count': 0,
            'ms_litres': ZERO_LITRE,
            'ms_amount': ZERO,
            'hsd_litres': ZERO_LITRE,
            'hsd_amount': ZERO,
            'lube_amount': ZERO,
            'testing_litres': ZERO_LITRE,
            'gross_total': ZERO,
        }
        curr += datetime.timedelta(days=1)

    for s in shifts:
        if s.date in days_data:
            days_data[s.date]['shifts_count'] += 1

    for r in readings:
        d = r.shift.date
        if d not in days_data:
            continue
        fuel = r.nozzle.tank.fuel
        litres = r.litres_sold or ZERO_LITRE
        amt = r.expected_amount
        if amt is None:
            price = r.unit_price or fuel_prices.get((d, fuel), ZERO)
            amt = (litres * price).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

        days_data[d]['testing_litres'] += (r.testing_litres or ZERO_LITRE)

        if fuel == 'PETROL':
            days_data[d]['ms_litres'] += litres
            days_data[d]['ms_amount'] += amt
        elif fuel == 'DIESEL':
            days_data[d]['hsd_litres'] += litres
            days_data[d]['hsd_amount'] += amt

    for l in lubes:
        d = l.shift.date
        if d in days_data:
            days_data[d]['lube_amount'] += (l.amount or ZERO)

    # Compute row totals
    day_rows = []
    total_ms_litres = ZERO_LITRE
    total_ms_amount = ZERO
    total_hsd_litres = ZERO_LITRE
    total_hsd_amount = ZERO
    total_lube_amount = ZERO
    total_gross_turnover = ZERO
    active_days_count = 0

    for d in sorted(days_data.keys()):
        row = days_data[d]
        row['fuel_litres'] = row['ms_litres'] + row['hsd_litres']
        row['fuel_amount'] = row['ms_amount'] + row['hsd_amount']
        row['gross_total'] = row['fuel_amount'] + row['lube_amount']

        if row['shifts_count'] > 0 or row['gross_total'] > 0:
            active_days_count += 1

        day_rows.append(row)

        total_ms_litres += row['ms_litres']
        total_ms_amount += row['ms_amount']
        total_hsd_litres += row['hsd_litres']
        total_hsd_amount += row['hsd_amount']
        total_lube_amount += row['lube_amount']
        total_gross_turnover += row['gross_total']

    total_fuel_litres = total_ms_litres + total_hsd_litres
    total_fuel_amount = total_ms_amount + total_hsd_amount

    avg_daily_litres = (total_fuel_litres / active_days_count) if active_days_count > 0 else ZERO_LITRE
    avg_daily_revenue = (total_gross_turnover / active_days_count) if active_days_count > 0 else ZERO

    return {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_str': start_date.isoformat(),
        'end_date_str': end_date.isoformat(),
        'day_rows': day_rows,
        'total_shifts': len(shifts),
        'active_days_count': active_days_count,
        'total_ms_litres': total_ms_litres,
        'total_ms_amount': total_ms_amount,
        'total_hsd_litres': total_hsd_litres,
        'total_hsd_amount': total_hsd_amount,
        'total_fuel_litres': total_fuel_litres,
        'total_fuel_amount': total_fuel_amount,
        'total_lube_amount': total_lube_amount,
        'total_gross_turnover': total_gross_turnover,
        'avg_daily_litres': avg_daily_litres,
        'avg_daily_revenue': avg_daily_revenue,
        'station_name': getattr(settings, 'STATION_NAME', 'HPCL Petrol Pump'),
        'station_code': getattr(settings, 'STATION_CODE', 'station1'),
        'generated_at': timezone.now(),
        'page_name': 'Sales summary report',
    }


@login_required
def sales_summary_report(request):
    ctx = _build_sales_summary_context(request)
    return render(request, 'pump/report_sales_summary.html', ctx)


@login_required
def sales_summary_print(request):
    ctx = _build_sales_summary_context(request)
    return render(request, 'pump/print_sales_summary.html', ctx)


@login_required
def sales_summary_pdf(request):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    ctx = _build_sales_summary_context(request)
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=landscape(A4),
        leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'RepTitle', parent=styles['Heading1'],
        fontSize=16, leading=20, textColor=colors.HexColor('#0F172A'), fontName='Helvetica-Bold'
    )
    subtitle_style = ParagraphStyle(
        'RepSub', parent=styles['Normal'],
        fontSize=9, leading=12, textColor=colors.HexColor('#475569')
    )
    th_style = ParagraphStyle(
        'RepTH', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.white, fontName='Helvetica-Bold', alignment=1
    )
    td_style = ParagraphStyle(
        'RepTD', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#1E293B')
    )
    td_num = ParagraphStyle(
        'RepTDNum', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#1E293B'), alignment=2
    )
    td_bold_num = ParagraphStyle(
        'RepTDBoldNum', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#0F172A'), fontName='Helvetica-Bold', alignment=2
    )

    story = [
        Paragraph(f"{ctx['station_name']} — Monthly / Date-Range Sales Summary", title_style),
        Paragraph(f"Period: {ctx['start_date'].strftime('%d/%m/%Y')} to {ctx['end_date'].strftime('%d/%m/%Y')} | Generated: {ctx['generated_at'].strftime('%d/%m/%Y %H:%M')}", subtitle_style),
        Spacer(1, 12),
    ]

    # KPI summary box
    kpi_data = [
        [
            Paragraph(f"<b>Petrol (MS):</b> {ctx['total_ms_litres']:.3f} L<br/>₹ {ctx['total_ms_amount']:,.2f}", td_style),
            Paragraph(f"<b>Diesel (HSD):</b> {ctx['total_hsd_litres']:.3f} L<br/>₹ {ctx['total_hsd_amount']:,.2f}", td_style),
            Paragraph(f"<b>Total Fuel:</b> {ctx['total_fuel_litres']:.3f} L<br/>₹ {ctx['total_fuel_amount']:,.2f}", td_style),
            Paragraph(f"<b>Lube Sales:</b><br/>₹ {ctx['total_lube_amount']:,.2f}", td_style),
            Paragraph(f"<b>Gross Turnover:</b><br/><b>₹ {ctx['total_gross_turnover']:,.2f}</b>", td_style),
        ]
    ]
    kpi_table = Table(kpi_data, colWidths=[155, 155, 155, 130, 160])
    kpi_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F1F5F9')),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#CBD5E1')),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E2E8F0')),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(kpi_table)
    story.append(Spacer(1, 12))

    # Daily table
    table_data = [[
        Paragraph('Date', th_style),
        Paragraph('Shifts', th_style),
        Paragraph('MS Litres', th_style),
        Paragraph('MS Amount (₹)', th_style),
        Paragraph('HSD Litres', th_style),
        Paragraph('HSD Amount (₹)', th_style),
        Paragraph('Fuel Vol (L)', th_style),
        Paragraph('Lube (₹)', th_style),
        Paragraph('Total (₹)', th_style),
    ]]

    for r in ctx['day_rows']:
        if r['shifts_count'] == 0 and r['gross_total'] == 0:
            continue
        table_data.append([
            Paragraph(r['date'].strftime('%d/%m/%Y'), td_style),
            Paragraph(str(r['shifts_count']), td_num),
            Paragraph(f"{r['ms_litres']:.3f}", td_num),
            Paragraph(f"{r['ms_amount']:,.2f}", td_num),
            Paragraph(f"{r['hsd_litres']:.3f}", td_num),
            Paragraph(f"{r['hsd_amount']:,.2f}", td_num),
            Paragraph(f"{r['fuel_litres']:.3f}", td_bold_num),
            Paragraph(f"{r['lube_amount']:,.2f}", td_num),
            Paragraph(f"{r['gross_total']:,.2f}", td_bold_num),
        ])

    table_data.append([
        Paragraph('TOTAL', th_style),
        Paragraph(str(ctx['total_shifts']), th_style),
        Paragraph(f"{ctx['total_ms_litres']:.3f}", th_style),
        Paragraph(f"{ctx['total_ms_amount']:,.2f}", th_style),
        Paragraph(f"{ctx['total_hsd_litres']:.3f}", th_style),
        Paragraph(f"{ctx['total_hsd_amount']:,.2f}", th_style),
        Paragraph(f"{ctx['total_fuel_litres']:.3f}", th_style),
        Paragraph(f"{ctx['total_lube_amount']:,.2f}", th_style),
        Paragraph(f"{ctx['total_gross_turnover']:,.2f}", th_style),
    ])

    report_table = Table(table_data, colWidths=[65, 45, 95, 95, 95, 95, 90, 80, 95])
    report_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0F172A')),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#1E293B')),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CBD5E1')),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('ROWBACKGROUNDS', (0, 1), (-1, -2), [colors.white, colors.HexColor('#F8FAFC')]),
    ]))
    story.append(report_table)

    doc.build(story)
    buffer.seek(0)
    response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
    filename = f"sales_summary_{ctx['start_date']}_{ctx['end_date']}.pdf"
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return response


@login_required
def sales_summary_xlsx(request):
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    ctx = _build_sales_summary_context(request)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sales Summary"

    ws['A1'] = f"{ctx['station_name']} — Monthly / Date-Range Sales Summary"
    ws['A1'].font = Font(size=14, bold=True, color="0F172A")
    ws['A2'] = f"Period: {ctx['start_date']} to {ctx['end_date']}"
    ws['A2'].font = Font(size=10, italic=True, color="475569")

    headers = [
        "Date", "Shifts", "MS (Petrol) Litres", "MS Amount (₹)",
        "HSD (Diesel) Litres", "HSD Amount (₹)", "Total Fuel (L)",
        "Lube Sales (₹)", "Gross Turnover (₹)"
    ]
    ws.append([])
    ws.append(headers)

    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    for col in range(1, len(headers) + 1):
        cell = ws.cell(row=4, column=col)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    row_num = 5
    for r in ctx['day_rows']:
        if r['shifts_count'] == 0 and r['gross_total'] == 0:
            continue
        ws.append([
            r['date'].strftime('%Y-%m-%d'),
            r['shifts_count'],
            float(r['ms_litres']),
            float(r['ms_amount']),
            float(r['hsd_litres']),
            float(r['hsd_amount']),
            float(r['fuel_litres']),
            float(r['lube_amount']),
            float(r['gross_total']),
        ])
        row_num += 1

    ws.append([
        "TOTAL",
        ctx['total_shifts'],
        float(ctx['total_ms_litres']),
        float(ctx['total_ms_amount']),
        float(ctx['total_hsd_litres']),
        float(ctx['total_hsd_amount']),
        float(ctx['total_fuel_litres']),
        float(ctx['total_lube_amount']),
        float(ctx['total_gross_turnover']),
    ])
    total_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    total_font = Font(color="FFFFFF", bold=True)
    for col in range(1, len(headers) + 1):
        cell = ws.cell(row=row_num, column=col)
        cell.fill = total_fill
        cell.font = total_font

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    response = HttpResponse(
        output.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f"sales_summary_{ctx['start_date']}_{ctx['end_date']}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


# ==============================================================================
# 2. CUSTOMER MONTHLY FLEET INVOICE / BILL STATEMENT
# ==============================================================================

def _build_customer_statement_context(request):
    debtors = list(Debtor.objects.filter(active=True).order_by('name'))
    debtor_id = request.GET.get('debtor_id')

    selected_debtor = None
    if debtor_id:
        try:
            selected_debtor = Debtor.objects.get(id=int(debtor_id))
        except (Debtor.DoesNotExist, ValueError):
            selected_debtor = None

    if not selected_debtor and debtors:
        selected_debtor = debtors[0]

    start_date, end_date = _get_date_range(request)
    vehicle_filter = request.GET.get('vehicle', '').strip()

    transactions = []
    opening_balance = ZERO
    total_billed_litres = ZERO_LITRE
    total_credit_sales = ZERO
    total_payments_received = ZERO
    closing_balance = ZERO
    vehicle_breakdown = {}

    if selected_debtor:
        # Opening balance before start_date
        past_txs = DebtorTransaction.objects.filter(
            debtor=selected_debtor, date__lt=start_date
        )
        for tx in past_txs:
            if tx.kind in ('SALE', 'OPENING'):
                opening_balance += tx.amount
            elif tx.kind in ('PAYMENT', 'REPAYMENT'):
                opening_balance -= tx.amount
            elif tx.kind == 'ADJUSTMENT':
                opening_balance += tx.signed_amount

        # Period transactions
        period_txs_qs = DebtorTransaction.objects.filter(
            debtor=selected_debtor,
            date__gte=start_date,
            date__lte=end_date
        ).select_related('shift', 'salesperson', 'received_by').order_by('date', 'created_at', 'id')

        if vehicle_filter:
            period_txs_qs = period_txs_qs.filter(vehicle_number__icontains=vehicle_filter)

        running_balance = opening_balance
        for tx in period_txs_qs:
            debit = ZERO
            credit = ZERO

            if tx.kind in ('SALE', 'OPENING'):
                debit = tx.amount
                running_balance += debit
                total_credit_sales += debit
                if tx.quantity:
                    total_billed_litres += tx.quantity
            elif tx.kind in ('PAYMENT', 'REPAYMENT'):
                credit = tx.amount
                running_balance -= credit
                total_payments_received += credit
            elif tx.kind == 'ADJUSTMENT':
                if tx.signed_amount >= 0:
                    debit = tx.signed_amount
                    running_balance += debit
                else:
                    credit = abs(tx.signed_amount)
                    running_balance -= credit

            # Vehicle breakdown tracking
            veh = (tx.vehicle_number or 'Unspecified').upper().strip()
            if veh not in vehicle_breakdown:
                vehicle_breakdown[veh] = {'litres': ZERO_LITRE, 'amount': ZERO, 'trips': 0}
            if debit > 0:
                vehicle_breakdown[veh]['amount'] += debit
                vehicle_breakdown[veh]['litres'] += (tx.quantity or ZERO_LITRE)
                vehicle_breakdown[veh]['trips'] += 1

            transactions.append({
                'tx': tx,
                'date': tx.date,
                'kind': tx.get_kind_display() if hasattr(tx, 'get_kind_display') else tx.kind,
                'vehicle': tx.vehicle_number or '—',
                'payment_method': tx.get_payment_method_display() if tx.payment_method else ('Cash' if tx.kind == 'PAYMENT' else '—'),
                'slip': tx.reference or '—',
                'fuel_product': tx.fuel_product or ('MS/HSD' if tx.kind == 'SALE' else '—'),
                'quantity': tx.quantity,
                'rate': tx.saved_rate,
                'debit': debit,
                'credit': credit,
                'balance': running_balance,
            })

        closing_balance = running_balance

    return {
        'debtors': debtors,
        'selected_debtor': selected_debtor,
        'start_date': start_date,
        'end_date': end_date,
        'start_date_str': start_date.isoformat(),
        'end_date_str': end_date.isoformat(),
        'vehicle_filter': vehicle_filter,
        'opening_balance': opening_balance,
        'transactions': transactions,
        'total_billed_litres': total_billed_litres,
        'total_credit_sales': total_credit_sales,
        'total_payments_received': total_payments_received,
        'closing_balance': closing_balance,
        'vehicle_breakdown': vehicle_breakdown,
        'station_name': getattr(settings, 'STATION_NAME', 'HPCL Petrol Pump'),
        'station_code': getattr(settings, 'STATION_CODE', 'station1'),
        'generated_at': timezone.now(),
        'page_name': 'Customer monthly fleet statement',
    }


@login_required
def customer_statement_report(request):
    ctx = _build_customer_statement_context(request)
    return render(request, 'pump/report_customer_statement.html', ctx)


@login_required
def customer_statement_print(request):
    ctx = _build_customer_statement_context(request)
    return render(request, 'pump/print_customer_statement.html', ctx)


@login_required
def customer_statement_pdf(request):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    ctx = _build_customer_statement_context(request)
    if not ctx['selected_debtor']:
        raise Http404("No debtor selected.")

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'DocTitle', parent=styles['Heading1'],
        fontSize=15, leading=18, textColor=colors.HexColor('#0F172A'), fontName='Helvetica-Bold'
    )
    sub_style = ParagraphStyle(
        'DocSub', parent=styles['Normal'],
        fontSize=8.5, leading=11, textColor=colors.HexColor('#475569')
    )
    th_style = ParagraphStyle(
        'TH', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.white, fontName='Helvetica-Bold', alignment=1
    )
    td_style = ParagraphStyle(
        'TD', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#1E293B')
    )
    td_num = ParagraphStyle(
        'TDNum', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#1E293B'), alignment=2
    )
    td_bold_num = ParagraphStyle(
        'TDBoldNum', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#0F172A'), fontName='Helvetica-Bold', alignment=2
    )

    debtor = ctx['selected_debtor']
    story = [
        Paragraph(f"<b>{ctx['station_name']}</b> — Credit Customer Statement / Fleet Invoice", title_style),
        Paragraph(f"Customer: <b>{debtor.name}</b> (Phone: {debtor.phone or 'N/A'}) | Period: {ctx['start_date'].strftime('%d/%m/%Y')} to {ctx['end_date'].strftime('%d/%m/%Y')}", sub_style),
        Spacer(1, 10),
    ]

    # Summary box
    summary_data = [
        [
            Paragraph(f"<b>Opening Balance:</b><br/>₹ {ctx['opening_balance']:,.2f}", td_style),
            Paragraph(f"<b>Total Credit Sales:</b><br/>₹ {ctx['total_credit_sales']:,.2f}", td_style),
            Paragraph(f"<b>Total Payments:</b><br/>₹ {ctx['total_payments_received']:,.2f}", td_style),
            Paragraph(f"<b>Billed Fuel:</b><br/>{ctx['total_billed_litres']:.3f} L", td_style),
            Paragraph(f"<b>Net Due Balance:</b><br/><b>₹ {ctx['closing_balance']:,.2f}</b>", td_style),
        ]
    ]
    st = Table(summary_data, colWidths=[110, 110, 110, 105, 110])
    st.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F8FAFC')),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#CBD5E1')),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E2E8F0')),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(st)
    story.append(Spacer(1, 10))

    # Transactions table
    table_data = [[
        Paragraph('Date', th_style),
        Paragraph('Type', th_style),
        Paragraph('Vehicle', th_style),
        Paragraph('Slip/Ref', th_style),
        Paragraph('Litres', th_style),
        Paragraph('Rate (₹)', th_style),
        Paragraph('Debit (₹)', th_style),
        Paragraph('Credit (₹)', th_style),
        Paragraph('Balance (₹)', th_style),
    ]]

    # Row for opening balance
    table_data.append([
        Paragraph(ctx['start_date'].strftime('%d/%m/%Y'), td_style),
        Paragraph('Opening Bal', td_style),
        Paragraph('—', td_style),
        Paragraph('B/F', td_style),
        Paragraph('—', td_num),
        Paragraph('—', td_num),
        Paragraph(f"{ctx['opening_balance']:,.2f}" if ctx['opening_balance'] > 0 else '—', td_num),
        Paragraph(f"{abs(ctx['opening_balance']):,.2f}" if ctx['opening_balance'] < 0 else '—', td_num),
        Paragraph(f"{ctx['opening_balance']:,.2f}", td_bold_num),
    ])

    for row in ctx['transactions']:
        particulars = str(row['payment_method']) if row['credit'] > 0 else str(row['vehicle'])
        table_data.append([
            Paragraph(row['date'].strftime('%d/%m/%Y'), td_style),
            Paragraph(str(row['kind']), td_style),
            Paragraph(particulars, td_style),
            Paragraph(str(row['slip']), td_style),
            Paragraph(f"{row['quantity']:.3f}" if row['quantity'] else '—', td_num),
            Paragraph(f"{row['rate']:.2f}" if row['rate'] else '—', td_num),
            Paragraph(f"{row['debit']:,.2f}" if row['debit'] > 0 else '—', td_num),
            Paragraph(f"{row['credit']:,.2f}" if row['credit'] > 0 else '—', td_num),
            Paragraph(f"{row['balance']:,.2f}", td_bold_num),
        ])

    table_data.append([
        Paragraph('CLOSING', th_style),
        Paragraph('—', th_style),
        Paragraph('—', th_style),
        Paragraph('—', th_style),
        Paragraph(f"{ctx['total_billed_litres']:.3f}", th_style),
        Paragraph('—', th_style),
        Paragraph(f"{ctx['total_credit_sales']:,.2f}", th_style),
        Paragraph(f"{ctx['total_payments_received']:,.2f}", th_style),
        Paragraph(f"{ctx['closing_balance']:,.2f}", th_style),
    ])

    tt = Table(table_data, colWidths=[55, 60, 65, 55, 55, 50, 65, 65, 75])
    tt.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0F172A')),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#1E293B')),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CBD5E1')),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('ROWBACKGROUNDS', (0, 1), (-1, -2), [colors.white, colors.HexColor('#F8FAFC')]),
    ]))
    story.append(tt)
    story.append(Spacer(1, 14))

    # Signature block
    sig_data = [
        [
            Paragraph("Customer Signature / Stamp", td_style),
            Paragraph("For " + ctx['station_name'] + "<br/>Authorized Signatory", ParagraphStyle('R', parent=td_style, alignment=2))
        ]
    ]
    sig_table = Table(sig_data, colWidths=[270, 275])
    sig_table.setStyle(TableStyle([
        ('TOPPADDING', (0, 0), (-1, -1), 20),
    ]))
    story.append(sig_table)

    doc.build(story)
    buffer.seek(0)
    response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
    filename = f"statement_{debtor.name.replace(' ', '_')}_{ctx['start_date']}_{ctx['end_date']}.pdf"
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return response


# ==============================================================================
# 3. TANK STOCK LOSS / GAIN & EVAPORATION REGISTER
# ==============================================================================

def _build_tank_loss_gain_context(request):
    start_date, end_date = _get_date_range(request)
    tanks = list(Tank.objects.all().order_by('name'))
    tank_id = request.GET.get('tank_id')

    selected_tank = None
    if tank_id:
        try:
            selected_tank = Tank.objects.get(id=int(tank_id))
        except (Tank.DoesNotExist, ValueError):
            selected_tank = None

    tanks_to_evaluate = [selected_tank] if selected_tank else tanks

    # OMC Statutory Loss Limits:
    # Petrol (MS) Allowable operational & transit evaporation: 0.59% (0.0059)
    # Diesel (HSD) Allowable limit: 0.15% (0.0015)
    TOLERANCE_LIMITS = {
        'PETROL': Decimal('0.0059'),
        'DIESEL': Decimal('0.0015'),
    }

    report_rows = []
    total_sales_litres = ZERO_LITRE
    total_receipts_litres = ZERO_LITRE
    total_variance_litres = ZERO_LITRE
    excess_loss_days_count = 0

    curr = start_date
    while curr <= end_date:
        for tank in tanks_to_evaluate:
            # 1. Opening stock: from TankOpening on that day, or previous day closing dip
            opening_stock = None
            topening = TankOpening.objects.filter(tank=tank, date=curr).first()
            if topening:
                opening_stock = topening.litres
            else:
                # Find previous dip
                prev_dip = TankDip.objects.filter(
                    tank=tank, shift__date__lt=curr
                ).order_by('-shift__date', '-created_at').first()
                if prev_dip:
                    opening_stock = prev_dip.physical_litres
                else:
                    opening_stock = tank.capacity_litres * Decimal('0.5')  # baseline fallback

            # 2. Receipts / Deliveries on this day
            receipts = FuelDelivery.objects.filter(
                tank=tank, date=curr
            ).aggregate(total=Sum('litres'))['total'] or ZERO_LITRE

            # 3. Meter Sales on this day from attached nozzles
            meter_sales = Reading.objects.filter(
                shift__date=curr, nozzle__tank=tank
            ).aggregate(total=Sum(F('closing_litres') - F('opening_litres') - F('testing_litres')))['total'] or ZERO_LITRE

            # 4. Expected book stock
            book_stock = opening_stock + receipts - meter_sales

            # 5. Actual closing physical dip on this day
            actual_dip = None
            tdip = TankDip.objects.filter(
                tank=tank, shift__date=curr
            ).order_by('-created_at').first()
            if tdip:
                actual_dip = tdip.physical_litres
            else:
                actual_dip = book_stock  # assume balanced if no dip recorded

            # 6. Variance & Percentage
            variance = actual_dip - book_stock
            allowable_rate = TOLERANCE_LIMITS.get(tank.fuel, Decimal('0.0050'))
            allowable_loss_litres = (meter_sales * allowable_rate) if meter_sales > 0 else ZERO_LITRE

            var_pct = ((variance / meter_sales) * Decimal('100.0')) if meter_sales > 0 else Decimal('0.0')

            status = 'BALANCED'
            if variance < 0:
                if abs(variance) > allowable_loss_litres and meter_sales > 0:
                    status = 'EXCESS_LOSS'
                    excess_loss_days_count += 1
                else:
                    status = 'NORMAL_LOSS'
            elif variance > 0:
                status = 'GAIN'

            total_sales_litres += meter_sales
            total_receipts_litres += receipts
            total_variance_litres += variance

            report_rows.append({
                'date': curr,
                'tank': tank,
                'fuel': tank.fuel,
                'fuel_label': tank.get_fuel_display(),
                'opening_stock': opening_stock,
                'receipts': receipts,
                'meter_sales': meter_sales,
                'book_stock': book_stock,
                'actual_dip': actual_dip,
                'variance': variance,
                'variance_pct': var_pct,
                'allowable_limit_pct': allowable_rate * Decimal('100.0'),
                'status': status,
            })
        curr += datetime.timedelta(days=1)

    overall_var_pct = ((total_variance_litres / total_sales_litres) * Decimal('100.0')) if total_sales_litres > 0 else Decimal('0.0')

    return {
        'tanks': tanks,
        'selected_tank': selected_tank,
        'start_date': start_date,
        'end_date': end_date,
        'start_date_str': start_date.isoformat(),
        'end_date_str': end_date.isoformat(),
        'report_rows': report_rows,
        'total_sales_litres': total_sales_litres,
        'total_receipts_litres': total_receipts_litres,
        'total_variance_litres': total_variance_litres,
        'overall_var_pct': overall_var_pct,
        'excess_loss_days_count': excess_loss_days_count,
        'station_name': getattr(settings, 'STATION_NAME', 'HPCL Petrol Pump'),
        'station_code': getattr(settings, 'STATION_CODE', 'station1'),
        'generated_at': timezone.now(),
        'page_name': 'Tank stock loss gain register',
    }


@login_required
def tank_loss_gain_report(request):
    ctx = _build_tank_loss_gain_context(request)
    return render(request, 'pump/report_tank_loss_gain.html', ctx)


@login_required
def tank_loss_gain_print(request):
    ctx = _build_tank_loss_gain_context(request)
    return render(request, 'pump/print_tank_loss_gain.html', ctx)


@login_required
def tank_loss_gain_pdf(request):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    ctx = _build_tank_loss_gain_context(request)
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=landscape(A4),
        leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'TTitle', parent=styles['Heading1'],
        fontSize=15, leading=18, textColor=colors.HexColor('#0F172A'), fontName='Helvetica-Bold'
    )
    sub_style = ParagraphStyle(
        'TSub', parent=styles['Normal'],
        fontSize=8.5, leading=11, textColor=colors.HexColor('#475569')
    )
    th_style = ParagraphStyle(
        'TH', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.white, fontName='Helvetica-Bold', alignment=1
    )
    td_style = ParagraphStyle(
        'TD', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#1E293B')
    )
    td_num = ParagraphStyle(
        'TDNum', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#1E293B'), alignment=2
    )
    td_bold_num = ParagraphStyle(
        'TDBoldNum', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#0F172A'), fontName='Helvetica-Bold', alignment=2
    )

    story = [
        Paragraph(f"<b>{ctx['station_name']}</b> — Tank Stock Loss / Gain & Evaporation Register", title_style),
        Paragraph(f"Statutory Reconciliation Period: {ctx['start_date'].strftime('%d/%m/%Y')} to {ctx['end_date'].strftime('%d/%m/%Y')} | Standard OMC Evaporation Tolerance: MS 0.59%, HSD 0.15%", sub_style),
        Spacer(1, 10),
    ]

    # Summary box
    summary_data = [
        [
            Paragraph(f"<b>Total Meter Sales:</b><br/>{ctx['total_sales_litres']:,.3f} L", td_style),
            Paragraph(f"<b>Total Tanker Receipts:</b><br/>{ctx['total_receipts_litres']:,.3f} L", td_style),
            Paragraph(f"<b>Cumulative Variance:</b><br/><b>{ctx['total_variance_litres']:+,.3f} L</b>", td_style),
            Paragraph(f"<b>Overall Variance %:</b><br/><b>{ctx['overall_var_pct']:+.2f}%</b>", td_style),
            Paragraph(f"<b>Excess Loss Days:</b><br/><b>{ctx['excess_loss_days_count']} Days</b>", td_style),
        ]
    ]
    st = Table(summary_data, colWidths=[150, 150, 150, 150, 190])
    st.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F8FAFC')),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#CBD5E1')),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E2E8F0')),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(st)
    story.append(Spacer(1, 10))

    # Data table
    table_data = [[
        Paragraph('Date', th_style),
        Paragraph('Tank / Product', th_style),
        Paragraph('Opening (L)', th_style),
        Paragraph('Receipt (L)', th_style),
        Paragraph('Sales (L)', th_style),
        Paragraph('Book Stock (L)', th_style),
        Paragraph('Actual Dip (L)', th_style),
        Paragraph('Variance (L)', th_style),
        Paragraph('Var %', th_style),
        Paragraph('Status', th_style),
    ]]

    for r in ctx['report_rows']:
        status_color = colors.HexColor('#16A34A')
        if r['status'] == 'EXCESS_LOSS':
            status_color = colors.HexColor('#DC2626')
        elif r['status'] == 'NORMAL_LOSS':
            status_color = colors.HexColor('#D97706')

        st_para = Paragraph(f"<font color='{status_color.hexval()}'><b>{r['status']}</b></font>", td_style)

        table_data.append([
            Paragraph(r['date'].strftime('%d/%m/%Y'), td_style),
            Paragraph(f"{r['tank'].name} ({r['fuel']})", td_style),
            Paragraph(f"{r['opening_stock']:,.3f}", td_num),
            Paragraph(f"{r['receipts']:,.3f}", td_num),
            Paragraph(f"{r['meter_sales']:,.3f}", td_num),
            Paragraph(f"{r['book_stock']:,.3f}", td_num),
            Paragraph(f"{r['actual_dip']:,.3f}", td_num),
            Paragraph(f"{r['variance']:+,.3f}", td_bold_num),
            Paragraph(f"{r['variance_pct']:+.2f}%", td_bold_num),
            st_para,
        ])

    tt = Table(table_data, colWidths=[65, 115, 80, 75, 75, 85, 85, 80, 55, 75])
    tt.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0F172A')),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CBD5E1')),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F8FAFC')]),
    ]))
    story.append(tt)

    doc.build(story)
    buffer.seek(0)
    response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
    filename = f"tank_loss_gain_{ctx['start_date']}_{ctx['end_date']}.pdf"
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return response


# ==============================================================================
# 4. DEALER MARGIN & PROFIT & LOSS (P&L) STATEMENT
# ==============================================================================

def _build_profit_loss_context(request):
    start_date, end_date = _get_date_range(request)

    # Commission rate inputs with standard OMC defaults
    try:
        ms_commission = Decimal(str(request.GET.get('ms_comm', '3.85'))).quantize(Decimal('0.001'))
    except Exception:
        ms_commission = Decimal('3.85')

    try:
        hsd_commission = Decimal(str(request.GET.get('hsd_comm', '2.60'))).quantize(Decimal('0.001'))
    except Exception:
        hsd_commission = Decimal('2.60')

    try:
        lube_margin_pct = Decimal(str(request.GET.get('lube_margin', '20.0'))).quantize(Decimal('0.1'))
    except Exception:
        lube_margin_pct = Decimal('20.0')

    shifts = list(Shift.objects.filter(
        date__gte=start_date, date__lte=end_date
    ).order_by('date', 'number'))
    shift_ids = [s.id for s in shifts]

    # Pre-fetch fuel prices for fallback
    fuel_prices = {}
    for p in DailyFuelPrice.objects.filter(date__gte=start_date, date__lte=end_date):
        fuel_prices[(p.date, p.fuel)] = p.price_per_litre

    readings = list(Reading.objects.filter(
        shift_id__in=shift_ids
    ).select_related('shift', 'nozzle__tank'))

    lubes = list(LubeSale.objects.filter(
        shift_id__in=shift_ids
    ).select_related('shift', 'product'))

    expenses_qs = list(Expense.objects.filter(
        date__gte=start_date, date__lte=end_date, status='APPROVED'
    ).order_by('date', 'id'))

    # Daily buckets
    days_data = {}
    curr = start_date
    while curr <= end_date:
        days_data[curr] = {
            'date': curr,
            'ms_litres': ZERO_LITRE,
            'ms_turnover': ZERO,
            'ms_margin': ZERO,
            'hsd_litres': ZERO_LITRE,
            'hsd_turnover': ZERO,
            'hsd_margin': ZERO,
            'lube_sales': ZERO,
            'lube_margin': ZERO,
            'fuel_commission': ZERO,
            'gross_margin': ZERO,
            'expenses': ZERO,
            'net_profit': ZERO,
        }
        curr += datetime.timedelta(days=1)

    for r in readings:
        d = r.shift.date
        if d not in days_data:
            continue
        fuel = r.nozzle.tank.fuel
        litres = r.litres_sold or ZERO_LITRE
        amt = r.expected_amount
        if amt is None:
            price = r.unit_price or fuel_prices.get((d, fuel), ZERO)
            amt = (litres * price).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

        if fuel == 'PETROL':
            days_data[d]['ms_litres'] += litres
            days_data[d]['ms_turnover'] += amt
        elif fuel == 'DIESEL':
            days_data[d]['hsd_litres'] += litres
            days_data[d]['hsd_turnover'] += amt

    for l in lubes:
        d = l.shift.date
        if d in days_data:
            days_data[d]['lube_sales'] += (l.amount or ZERO)

    for e in expenses_qs:
        d = e.date
        if d in days_data:
            days_data[d]['expenses'] += (e.amount or ZERO)

    # Category breakdown for expenses
    cat_dict = dict(Expense.CATEGORIES)
    expense_breakdown = {k: {'label': cat_dict.get(k, k), 'total': ZERO, 'items_count': 0} for k in cat_dict.keys()}
    total_expenses = ZERO

    for e in expenses_qs:
        amt = e.amount or ZERO
        total_expenses += amt
        cat = e.category
        if cat in expense_breakdown:
            expense_breakdown[cat]['total'] += amt
            expense_breakdown[cat]['items_count'] += 1
        else:
            expense_breakdown[cat] = {'label': cat, 'total': amt, 'items_count': 1}

    expense_categories_list = []
    for cat_code, val in sorted(expense_breakdown.items(), key=lambda x: x[1]['total'], reverse=True):
        if val['total'] > 0:
            val['pct'] = ((val['total'] / total_expenses) * Decimal('100.0')) if total_expenses > 0 else Decimal('0.0')
            expense_categories_list.append(val)

    # Totals computation
    day_rows = []
    total_ms_litres = ZERO_LITRE
    total_ms_turnover = ZERO
    total_ms_margin = ZERO

    total_hsd_litres = ZERO_LITRE
    total_hsd_turnover = ZERO
    total_hsd_margin = ZERO

    total_lube_sales = ZERO
    total_lube_margin = ZERO
    active_days_count = 0

    for d in sorted(days_data.keys()):
        row = days_data[d]
        row['ms_margin'] = (row['ms_litres'] * ms_commission).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        row['hsd_margin'] = (row['hsd_litres'] * hsd_commission).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        row['fuel_commission'] = row['ms_margin'] + row['hsd_margin']
        row['fuel_litres'] = row['ms_litres'] + row['hsd_litres']
        row['fuel_turnover'] = row['ms_turnover'] + row['hsd_turnover']

        row['lube_margin'] = (row['lube_sales'] * (lube_margin_pct / Decimal('100.0'))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        row['gross_margin'] = row['fuel_commission'] + row['lube_margin']
        row['net_profit'] = row['gross_margin'] - row['expenses']

        if row['fuel_litres'] > 0 or row['expenses'] > 0 or row['lube_sales'] > 0:
            active_days_count += 1

        day_rows.append(row)

        total_ms_litres += row['ms_litres']
        total_ms_turnover += row['ms_turnover']
        total_ms_margin += row['ms_margin']

        total_hsd_litres += row['hsd_litres']
        total_hsd_turnover += row['hsd_turnover']
        total_hsd_margin += row['hsd_margin']

        total_lube_sales += row['lube_sales']
        total_lube_margin += row['lube_margin']

    total_fuel_litres = total_ms_litres + total_hsd_litres
    total_fuel_turnover = total_ms_turnover + total_hsd_turnover
    total_fuel_commission = total_ms_margin + total_hsd_margin

    total_gross_margin = total_fuel_commission + total_lube_margin
    net_operating_profit = total_gross_margin - total_expenses

    net_margin_pct = ((net_operating_profit / total_gross_margin) * Decimal('100.0')) if total_gross_margin > 0 else Decimal('0.0')
    net_profit_per_litre = (net_operating_profit / total_fuel_litres).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) if total_fuel_litres > 0 else ZERO
    avg_daily_profit = (net_operating_profit / active_days_count).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) if active_days_count > 0 else ZERO

    return {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_str': start_date.isoformat(),
        'end_date_str': end_date.isoformat(),
        'ms_commission': ms_commission,
        'hsd_commission': hsd_commission,
        'lube_margin_pct': lube_margin_pct,
        'day_rows': day_rows,
        'active_days_count': active_days_count,
        # MS
        'total_ms_litres': total_ms_litres,
        'total_ms_turnover': total_ms_turnover,
        'total_ms_margin': total_ms_margin,
        # HSD
        'total_hsd_litres': total_hsd_litres,
        'total_hsd_turnover': total_hsd_turnover,
        'total_hsd_margin': total_hsd_margin,
        # Fuel Subtotals
        'total_fuel_litres': total_fuel_litres,
        'total_fuel_turnover': total_fuel_turnover,
        'total_fuel_commission': total_fuel_commission,
        # Lubes
        'total_lube_sales': total_lube_sales,
        'total_lube_margin': total_lube_margin,
        # Combined Income
        'total_gross_margin': total_gross_margin,
        # Expenses
        'expenses_list': expenses_qs,
        'expense_categories_list': expense_categories_list,
        'total_expenses': total_expenses,
        # Bottom Line
        'net_operating_profit': net_operating_profit,
        'net_margin_pct': net_margin_pct,
        'net_profit_per_litre': net_profit_per_litre,
        'avg_daily_profit': avg_daily_profit,
        # Station context
        'station_name': getattr(settings, 'STATION_NAME', 'HPCL Petrol Pump'),
        'station_code': getattr(settings, 'STATION_CODE', 'station1'),
        'generated_at': timezone.now(),
        'page_name': 'Station profit and loss report',
    }


@login_required
def profit_loss_report(request):
    ctx = _build_profit_loss_context(request)
    return render(request, 'pump/report_profit_loss.html', ctx)


@login_required
def profit_loss_print(request):
    ctx = _build_profit_loss_context(request)
    return render(request, 'pump/print_profit_loss.html', ctx)


@login_required
def profit_loss_pdf(request):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    ctx = _build_profit_loss_context(request)
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=landscape(A4),
        leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'PLTitle', parent=styles['Heading1'],
        fontSize=16, leading=20, textColor=colors.HexColor('#0F172A'), fontName='Helvetica-Bold'
    )
    subtitle_style = ParagraphStyle(
        'PLSub', parent=styles['Normal'],
        fontSize=9, leading=12, textColor=colors.HexColor('#475569')
    )
    th_style = ParagraphStyle(
        'PLTH', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.white, fontName='Helvetica-Bold', alignment=1
    )
    td_style = ParagraphStyle(
        'PLTD', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#1E293B')
    )
    td_num = ParagraphStyle(
        'PLTDNum', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#1E293B'), alignment=2
    )
    td_bold_num = ParagraphStyle(
        'PLTDBoldNum', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#0F172A'), fontName='Helvetica-Bold', alignment=2
    )

    story = [
        Paragraph(f"{ctx['station_name']} — Dealership Profit & Loss (P&L) Statement", title_style),
        Paragraph(f"Period: {ctx['start_date'].strftime('%d/%m/%Y')} to {ctx['end_date'].strftime('%d/%m/%Y')} | Active Days: {ctx['active_days_count']} | Commission: MS ₹{ctx['ms_commission']}/L, HSD ₹{ctx['hsd_commission']}/L | Generated: {ctx['generated_at'].strftime('%d/%m/%Y %H:%M')}", subtitle_style),
        Spacer(1, 10),
    ]

    # Executive Summary KPI box
    kpi_data = [
        [
            Paragraph(f"<b>Gross Dealer Margin:</b><br/>₹ {ctx['total_gross_margin']:,.2f}", td_style),
            Paragraph(f"<b>Operating Expenses:</b><br/>₹ {ctx['total_expenses']:,.2f}", td_style),
            Paragraph(f"<b>Net Dealership Profit:</b><br/><b>₹ {ctx['net_operating_profit']:,.2f}</b>", td_style),
            Paragraph(f"<b>Net Margin %:</b><br/>{ctx['net_margin_pct']:,.1f} %", td_style),
            Paragraph(f"<b>Profit Per Litre:</b><br/><b>₹ {ctx['net_profit_per_litre']:,.2f} / L</b>", td_style),
        ]
    ]
    kpi_table = Table(kpi_data, colWidths=[160, 150, 160, 130, 160])
    kpi_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F8FAFC')),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#CBD5E1')),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E2E8F0')),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(kpi_table)
    story.append(Spacer(1, 10))

    # Income & Expense side-by-side table
    inc_exp_data = [
        [
            Paragraph('<b>INCOME: DEALERSHIP COMMISSIONS & MARGINS</b>', ParagraphStyle('H1', parent=td_style, fontName='Helvetica-Bold')),
            Paragraph('<b>OPERATING EXPENSES (OVERHEADS)</b>', ParagraphStyle('H2', parent=td_style, fontName='Helvetica-Bold'))
        ],
        [
            Paragraph(f"Petrol (MS) Commission ({ctx['total_ms_litres']:,.3f} L @ ₹{ctx['ms_commission']}/L):<br/><b>₹ {ctx['total_ms_margin']:,.2f}</b><br/><br/>"
                      f"Diesel (HSD) Commission ({ctx['total_hsd_litres']:,.3f} L @ ₹{ctx['hsd_commission']}/L):<br/><b>₹ {ctx['total_hsd_margin']:,.2f}</b><br/><br/>"
                      f"Fuel Commission Subtotal: <b>₹ {ctx['total_fuel_commission']:,.2f}</b><br/><br/>"
                      f"Lubricants Margin ({ctx['lube_margin_pct']}% of ₹{ctx['total_lube_sales']:,.2f}):<br/><b>₹ {ctx['total_lube_margin']:,.2f}</b><br/><br/>"
                      f"<b>TOTAL GROSS DEALERSHIP INCOME: ₹ {ctx['total_gross_margin']:,.2f}</b>", td_style),
            Paragraph("<br/>".join([
                f"{c['label']}: <b>₹ {c['total']:,.2f}</b> ({c['pct']:.1f}%)" for c in ctx['expense_categories_list']
            ]) if ctx['expense_categories_list'] else "No operational expenses recorded in this period.<br/><br/>"
            f"<br/><br/><b>TOTAL OPERATING EXPENSES: ₹ {ctx['total_expenses']:,.2f}</b>", td_style)
        ]
    ]
    summary_table = Table(inc_exp_data, colWidths=[380, 380])
    summary_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0F172A')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#CBD5E1')),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E2E8F0')),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(summary_table)
    story.append(Spacer(1, 10))

    # Daily breakdown table
    table_data = [[
        Paragraph('Date', th_style),
        Paragraph('Fuel Vol (L)', th_style),
        Paragraph('Fuel Turnover (₹)', th_style),
        Paragraph('Fuel Margin (₹)', th_style),
        Paragraph('Lube Sales (₹)', th_style),
        Paragraph('Gross Margin (₹)', th_style),
        Paragraph('Expenses (₹)', th_style),
        Paragraph('Net Profit (₹)', th_style),
    ]]

    for r in ctx['day_rows']:
        if r['fuel_litres'] == 0 and r['expenses'] == 0 and r['lube_sales'] == 0:
            continue
        table_data.append([
            Paragraph(r['date'].strftime('%d/%m/%Y'), td_style),
            Paragraph(f"{r['fuel_litres']:,.3f}", td_num),
            Paragraph(f"{r['fuel_turnover']:,.2f}", td_num),
            Paragraph(f"{r['fuel_commission']:,.2f}", td_num),
            Paragraph(f"{r['lube_sales']:,.2f}", td_num),
            Paragraph(f"{r['gross_margin']:,.2f}", td_bold_num),
            Paragraph(f"{r['expenses']:,.2f}", td_num),
            Paragraph(f"{r['net_profit']:+,.2f}", td_bold_num),
        ])

    table_data.append([
        Paragraph('TOTAL', th_style),
        Paragraph(f"{ctx['total_fuel_litres']:,.3f}", th_style),
        Paragraph(f"{ctx['total_fuel_turnover']:,.2f}", th_style),
        Paragraph(f"{ctx['total_fuel_commission']:,.2f}", th_style),
        Paragraph(f"{ctx['total_lube_sales']:,.2f}", th_style),
        Paragraph(f"{ctx['total_gross_margin']:,.2f}", th_style),
        Paragraph(f"{ctx['total_expenses']:,.2f}", th_style),
        Paragraph(f"{ctx['net_operating_profit']:+,.2f}", th_style),
    ])

    dt = Table(table_data, colWidths=[70, 95, 115, 100, 95, 105, 90, 90])
    dt.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0F172A')),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#0F172A')),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CBD5E1')),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('ROWBACKGROUNDS', (0, 1), (-1, -2), [colors.white, colors.HexColor('#F8FAFC')]),
    ]))
    story.append(dt)

    doc.build(story)
    buffer.seek(0)
    response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
    filename = f"profit_loss_{ctx['start_date']}_{ctx['end_date']}.pdf"
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return response


@login_required
def profit_loss_xlsx(request):
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    ctx = _build_profit_loss_context(request)
    wb = openpyxl.Workbook()

    # Sheet 1: Executive P&L Summary
    ws_sum = wb.active
    ws_sum.title = "P&L Executive Summary"
    ws_sum.views.sheetView[0].showGridLines = True

    header_font = Font(name='Arial', size=13, bold=True, color='0F172A')
    sub_font = Font(name='Arial', size=10, italic=True, color='475569')
    sec_font = Font(name='Arial', size=11, bold=True, color='FFFFFF')
    sec_fill = PatternFill(start_color='0F172A', end_color='0F172A', fill_type='solid')
    bold_font = Font(name='Arial', size=10, bold=True)
    norm_font = Font(name='Arial', size=10)

    ws_sum['A1'] = f"{ctx['station_name']} — Dealership Profit & Loss Statement"
    ws_sum['A1'].font = header_font
    ws_sum['A2'] = f"Period: {ctx['start_date'].strftime('%d/%m/%Y')} to {ctx['end_date'].strftime('%d/%m/%Y')} | Active Days: {ctx['active_days_count']} | Generated: {ctx['generated_at'].strftime('%d/%m/%Y %H:%M')}"
    ws_sum['A2'].font = sub_font

    ws_sum.append([])

    # Metrics Block
    summary_rows = [
        ("GROSS DEALER REVENUE / MARGIN", float(ctx['total_gross_margin'])),
        ("TOTAL OPERATING EXPENSES", float(ctx['total_expenses'])),
        ("NET OPERATING PROFIT (EBITDA)", float(ctx['net_operating_profit'])),
        ("NET PROFIT MARGIN %", f"{float(ctx['net_margin_pct']):.1f} %"),
        ("NET PROFIT PER FUEL LITRE (₹/L)", float(ctx['net_profit_per_litre'])),
        ("DAILY AVERAGE NET PROFIT", float(ctx['avg_daily_profit'])),
    ]

    ws_sum.append(["KEY PROFITABILITY INDICATORS", "VALUE"])
    ws_sum['A4'].font = sec_font
    ws_sum['A4'].fill = sec_fill
    ws_sum['B4'].font = sec_font
    ws_sum['B4'].fill = sec_fill

    for lbl, val in summary_rows:
        ws_sum.append([lbl, val])

    ws_sum.append([])
    ws_sum.append(["INCOME: DEALERSHIP COMMISSIONS", "VALUE (₹)"])
    r_idx = ws_sum.max_row
    ws_sum[f'A{r_idx}'].font = sec_font
    ws_sum[f'A{r_idx}'].fill = sec_fill
    ws_sum[f'B{r_idx}'].font = sec_font
    ws_sum[f'B{r_idx}'].fill = sec_fill

    income_rows = [
        (f"Petrol (MS) Commission ({float(ctx['total_ms_litres']):,.3f} L @ ₹{float(ctx['ms_commission'])}/L)", float(ctx['total_ms_margin'])),
        (f"Diesel (HSD) Commission ({float(ctx['total_hsd_litres']):,.3f} L @ ₹{float(ctx['hsd_commission'])}/L)", float(ctx['total_hsd_margin'])),
        (f"Lubricants Margin ({float(ctx['lube_margin_pct'])}% of ₹{float(ctx['total_lube_sales']):,.2f})", float(ctx['total_lube_margin'])),
        ("TOTAL GROSS DEALERSHIP INCOME", float(ctx['total_gross_margin'])),
    ]
    for lbl, val in income_rows:
        ws_sum.append([lbl, val])

    ws_sum.append([])
    ws_sum.append(["OPERATING EXPENSES (OVERHEADS)", "AMOUNT (₹)"])
    r_idx2 = ws_sum.max_row
    ws_sum[f'A{r_idx2}'].font = sec_font
    ws_sum[f'A{r_idx2}'].fill = sec_fill
    ws_sum[f'B{r_idx2}'].font = sec_font
    ws_sum[f'B{r_idx2}'].fill = sec_fill

    for c in ctx['expense_categories_list']:
        ws_sum.append([f"{c['label']} ({float(c['pct']):.1f}%)", float(c['total'])])
    ws_sum.append(["TOTAL OPERATING EXPENSES", float(ctx['total_expenses'])])

    ws_sum.column_dimensions['A'].width = 50
    ws_sum.column_dimensions['B'].width = 20

    # Sheet 2: Daily P&L Progression
    ws_daily = wb.create_sheet(title="Daily P&L Ledger")
    ws_daily.views.sheetView[0].showGridLines = True

    daily_headers = ['Date', 'Fuel Vol (L)', 'Fuel Turnover (₹)', 'Fuel Margin (₹)', 'Lube Sales (₹)', 'Gross Margin (₹)', 'Expenses (₹)', 'Net Profit (₹)']
    ws_daily.append(daily_headers)
    for col_num in range(1, len(daily_headers) + 1):
        cell = ws_daily.cell(row=1, column=col_num)
        cell.font = sec_font
        cell.fill = sec_fill
        cell.alignment = Alignment(horizontal='center' if col_num == 1 else 'right')

    for r in ctx['day_rows']:
        if r['fuel_litres'] == 0 and r['expenses'] == 0 and r['lube_sales'] == 0:
            continue
        ws_daily.append([
            r['date'].strftime('%d/%m/%Y'),
            float(r['fuel_litres']),
            float(r['fuel_turnover']),
            float(r['fuel_commission']),
            float(r['lube_sales']),
            float(r['gross_margin']),
            float(r['expenses']),
            float(r['net_profit']),
        ])

    ws_daily.append([
        'TOTAL',
        float(ctx['total_fuel_litres']),
        float(ctx['total_fuel_turnover']),
        float(ctx['total_fuel_commission']),
        float(ctx['total_lube_sales']),
        float(ctx['total_gross_margin']),
        float(ctx['total_expenses']),
        float(ctx['net_operating_profit']),
    ])
    tot_row = ws_daily.max_row
    for c_idx in range(1, len(daily_headers) + 1):
        c = ws_daily.cell(row=tot_row, column=c_idx)
        c.font = bold_font

    for col in ws_daily.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = get_column_letter(col[0].column)
        ws_daily.column_dimensions[col_letter].width = max(max_len + 4, 14)

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f"profit_loss_{ctx['start_date']}_{ctx['end_date']}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


# ==============================================================================
# 5. CREDIT CUSTOMER SUMMARY & OUTSTANDING EXPOSURE REPORT
# ==============================================================================

def _build_credit_customers_context(request):
    start_date, end_date = _get_date_range(request)
    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', 'all')

    debtors_qs = Debtor.objects.all().order_by('name')
    if q:
        debtors_qs = debtors_qs.filter(Q(name__icontains=q) | Q(phone__icontains=q))

    all_past_txs = list(DebtorTransaction.objects.filter(date__lt=start_date))
    all_period_txs = list(DebtorTransaction.objects.filter(
        date__gte=start_date, date__lte=end_date
    ).select_related('debtor'))

    past_by_debtor = {}
    for tx in all_past_txs:
        d_id = tx.debtor_id
        if d_id not in past_by_debtor:
            past_by_debtor[d_id] = ZERO
        if tx.kind in ('SALE', 'OPENING'):
            past_by_debtor[d_id] += tx.amount
        elif tx.kind in ('PAYMENT', 'REPAYMENT'):
            past_by_debtor[d_id] -= tx.amount
        elif tx.kind == 'ADJUSTMENT':
            past_by_debtor[d_id] += tx.signed_amount

    period_by_debtor = {}
    for tx in all_period_txs:
        d_id = tx.debtor_id
        if d_id not in period_by_debtor:
            period_by_debtor[d_id] = {
                'sales_amount': ZERO,
                'payments_amount': ZERO,
                'fuel_litres': ZERO_LITRE,
                'trips_count': 0,
            }
        if tx.kind in ('SALE', 'OPENING'):
            period_by_debtor[d_id]['sales_amount'] += tx.amount
            if tx.quantity:
                period_by_debtor[d_id]['fuel_litres'] += tx.quantity
            period_by_debtor[d_id]['trips_count'] += 1
        elif tx.kind in ('PAYMENT', 'REPAYMENT'):
            period_by_debtor[d_id]['payments_amount'] += tx.amount
        elif tx.kind == 'ADJUSTMENT':
            if tx.signed_amount >= 0:
                period_by_debtor[d_id]['sales_amount'] += tx.signed_amount
            else:
                period_by_debtor[d_id]['payments_amount'] += abs(tx.signed_amount)

    customer_rows = []
    total_opening_balance = ZERO
    total_period_litres = ZERO_LITRE
    total_period_sales = ZERO
    total_period_payments = ZERO
    total_closing_balance = ZERO
    over_limit_count = 0

    for d in debtors_qs:
        opening = past_by_debtor.get(d.id, ZERO)
        pdata = period_by_debtor.get(d.id, {
            'sales_amount': ZERO,
            'payments_amount': ZERO,
            'fuel_litres': ZERO_LITRE,
            'trips_count': 0,
        })
        debit = pdata['sales_amount']
        credit = pdata['payments_amount']
        closing = opening + debit - credit
        limit = getattr(d, 'credit_limit', None) or ZERO

        if limit > 0:
            limit_util_pct = ((closing / limit) * Decimal('100.0')).quantize(Decimal('0.1'))
        else:
            limit_util_pct = None

        if closing > 0:
            if limit > 0 and closing > limit:
                status = 'OVER_LIMIT'
                over_limit_count += 1
            else:
                status = 'OUTSTANDING'
        elif closing < 0:
            status = 'ADVANCE'
        else:
            status = 'NIL'

        if status_filter == 'outstanding' and closing <= 0:
            continue
        if status_filter == 'over_limit' and status != 'OVER_LIMIT':
            continue

        customer_rows.append({
            'debtor': d,
            'name': d.name,
            'phone': d.phone or '—',
            'opening_balance': opening,
            'fuel_litres': pdata['fuel_litres'],
            'trips_count': pdata['trips_count'],
            'sales_amount': debit,
            'payments_amount': credit,
            'closing_balance': closing,
            'credit_limit': limit,
            'limit_util_pct': limit_util_pct,
            'status': status,
        })

        total_opening_balance += opening
        total_period_litres += pdata['fuel_litres']
        total_period_sales += debit
        total_period_payments += credit
        total_closing_balance += closing

    net_credit_flow = total_period_sales - total_period_payments

    return {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_str': start_date.isoformat(),
        'end_date_str': end_date.isoformat(),
        'q': q,
        'status_filter': status_filter,
        'customer_rows': customer_rows,
        'total_customers_count': len(customer_rows),
        'total_opening_balance': total_opening_balance,
        'total_period_litres': total_period_litres,
        'total_period_sales': total_period_sales,
        'total_period_payments': total_period_payments,
        'total_closing_balance': total_closing_balance,
        'net_credit_flow': net_credit_flow,
        'over_limit_count': over_limit_count,
        'station_name': getattr(settings, 'STATION_NAME', 'HPCL Petrol Pump'),
        'station_code': getattr(settings, 'STATION_CODE', 'station1'),
        'generated_at': timezone.now(),
        'page_name': 'Credit customer summary report',
    }


@login_required
def credit_customers_report(request):
    ctx = _build_credit_customers_context(request)
    return render(request, 'pump/report_credit_customers.html', ctx)


@login_required
def credit_customers_print(request):
    ctx = _build_credit_customers_context(request)
    return render(request, 'pump/print_credit_customers.html', ctx)


@login_required
def credit_customers_pdf(request):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    ctx = _build_credit_customers_context(request)
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=landscape(A4),
        leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'CCTitle', parent=styles['Heading1'],
        fontSize=16, leading=20, textColor=colors.HexColor('#0F172A'), fontName='Helvetica-Bold'
    )
    subtitle_style = ParagraphStyle(
        'CCSub', parent=styles['Normal'],
        fontSize=9, leading=12, textColor=colors.HexColor('#475569')
    )
    th_style = ParagraphStyle(
        'CCTH', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.white, fontName='Helvetica-Bold', alignment=1
    )
    td_style = ParagraphStyle(
        'CCTD', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#1E293B')
    )
    td_num = ParagraphStyle(
        'CCTDNum', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#1E293B'), alignment=2
    )
    td_bold_num = ParagraphStyle(
        'CCTDBoldNum', parent=styles['Normal'],
        fontSize=8, leading=10, textColor=colors.HexColor('#0F172A'), fontName='Helvetica-Bold', alignment=2
    )

    story = [
        Paragraph(f"{ctx['station_name']} — Credit Customer Master Summary & Ledger Balances", title_style),
        Paragraph(f"Period: {ctx['start_date'].strftime('%d/%m/%Y')} to {ctx['end_date'].strftime('%d/%m/%Y')} | Accounts: {ctx['total_customers_count']} | Total Due: ₹ {ctx['total_closing_balance']:,.2f} | Generated: {ctx['generated_at'].strftime('%d/%m/%Y %H:%M')}", subtitle_style),
        Spacer(1, 10),
    ]

    # KPI Summary Box
    kpi_data = [
        [
            Paragraph(f"<b>Opening Exposure:</b><br/>₹ {ctx['total_opening_balance']:,.2f}", td_style),
            Paragraph(f"<b>Period Credit Sales:</b><br/>₹ {ctx['total_period_sales']:,.2f}", td_style),
            Paragraph(f"<b>Period Collections:</b><br/>₹ {ctx['total_period_payments']:,.2f}", td_style),
            Paragraph(f"<b>Net Credit Growth:</b><br/>₹ {ctx['net_credit_flow']:+,.2f}", td_style),
            Paragraph(f"<b>Total Balance Due:</b><br/><b>₹ {ctx['total_closing_balance']:,.2f}</b>", td_style),
        ]
    ]
    kpi_table = Table(kpi_data, colWidths=[155, 155, 155, 140, 155])
    kpi_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F8FAFC')),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#CBD5E1')),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E2E8F0')),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(kpi_table)
    story.append(Spacer(1, 10))

    # Customer Summary Table
    table_data = [[
        Paragraph('Customer Name', th_style),
        Paragraph('Phone', th_style),
        Paragraph('Opening (₹)', th_style),
        Paragraph('Fuel Vol (L)', th_style),
        Paragraph('Sales Debit (₹)', th_style),
        Paragraph('Payments (₹)', th_style),
        Paragraph('Closing Due (₹)', th_style),
        Paragraph('Status', th_style),
    ]]

    for r in ctx['customer_rows']:
        st_text = r['status']
        if st_text == 'OVER_LIMIT':
            st_color = '#b91c1c'
        elif st_text == 'OUTSTANDING':
            st_color = '#d97706'
        elif st_text == 'ADVANCE':
            st_color = '#2563eb'
        else:
            st_color = '#15803d'

        st_para = Paragraph(f"<font color='{st_color}'><b>{st_text}</b></font>", ParagraphStyle('St', parent=td_style, alignment=1))

        table_data.append([
            Paragraph(f"<b>{r['name']}</b>", td_style),
            Paragraph(str(r['phone']), td_style),
            Paragraph(f"{r['opening_balance']:,.2f}", td_num),
            Paragraph(f"{r['fuel_litres']:,.3f}", td_num),
            Paragraph(f"{r['sales_amount']:,.2f}", td_num),
            Paragraph(f"{r['payments_amount']:,.2f}", td_num),
            Paragraph(f"<b>{r['closing_balance']:,.2f}</b>", td_bold_num),
            st_para,
        ])

    table_data.append([
        Paragraph('TOTAL', th_style),
        Paragraph('', th_style),
        Paragraph(f"{ctx['total_opening_balance']:,.2f}", th_style),
        Paragraph(f"{ctx['total_period_litres']:,.3f}", th_style),
        Paragraph(f"{ctx['total_period_sales']:,.2f}", th_style),
        Paragraph(f"{ctx['total_period_payments']:,.2f}", th_style),
        Paragraph(f"{ctx['total_closing_balance']:,.2f}", th_style),
        Paragraph('', th_style),
    ])

    tt = Table(table_data, colWidths=[170, 85, 85, 75, 95, 95, 95, 60])
    tt.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0F172A')),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#0F172A')),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CBD5E1')),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('ROWBACKGROUNDS', (0, 1), (-1, -2), [colors.white, colors.HexColor('#F8FAFC')]),
    ]))
    story.append(tt)

    doc.build(story)
    buffer.seek(0)
    response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
    filename = f"credit_customers_{ctx['start_date']}_{ctx['end_date']}.pdf"
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return response


@login_required
def credit_customers_xlsx(request):
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter

    ctx = _build_credit_customers_context(request)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Credit Customers Summary"
    ws.views.sheetView[0].showGridLines = True

    header_font = Font(name='Arial', size=13, bold=True, color='0F172A')
    sub_font = Font(name='Arial', size=10, italic=True, color='475569')
    sec_font = Font(name='Arial', size=10, bold=True, color='FFFFFF')
    sec_fill = PatternFill(start_color='0F172A', end_color='0F172A', fill_type='solid')
    bold_font = Font(name='Arial', size=10, bold=True)

    ws['A1'] = f"{ctx['station_name']} — Credit Customer Master Summary"
    ws['A1'].font = header_font
    ws['A2'] = f"Period: {ctx['start_date'].strftime('%d/%m/%Y')} to {ctx['end_date'].strftime('%d/%m/%Y')} | Total Due: ₹ {ctx['total_closing_balance']:,.2f} | Generated: {ctx['generated_at'].strftime('%d/%m/%Y %H:%M')}"
    ws['A2'].font = sub_font

    ws.append([])

    headers = ['Customer Name', 'Phone', 'Opening Balance (₹)', 'Fuel Litres (L)', 'Period Purchases (₹)', 'Payments Received (₹)', 'Closing Balance (₹)', 'Status']
    ws.append(headers)
    hdr_row = ws.max_row
    for c_idx in range(1, len(headers) + 1):
        c = ws.cell(row=hdr_row, column=c_idx)
        c.font = sec_font
        c.fill = sec_fill
        c.alignment = Alignment(horizontal='center' if c_idx in (2, 8) else ('right' if c_idx >= 3 else 'left'))

    for r in ctx['customer_rows']:
        ws.append([
            r['name'],
            r['phone'],
            float(r['opening_balance']),
            float(r['fuel_litres']),
            float(r['sales_amount']),
            float(r['payments_amount']),
            float(r['closing_balance']),
            r['status'],
        ])

    ws.append([
        'TOTAL',
        '',
        float(ctx['total_opening_balance']),
        float(ctx['total_period_litres']),
        float(ctx['total_period_sales']),
        float(ctx['total_period_payments']),
        float(ctx['total_closing_balance']),
        '',
    ])
    tot_row = ws.max_row
    for c_idx in range(1, len(headers) + 1):
        c = ws.cell(row=tot_row, column=c_idx)
        c.font = bold_font

    for col in ws.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = get_column_letter(col[0].column)
        ws.column_dimensions[col_letter].width = max(max_len + 4, 14)

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f"credit_customers_{ctx['start_date']}_{ctx['end_date']}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
