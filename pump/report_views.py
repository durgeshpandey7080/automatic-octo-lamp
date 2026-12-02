from datetime import date, datetime
from decimal import Decimal
import io

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse, Http404
from django.shortcuts import render, get_object_or_404
from django.utils import timezone

from .models import Shift, Reading, DailyFuelPrice, Handover, OtherIncome, ShiftDiscount, LubeSale, Tank
from .reports import daily_report
from .services import latest_shift, staff_shift_sales, handover_adjustments

ZERO = Decimal('0.00')
ZERO_LITRE = Decimal('0.000')


def _format_shift_context(shift):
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

    lube_total = sum((sale.amount for sale in lube_sales), ZERO)
    income_total = sum((inc.amount for inc in other_incomes), ZERO)
    discount_total = sum((d.amount for d in discounts), ZERO)
    gross_total = fuel_sales_total + lube_total + income_total
    net_total = gross_total - discount_total

    # Handover collections
    cash_collected = sum((h.cash_received for h in handovers), ZERO)
    card_collected = sum((h.card for h in handovers), ZERO)
    upi_collected = sum((h.total_upi for h in handovers), ZERO)
    drivetrack_collected = sum((getattr(h, 'drivetrack_plus', ZERO) for h in handovers), ZERO)
    credit_sales = sum((h.credit_sales for h in handovers), ZERO)
    expenses_total = sum((h.expenses for h in handovers), ZERO)
    expected_cash = sum((h.expected_cash for h in handovers), ZERO)
    cash_variance = cash_collected - expected_cash

    has_unpriced = any(r.unit_price is None for r in readings)

    return {
        'shift': shift,
        'station_name': getattr(settings, 'STATION_NAME', 'HPCL Petrol Pump'),
        'station_code': getattr(settings, 'STATION_CODE', 'station1'),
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
        'gross_total': gross_total,
        'net_total': net_total,
        'cash_collected': cash_collected,
        'card_collected': card_collected,
        'upi_collected': upi_collected,
        'drivetrack_collected': drivetrack_collected,
        'credit_sales': credit_sales,
        'expenses_total': expenses_total,
        'expected_cash': expected_cash,
        'cash_variance': cash_variance,
        'has_unpriced': has_unpriced,
        'now': timezone.localtime(),
    }


@login_required
def print_shift_sheet(request, shift_id):
    """Renders the A4 printable HTML layout for a shift closing report."""
    shift = get_object_or_404(Shift, pk=shift_id)
    ctx = _format_shift_context(shift)
    return render(request, 'pump/print_shift.html', ctx)


@login_required
def print_shift_pdf(request, shift_id):
    """Generates an A4 PDF document for the shift closing report using ReportLab."""
    import reportlab
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    shift = get_object_or_404(Shift, pk=shift_id)
    ctx = _format_shift_context(shift)

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=24,
        rightMargin=24,
        topMargin=24,
        bottomMargin=24,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('RepTitle', parent=styles['Heading1'], fontSize=16, leading=18, alignment=1, textColor=colors.HexColor('#0b2545'))
    sub_style = ParagraphStyle('RepSub', parent=styles['Normal'], fontSize=9, leading=11, alignment=1, textColor=colors.HexColor('#475569'))
    meta_style = ParagraphStyle('RepMeta', parent=styles['Normal'], fontSize=8.5, leading=11, textColor=colors.HexColor('#1e293b'))
    meta_bold = ParagraphStyle('RepMetaB', parent=meta_style, fontName='Helvetica-Bold')
    cell_style = ParagraphStyle('RepCell', parent=styles['Normal'], fontSize=7.5, leading=9)
    cell_right = ParagraphStyle('RepCellR', parent=cell_style, alignment=2)
    cell_bold_r = ParagraphStyle('RepCellBR', parent=cell_style, alignment=2, fontName='Helvetica-Bold')
    cell_center = ParagraphStyle('RepCellC', parent=cell_style, alignment=1)

    story = []

    # Header
    story.append(Paragraph(f"<b>{ctx['station_name'].upper()}</b>", title_style))
    story.append(Paragraph(f"SHIFT CLOSING REPORT · SHIFT {shift.number} · {shift.date.strftime('%d/%m/%Y')}", sub_style))
    story.append(Spacer(1, 10))

    # Meta table
    start_str = shift.start_time.strftime('%I:%M %p') if shift.start_time else '—'
    end_str = shift.end_time.strftime('%I:%M %p') if shift.end_time else '—'
    meta_data = [
        [
            Paragraph(f"<b>Date:</b> {shift.date.strftime('%d/%m/%Y')}", meta_style),
            Paragraph(f"<b>Shift:</b> Shift {shift.number}", meta_style),
            Paragraph(f"<b>Opening Time:</b> {start_str}", meta_style),
            Paragraph(f"<b>Closing Time:</b> {end_str}", meta_style),
        ],
        [
            Paragraph(f"<b>Station:</b> {ctx['station_code'].upper()}", meta_style),
            Paragraph(f"<b>Remarks:</b> {shift.remarks or 'None'}", meta_style),
            Paragraph(f"<b>Generated:</b> {ctx['now'].strftime('%d/%m/%Y %H:%M')}", meta_style),
            Paragraph(f"<b>Status:</b> Closed", meta_style),
        ]
    ]
    meta_table = Table(meta_data, colWidths=[135, 135, 135, 140])
    meta_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f1f5f9')),
        ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(meta_table)
    story.append(Spacer(1, 8))

    # Nozzle Table
    has_rupee = ctx['has_rupee_meters']
    if has_rupee:
        headers = ['Noz', 'Fuel', 'Operator', 'Open L', 'Close L', 'Test L', 'Sold L', 'Rate (₹)', 'Amount (₹)', 'Sold ₹', 'Diff (₹)']
        col_widths = [24, 38, 70, 52, 52, 38, 48, 45, 60, 58, 60]
    else:
        headers = ['Nozzle', 'Fuel', 'Salesperson', 'Open Litre', 'Close Litre', 'Test Litre', 'Litres Sold', 'Unit Rate', 'Amount Due (₹)']
        col_widths = [35, 45, 95, 65, 65, 50, 60, 55, 75]

    noz_data = [[Paragraph(f"<b>{h}</b>", cell_center if i < 3 else cell_right) for i, h in enumerate(headers)]]

    for r in ctx['readings']:
        salesperson_name = str(r.salesperson) if r.salesperson else 'Unassigned'
        amt_str = f"{r.expected_amount:.2f}" if r.expected_amount is not None else "—"
        rate_str = f"{r.unit_price:.2f}" if r.unit_price is not None else "—"
        
        row = [
            Paragraph(str(r.nozzle.number), cell_center),
            Paragraph(str(r.nozzle.tank.fuel), cell_center),
            Paragraph(salesperson_name[:18], cell_style),
            Paragraph(f"{r.opening_litres:.3f}", cell_right),
            Paragraph(f"{r.closing_litres:.3f}", cell_right),
            Paragraph(f"{r.testing_litres:.3f}", cell_right),
            Paragraph(f"{r.litres_sold:.3f}", cell_right),
            Paragraph(rate_str, cell_right),
            Paragraph(amt_str, cell_right),
        ]
        if has_rupee:
            rs_sold = f"{r.rupees_sold:.2f}" if r.rupees_sold is not None else "—"
            diff = f"{r.meter_difference:.2f}" if r.meter_difference is not None else "—"
            row.extend([Paragraph(rs_sold, cell_right), Paragraph(diff, cell_right)])
        noz_data.append(row)

    # Total row
    tot_row = [
        Paragraph("<b>TOTAL</b>", cell_style),
        Paragraph("", cell_style),
        Paragraph("", cell_style),
        Paragraph("", cell_style),
        Paragraph("", cell_style),
        Paragraph(f"<b>{ctx['total_testing']:.3f}</b>", cell_bold_r),
        Paragraph(f"<b>{ctx['total_litres']:.3f}</b>", cell_bold_r),
        Paragraph("", cell_style),
        Paragraph(f"<b>{ctx['fuel_sales_total']:.2f}</b>", cell_bold_r),
    ]
    if has_rupee:
        tot_row.extend([Paragraph(f"<b>{ctx['rupee_meter_total']:.2f}</b>", cell_bold_r), Paragraph("", cell_style)])
    noz_data.append(tot_row)

    noz_table = Table(noz_data, colWidths=col_widths, repeatRows=1)
    noz_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0b2545')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5),
        ('TOPPADDING', (0, 0), (-1, -1), 2.5),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -2), [colors.white, colors.HexColor('#f8fafc')]),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#e2e8f0')),
    ]))
    story.append(noz_table)
    story.append(Spacer(1, 8))

    # Summary grid (Sales Summary on Left, Collections on Right)
    summary_left = [
        [Paragraph("<b>SALES RECONCILIATION</b>", meta_bold), Paragraph("", meta_style)],
        [Paragraph("MS (Petrol) Volume & Sales:", meta_style), Paragraph(f"{ctx['petrol_litres']:.3f} L  |  ₹ {ctx['petrol_sales']:.2f}", cell_right)],
        [Paragraph("HSD (Diesel) Volume & Sales:", meta_style), Paragraph(f"{ctx['diesel_litres']:.3f} L  |  ₹ {ctx['diesel_sales']:.2f}", cell_right)],
        [Paragraph("Total Fuel Sales:", meta_bold), Paragraph(f"<b>₹ {ctx['fuel_sales_total']:.2f}</b>", cell_bold_r)],
        [Paragraph("Lubricants Total:", meta_style), Paragraph(f"₹ {ctx['lube_total']:.2f}", cell_right)],
        [Paragraph("Other Income:", meta_style), Paragraph(f"₹ {ctx['income_total']:.2f}", cell_right)],
        [Paragraph("Approved Discounts:", meta_style), Paragraph(f"- ₹ {ctx['discount_total']:.2f}", cell_right)],
        [Paragraph("<b>NET SALES DUE:</b>", meta_bold), Paragraph(f"<b>₹ {ctx['net_total']:.2f}</b>", cell_bold_r)],
    ]
    t_left = Table(summary_left, colWidths=[145, 120])
    t_left.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f1f5f9')),
        ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
        ('GRID', (0, 1), (-1, -1), 0.5, colors.HexColor('#e2e8f0')),
        ('TOPPADDING', (0, 0), (-1, -1), 2.5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5),
    ]))

    summary_right = [
        [Paragraph("<b>SETTLEMENT & COLLECTIONS</b>", meta_bold), Paragraph("", meta_style)],
        [Paragraph("Cash Collected:", meta_style), Paragraph(f"₹ {ctx['cash_collected']:.2f}", cell_right)],
        [Paragraph("UPI Payments (PhonePe/Paytm):", meta_style), Paragraph(f"₹ {ctx['upi_collected']:.2f}", cell_right)],
        [Paragraph("Card / POS Swipes:", meta_style), Paragraph(f"₹ {ctx['card_collected']:.2f}", cell_right)],
        [Paragraph("Customer Credit Sales:", meta_style), Paragraph(f"₹ {ctx['credit_sales']:.2f}", cell_right)],
        [Paragraph("Shift Vouchers / Expenses:", meta_style), Paragraph(f"₹ {ctx['expenses_total']:.2f}", cell_right)],
        [Paragraph("Expected Shift Cash:", meta_style), Paragraph(f"₹ {ctx['expected_cash']:.2f}", cell_right)],
        [
            Paragraph(f"<b>{'CASH EXCESS' if ctx['cash_variance'] >= 0 else 'CASH SHORTAGE'}:</b>", meta_bold),
            Paragraph(f"<b>₹ {abs(ctx['cash_variance']):.2f}</b>", cell_bold_r)
        ],
    ]
    t_right = Table(summary_right, colWidths=[155, 120])
    t_right.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f1f5f9')),
        ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
        ('GRID', (0, 1), (-1, -1), 0.5, colors.HexColor('#e2e8f0')),
        ('TOPPADDING', (0, 0), (-1, -1), 2.5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5),
    ]))

    two_col = Table([[t_left, t_right]], colWidths=[270, 275])
    two_col.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]))
    story.append(two_col)
    story.append(Spacer(1, 20))

    # Signatures
    sig_data = [
        [
            Paragraph("____________________________<br/><b>Shift Operator Signature</b>", meta_style),
            Paragraph("____________________________<br/><b>Shift Supervisor Signature</b>", meta_style),
            Paragraph("____________________________<br/><b>Owner / Manager Sign & Seal</b>", meta_style),
        ]
    ]
    sig_table = Table(sig_data, colWidths=[180, 180, 185])
    sig_table.setStyle(TableStyle([
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(sig_table)

    doc.build(story)
    pdf_value = buffer.getvalue()
    buffer.close()

    filename = f"shift_{shift.number}_{shift.date.strftime('%Y%m%d')}.pdf"
    response = HttpResponse(pdf_value, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
def print_shift_xlsx(request, shift_id):
    """Generates an Excel workbook (.xlsx) for the shift closing report using OpenPyXL."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    shift = get_object_or_404(Shift, pk=shift_id)
    ctx = _format_shift_context(shift)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Shift {shift.number} - {shift.date.strftime('%d-%b')}"

    # Styling palettes
    header_fill = PatternFill(start_color="0B2545", end_color="0B2545", fill_type="solid")
    header_font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
    section_fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    section_font = Font(name="Arial", size=10, bold=True, color="0B2545")
    bold_font = Font(name="Arial", size=9, bold=True)
    normal_font = Font(name="Arial", size=9)
    thin_border = Border(
        left=Side(style='thin', color='CBD5E1'),
        right=Side(style='thin', color='CBD5E1'),
        top=Side(style='thin', color='CBD5E1'),
        bottom=Side(style='thin', color='CBD5E1')
    )
    center_align = Alignment(horizontal='center', vertical='center')
    right_align = Alignment(horizontal='right', vertical='center')
    left_align = Alignment(horizontal='left', vertical='center')

    # Title Banner
    ws.merge_cells('A1:I1')
    ws['A1'] = ctx['station_name'].upper()
    ws['A1'].font = Font(name="Arial", size=14, bold=True, color="0B2545")
    ws['A1'].alignment = center_align

    ws.merge_cells('A2:I2')
    ws['A2'] = f"SHIFT CLOSING REPORT — SHIFT {shift.number} ({shift.date.strftime('%d/%m/%Y')})"
    ws['A2'].font = Font(name="Arial", size=11, bold=True, color="475569")
    ws['A2'].alignment = center_align

    # Metadata rows
    start_str = shift.start_time.strftime('%I:%M %p') if shift.start_time else '—'
    end_str = shift.end_time.strftime('%I:%M %p') if shift.end_time else '—'
    meta_rows = [
        [f"Date: {shift.date.strftime('%d/%m/%Y')}", f"Shift: Shift {shift.number}", f"Start: {start_str}", f"End: {end_str}", f"Station: {ctx['station_code']}"],
        [f"Remarks: {shift.remarks or 'None'}", "", "", f"Exported: {ctx['now'].strftime('%d/%m/%Y %H:%M')}", ""]
    ]
    for row_idx, r_data in enumerate(meta_rows, start=4):
        for col_idx, val in enumerate(r_data, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.font = bold_font if col_idx in (1, 2) else normal_font

    # Nozzle Table Headers
    headers = [
        "Nozzle", "Fuel", "Salesperson", "Opening (L)", "Closing (L)",
        "Testing (L)", "Litres Sold", "Rate (₹/L)", "Amount (₹)",
        "Open (₹)", "Close (₹)", "Rupees Sold", "Difference (₹)", "Remarks"
    ]
    start_row = 7
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=text)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border

    # Nozzle Data
    curr_row = start_row + 1
    for r in ctx['readings']:
        salesperson_name = str(r.salesperson) if r.salesperson else 'Unassigned'
        rate = float(r.unit_price) if r.unit_price is not None else 0.0
        amt = float(r.expected_amount) if r.expected_amount is not None else 0.0
        op_rs = float(r.opening_rupees) if r.opening_rupees is not None else None
        cl_rs = float(r.closing_rupees) if r.closing_rupees is not None else None
        rs_sold = float(r.rupees_sold) if r.rupees_sold is not None else None
        diff = float(r.meter_difference) if r.meter_difference is not None else None

        values = [
            r.nozzle.number,
            r.nozzle.tank.fuel,
            salesperson_name,
            float(r.opening_litres),
            float(r.closing_litres),
            float(r.testing_litres),
            float(r.litres_sold),
            rate,
            amt,
            op_rs,
            cl_rs,
            rs_sold,
            diff,
            r.remarks
        ]
        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=curr_row, column=col_idx, value=val)
            cell.font = normal_font
            cell.border = thin_border
            if col_idx in (1, 2):
                cell.alignment = center_align
            elif col_idx == 3:
                cell.alignment = left_align
            elif col_idx in (4, 5, 6, 7):
                cell.alignment = right_align
                cell.number_format = '0.000'
            elif col_idx in (8, 9, 10, 11, 12, 13):
                cell.alignment = right_align
                if val is not None:
                    cell.number_format = '₹#,##0.00'
        curr_row += 1

    # Total row
    tot_cells = [
        "TOTAL", "", "", "", "",
        float(ctx['total_testing']),
        float(ctx['total_litres']),
        "",
        float(ctx['fuel_sales_total']),
        "", "",
        float(ctx['rupee_meter_total']),
        "", ""
    ]
    for col_idx, val in enumerate(tot_cells, start=1):
        cell = ws.cell(row=curr_row, column=col_idx, value=val)
        cell.font = bold_font
        cell.fill = section_fill
        cell.border = thin_border
        if col_idx in (6, 7):
            cell.alignment = right_align
            cell.number_format = '0.000'
        elif col_idx in (9, 12) and val != "":
            cell.alignment = right_align
            cell.number_format = '₹#,##0.00'

    # Shift Summary Blocks
    curr_row += 3
    ws.cell(row=curr_row, column=1, value="SALES SUMMARY").font = section_font
    ws.cell(row=curr_row, column=1).fill = section_fill
    ws.cell(row=curr_row, column=6, value="COLLECTIONS & SETTLEMENT").font = section_font
    ws.cell(row=curr_row, column=6).fill = section_fill

    sales_summary = [
        ("MS (Petrol) Volume & Sales", f"{ctx['petrol_litres']:.3f} L", float(ctx['petrol_sales'])),
        ("HSD (Diesel) Volume & Sales", f"{ctx['diesel_litres']:.3f} L", float(ctx['diesel_sales'])),
        ("Total Fuel Sales", f"{ctx['total_litres']:.3f} L", float(ctx['fuel_sales_total'])),
        ("Lubricants Total", "", float(ctx['lube_total'])),
        ("Other Income", "", float(ctx['income_total'])),
        ("Discounts Deducted", "", -float(ctx['discount_total'])),
        ("NET SALES DUE", "", float(ctx['net_total'])),
    ]
    collections_summary = [
        ("Cash Collected", float(ctx['cash_collected'])),
        ("UPI Collected (PhonePe/Paytm)", float(ctx['upi_collected'])),
        ("Card Payments", float(ctx['card_collected'])),
        ("Credit Sales", float(ctx['credit_sales'])),
        ("Shift Expenses", float(ctx['expenses_total'])),
        ("Expected Cash", float(ctx['expected_cash'])),
        ("Cash Variance (Excess/Shortage)", float(ctx['cash_variance'])),
    ]

    r_start = curr_row + 1
    for i, (label, vol, amt) in enumerate(sales_summary):
        row = r_start + i
        ws.cell(row=row, column=1, value=label).font = bold_font if "NET" in label or "Total" in label else normal_font
        ws.cell(row=row, column=2, value=vol).alignment = center_align
        c = ws.cell(row=row, column=3, value=amt)
        c.font = bold_font if "NET" in label or "Total" in label else normal_font
        c.alignment = right_align
        c.number_format = '₹#,##0.00'

    for i, (label, amt) in enumerate(collections_summary):
        row = r_start + i
        ws.cell(row=row, column=6, value=label).font = bold_font if "Variance" in label else normal_font
        c = ws.cell(row=row, column=8, value=amt)
        c.font = bold_font if "Variance" in label else normal_font
        c.alignment = right_align
        c.number_format = '₹#,##0.00'

    # Auto-adjust column widths
    for col in ws.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = get_column_letter(col[0].column)
        ws.column_dimensions[col_letter].width = max(max_len + 3, 11)

    buffer = io.BytesIO()
    wb.save(buffer)
    xlsx_value = buffer.getvalue()
    buffer.close()

    filename = f"shift_{shift.number}_{shift.date.strftime('%Y%m%d')}.xlsx"
    response = HttpResponse(
        xlsx_value,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
def print_daily_sheet(request):
    """Renders the printable A4 HTML view for the daily closing summary."""
    last = latest_shift()
    default_date = last.date if last else timezone.localdate()
    date_str = request.GET.get('date')
    if date_str:
        try:
            report_date = date.fromisoformat(date_str)
        except ValueError:
            report_date = default_date
    else:
        report_date = default_date

    rep = daily_report(report_date)
    shifts = list(Shift.objects.filter(date=report_date).order_by('number'))
    shift_details = [_format_shift_context(s) for s in shifts]

    ctx = {
        'station_name': getattr(settings, 'STATION_NAME', 'HPCL Petrol Pump'),
        'station_code': getattr(settings, 'STATION_CODE', 'station1'),
        'report_date': report_date,
        'shifts': shifts,
        'shift_details': shift_details,
        'rep': rep,
        'now': timezone.localtime(),
    }
    return render(request, 'pump/print_daily.html', ctx)


@login_required
def print_daily_pdf(request):
    """Generates an A4 PDF document for the daily closing summary using ReportLab."""
    import reportlab
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    last = latest_shift()
    default_date = last.date if last else timezone.localdate()
    date_str = request.GET.get('date')
    if date_str:
        try:
            report_date = date.fromisoformat(date_str)
        except ValueError:
            report_date = default_date
    else:
        report_date = default_date

    rep = daily_report(report_date)
    shifts = list(Shift.objects.filter(date=report_date).order_by('number'))

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=24,
        rightMargin=24,
        topMargin=24,
        bottomMargin=24,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('RepTitle', parent=styles['Heading1'], fontSize=15, leading=17, alignment=1, textColor=colors.HexColor('#0b2545'))
    sub_style = ParagraphStyle('RepSub', parent=styles['Normal'], fontSize=9, leading=11, alignment=1, textColor=colors.HexColor('#475569'))
    meta_style = ParagraphStyle('RepMeta', parent=styles['Normal'], fontSize=8.5, leading=10.5, textColor=colors.HexColor('#1e293b'))
    meta_bold = ParagraphStyle('RepMetaB', parent=meta_style, fontName='Helvetica-Bold')
    cell_style = ParagraphStyle('RepCell', parent=styles['Normal'], fontSize=7.5, leading=9)
    cell_right = ParagraphStyle('RepCellR', parent=cell_style, alignment=2)
    cell_bold_r = ParagraphStyle('RepCellBR', parent=cell_style, alignment=2, fontName='Helvetica-Bold')
    cell_center = ParagraphStyle('RepCellC', parent=cell_style, alignment=1)

    story = []

    # Title
    station_name = getattr(settings, 'STATION_NAME', 'HPCL Petrol Pump')
    story.append(Paragraph(f"<b>{station_name.upper()}</b>", title_style))
    story.append(Paragraph(f"DAILY CLOSING & RECONCILIATION REPORT · {report_date.strftime('%A, %d %B %Y')}", sub_style))
    story.append(Spacer(1, 10))

    # Fuel Sales Summary Table
    fuel_headers = ['Fuel Product', 'Total Litres Sold', 'Fuel Sales (₹)', 'Lubes / Other', 'Discounts (₹)', 'Net Fuel Due (₹)']
    f_table_data = [[Paragraph(f"<b>{h}</b>", cell_center if i == 0 else cell_right) for i, h in enumerate(fuel_headers)]]

    ms_litres = rep['fuel']['PETROL']['litres']
    ms_amount = rep['fuel']['PETROL']['amount']
    hsd_litres = rep['fuel']['DIESEL']['litres']
    hsd_amount = rep['fuel']['DIESEL']['amount']

    f_table_data.append([
        Paragraph("MS (Motor Spirit / Petrol)", cell_style),
        Paragraph(f"{ms_litres:.3f} L", cell_right),
        Paragraph(f"₹ {ms_amount:.2f}", cell_right),
        Paragraph("—", cell_center),
        Paragraph("—", cell_center),
        Paragraph(f"₹ {ms_amount:.2f}", cell_right),
    ])
    f_table_data.append([
        Paragraph("HSD (High Speed Diesel)", cell_style),
        Paragraph(f"{hsd_litres:.3f} L", cell_right),
        Paragraph(f"₹ {hsd_amount:.2f}", cell_right),
        Paragraph("—", cell_center),
        Paragraph("—", cell_center),
        Paragraph(f"₹ {hsd_amount:.2f}", cell_right),
    ])
    f_table_data.append([
        Paragraph("Lubricants & Special Products", cell_style),
        Paragraph("—", cell_center),
        Paragraph("—", cell_center),
        Paragraph(f"₹ {rep['lube_total']:.2f}", cell_right),
        Paragraph("—", cell_center),
        Paragraph(f"₹ {rep['lube_total']:.2f}", cell_right),
    ])
    f_table_data.append([
        Paragraph("Other Operating Income", cell_style),
        Paragraph("—", cell_center),
        Paragraph("—", cell_center),
        Paragraph(f"₹ {rep['income_total']:.2f}", cell_right),
        Paragraph("—", cell_center),
        Paragraph(f"₹ {rep['income_total']:.2f}", cell_right),
    ])
    f_table_data.append([
        Paragraph("<b>TOTAL REVENUE / SALES</b>", cell_style),
        Paragraph(f"<b>{(ms_litres + hsd_litres):.3f} L</b>", cell_bold_r),
        Paragraph(f"<b>₹ {(ms_amount + hsd_amount):.2f}</b>", cell_bold_r),
        Paragraph(f"<b>₹ {(rep['lube_total'] + rep['income_total']):.2f}</b>", cell_bold_r),
        Paragraph(f"<b>- ₹ {rep['discount_total']:.2f}</b>", cell_bold_r),
        Paragraph(f"<b>₹ {rep['net_sales']:.2f}</b>", cell_bold_r),
    ])

    f_table = Table(f_table_data, colWidths=[150, 75, 80, 75, 75, 85])
    f_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0b2545')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -2), [colors.white, colors.HexColor('#f8fafc')]),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#e2e8f0')),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    story.append(f_table)
    story.append(Spacer(1, 10))

    # Collections Breakdown Table
    t = rep['totals']
    coll_data = [
        [Paragraph("<b>COLLECTIONS & PAYMENTS</b>", meta_bold), Paragraph("<b>AMOUNT (₹)</b>", cell_bold_r),
         Paragraph("<b>BANK & CUSTOMER ACCOUNTS</b>", meta_bold), Paragraph("<b>AMOUNT (₹)</b>", cell_bold_r)],
        [Paragraph("Cash Received on Handovers:", cell_style), Paragraph(f"₹ {t['cash_received']:.2f}", cell_right),
         Paragraph("Debtor Repayments (Collections):", cell_style), Paragraph(f"₹ {rep['repayment_total']:.2f}", cell_right)],
        [Paragraph("Digital UPI (PhonePe / Paytm):", cell_style), Paragraph(f"₹ {(t['upi'] + t['paytm_business'] + t['phonepe_business']):.2f}", cell_right),
         Paragraph("Supplier Purchase Payments:", cell_style), Paragraph(f"₹ {sum((s.amount for s in rep['supplier_payments']), ZERO):.2f}", cell_right)],
        [Paragraph("Credit / Debit Card POS:", cell_style), Paragraph(f"₹ {t['card']:.2f}", cell_right),
         Paragraph("Salary Payments Paid:", cell_style), Paragraph(f"₹ {rep['salary_paid_total']:.2f}", cell_right)],
        [Paragraph("Customer Credit Fuel Sales:", cell_style), Paragraph(f"₹ {t['credit_sales']:.2f}", cell_right),
         Paragraph("Staff Advances Issued:", cell_style), Paragraph(f"₹ {rep['advance_paid_total']:.2f}", cell_right)],
        [Paragraph("Operating Vouchers / Expenses:", cell_style), Paragraph(f"₹ {rep['expense_total']:.2f}", cell_right),
         Paragraph("Shortages Recovered:", cell_style), Paragraph(f"₹ {rep['shortage_recovered_total']:.2f}", cell_right)],
        [Paragraph("<b>Cash Shortages Recorded:</b>", meta_bold), Paragraph(f"<b>₹ {t['shortage']:.2f}</b>", cell_bold_r),
         Paragraph("<b>Cash Excess Recorded:</b>", meta_bold), Paragraph(f"<b>₹ {t['excess']:.2f}</b>", cell_bold_r)],
    ]
    coll_table = Table(coll_data, colWidths=[170, 95, 175, 100])
    coll_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f1f5f9')),
        ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
        ('GRID', (0, 1), (-1, -1), 0.5, colors.HexColor('#e2e8f0')),
        ('TOPPADDING', (0, 0), (-1, -1), 2.5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5),
    ]))
    story.append(coll_table)
    story.append(Spacer(1, 10))

    # Tank Inventory & Closing Dip Table
    tank_headers = ['Tank Name', 'Fuel', 'Capacity (L)', 'Calculated Book Stock (L)', 'Closing Dip (L)', 'Dip Variance (L)']
    tank_data = [[Paragraph(f"<b>{h}</b>", cell_center if i < 2 else cell_right) for i, h in enumerate(tank_headers)]]

    for st in rep['stocks']:
        tank = st['tank']
        stock = st['stock']
        dip = st['dip']
        if isinstance(stock, dict):
            exp_val = stock.get('expected')
        else:
            exp_val = getattr(stock, 'expected', None) if stock else None
        exp_litres = f"{float(exp_val):.3f}" if exp_val is not None else "—"

        if isinstance(dip, dict):
            dip_val = dip.get('physical_litres')
            var_val = dip.get('variance')
        else:
            dip_val = getattr(dip, 'physical_litres', None) if dip else None
            var_val = getattr(dip, 'variance', None) if dip else None

        dip_litres = f"{float(dip_val):.3f}" if dip_val is not None else "Not Recorded"
        var_litres = f"{float(var_val):.3f}" if var_val is not None else "—"

        tank_data.append([
            Paragraph(str(tank.name), cell_style),
            Paragraph(str(tank.fuel), cell_center),
            Paragraph(f"{tank.capacity_litres:.0f} L", cell_right),
            Paragraph(exp_litres, cell_right),
            Paragraph(dip_litres, cell_right),
            Paragraph(var_litres, cell_right),
        ])

    tank_table = Table(tank_data, colWidths=[120, 60, 80, 100, 95, 85])
    tank_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0b2545')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
        ('TOPPADDING', (0, 0), (-1, -1), 2.5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5),
    ]))
    story.append(tank_table)
    story.append(Spacer(1, 20))

    # Signatures
    sig_data = [
        [
            Paragraph("____________________________<br/><b>Shift 1 Supervisor</b>", meta_style),
            Paragraph("____________________________<br/><b>Shift 2 Supervisor</b>", meta_style),
            Paragraph("____________________________<br/><b>Manager / Owner Seal & Sign</b>", meta_style),
        ]
    ]
    sig_table = Table(sig_data, colWidths=[180, 180, 180])
    sig_table.setStyle(TableStyle([
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(sig_table)

    doc.build(story)
    pdf_value = buffer.getvalue()
    buffer.close()

    filename = f"daily_report_{report_date.strftime('%Y%m%d')}.pdf"
    response = HttpResponse(pdf_value, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
def print_daily_xlsx(request):
    """Generates an Excel workbook (.xlsx) for the daily closing summary using OpenPyXL."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    last = latest_shift()
    default_date = last.date if last else timezone.localdate()
    date_str = request.GET.get('date')
    if date_str:
        try:
            report_date = date.fromisoformat(date_str)
        except ValueError:
            report_date = default_date
    else:
        report_date = default_date

    rep = daily_report(report_date)
    station_name = getattr(settings, 'STATION_NAME', 'HPCL Petrol Pump')

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Daily - {report_date.strftime('%d-%b-%Y')}"

    header_fill = PatternFill(start_color="0B2545", end_color="0B2545", fill_type="solid")
    header_font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
    section_fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    section_font = Font(name="Arial", size=10, bold=True, color="0B2545")
    bold_font = Font(name="Arial", size=9, bold=True)
    normal_font = Font(name="Arial", size=9)
    thin_border = Border(
        left=Side(style='thin', color='CBD5E1'),
        right=Side(style='thin', color='CBD5E1'),
        top=Side(style='thin', color='CBD5E1'),
        bottom=Side(style='thin', color='CBD5E1')
    )
    center_align = Alignment(horizontal='center', vertical='center')
    right_align = Alignment(horizontal='right', vertical='center')

    # Title Banner
    ws.merge_cells('A1:F1')
    ws['A1'] = station_name.upper()
    ws['A1'].font = Font(name="Arial", size=14, bold=True, color="0B2545")
    ws['A1'].alignment = center_align

    ws.merge_cells('A2:F2')
    ws['A2'] = f"DAILY CLOSING & RECONCILIATION REPORT — {report_date.strftime('%d/%m/%Y')}"
    ws['A2'].font = Font(name="Arial", size=11, bold=True, color="475569")
    ws['A2'].alignment = center_align

    # Fuel Table
    headers = ["Product", "Volume Sold (L)", "Gross Sales (₹)", "Lubes & Other (₹)", "Discounts (₹)", "Net Sales (₹)"]
    start_row = 4
    for col_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border

    ms_litres = float(rep['fuel']['PETROL']['litres'])
    ms_amt = float(rep['fuel']['PETROL']['amount'])
    hsd_litres = float(rep['fuel']['DIESEL']['litres'])
    hsd_amt = float(rep['fuel']['DIESEL']['amount'])
    lube_amt = float(rep['lube_total'])
    income_amt = float(rep['income_total'])
    disc_amt = float(rep['discount_total'])
    net_amt = float(rep['net_sales'])

    fuel_rows = [
        ("MS (Motor Spirit / Petrol)", ms_litres, ms_amt, 0.0, 0.0, ms_amt),
        ("HSD (High Speed Diesel)", hsd_litres, hsd_amt, 0.0, 0.0, hsd_amt),
        ("Lubricants & Special Products", 0.0, 0.0, lube_amt, 0.0, lube_amt),
        ("Other Operating Income", 0.0, 0.0, income_amt, 0.0, income_amt),
        ("TOTAL REVENUE / SALES", ms_litres + hsd_litres, ms_amt + hsd_amt, lube_amt + income_amt, -disc_amt, net_amt),
    ]
    curr_row = start_row + 1
    for label, vol, gross, other, disc, net in fuel_rows:
        is_tot = "TOTAL" in label
        row_font = bold_font if is_tot else normal_font
        ws.cell(row=curr_row, column=1, value=label).font = row_font
        c2 = ws.cell(row=curr_row, column=2, value=vol if vol > 0 else "")
        c2.number_format = '0.000'
        c2.alignment = right_align
        c2.font = row_font
        for c_idx, val in enumerate([gross, other, disc, net], start=3):
            c = ws.cell(row=curr_row, column=c_idx, value=val if val != 0.0 or is_tot else "")
            c.number_format = '₹#,##0.00'
            c.alignment = right_align
            c.font = row_font
        for col_idx in range(1, 7):
            cell = ws.cell(row=curr_row, column=col_idx)
            cell.border = thin_border
            if is_tot:
                cell.fill = section_fill
        curr_row += 1

    # Collections Section
    curr_row += 2
    ws.merge_cells(f"A{curr_row}:C{curr_row}")
    ws.cell(row=curr_row, column=1, value="COLLECTIONS SUMMARY").font = section_font
    ws.cell(row=curr_row, column=1).fill = section_fill
    ws.merge_cells(f"D{curr_row}:F{curr_row}")
    ws.cell(row=curr_row, column=4, value="ACCOUNTS & MOVEMENTS").font = section_font
    ws.cell(row=curr_row, column=4).fill = section_fill

    t = rep['totals']
    coll_items = [
        ("Cash Received on Handovers", float(t['cash_received']), "Debtor Repayments", float(rep['repayment_total'])),
        ("Digital UPI (PhonePe / Paytm)", float(t['upi'] + t['paytm_business'] + t['phonepe_business']), "Supplier Payments", float(sum((s.amount for s in rep['supplier_payments']), ZERO))),
        ("Card Payments (POS)", float(t['card']), "Salary Payments Paid", float(rep['salary_paid_total'])),
        ("Customer Credit Sales", float(t['credit_sales']), "Staff Advances Issued", float(rep['advance_paid_total'])),
        ("Operating Expenses / Vouchers", float(rep['expense_total']), "Shortages Recovered", float(rep['shortage_recovered_total'])),
        ("Cash Shortages", float(t['shortage']), "Cash Excess", float(t['excess'])),
    ]
    curr_row += 1
    for label1, amt1, label2, amt2 in coll_items:
        ws.cell(row=curr_row, column=1, value=label1).font = normal_font
        c1 = ws.cell(row=curr_row, column=3, value=amt1)
        c1.font = normal_font
        c1.alignment = right_align
        c1.number_format = '₹#,##0.00'

        ws.cell(row=curr_row, column=4, value=label2).font = normal_font
        c2 = ws.cell(row=curr_row, column=6, value=amt2)
        c2.font = normal_font
        c2.alignment = right_align
        c2.number_format = '₹#,##0.00'
        curr_row += 1

    # Auto-adjust column widths
    for col in ws.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = get_column_letter(col[0].column)
        ws.column_dimensions[col_letter].width = max(max_len + 3, 12)

    buffer = io.BytesIO()
    wb.save(buffer)
    xlsx_value = buffer.getvalue()
    buffer.close()

    filename = f"daily_report_{report_date.strftime('%Y%m%d')}.xlsx"
    response = HttpResponse(
        xlsx_value,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
