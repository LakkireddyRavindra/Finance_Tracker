from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from django.http import HttpResponse
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def sections(data):
    yield 'Cash summary', ['Available cash (INR)', 'Amount'], [
        ['Opening', data['opening']], ['Change', data['balance']], ['Closing', data['closing']]]
    yield 'Comparison', ['Metric', 'Current', 'Previous', 'Change'], data['comparison']
    yield 'Expenses', ['Category', 'Amount', 'Share (%)'], data['groups']
    yield 'Activity', ['Date', 'Type', 'Category or name', 'Note', 'Cash change'], [
        [r.day, r.kind, r.label, r.note or '', r.amount] for r in data['selected']]


def period(data):
    return f"{data['start']} to {data['end']}   vs   {data['prior_start']} to {data['prior_end']}"


def spreadsheet(data, output):
    book = Workbook()
    book.remove(book.active)
    for title, headers, rows in sections(data):
        sheet = book.create_sheet(title)
        sheet.append(['Finance Tracker | INR', period(data)])
        sheet.merge_cells(start_row=1, start_column=2, end_row=1, end_column=max(4, len(headers)))
        sheet.append(headers)
        sheet.freeze_panes = 'A3'
        for index, header in enumerate(headers, 1):
            sheet.column_dimensions[get_column_letter(index)].width = 38 if index == 1 or header in ('Note', 'Category or name') else 20
            cell = sheet.cell(2, index)
            cell.font = Font(color='FFFFFF', bold=True)
            cell.fill = PatternFill('solid', fgColor='08685D')
        for index, row in enumerate(rows, 3):
            for column, value in enumerate(row, 1):
                cell = sheet.cell(index, column)
                if isinstance(value, str):
                    cell.value = ILLEGAL_CHARACTERS_RE.sub('', value)
                    cell.data_type = 's'
                else:
                    cell.value = value
                    if isinstance(value, Decimal):
                        cell.number_format = '#,##0.00;[Red](#,##0.00);0.00'
    book.save(output)


def pdf(data, output):
    doc = SimpleDocTemplate(output, pagesize=A4, leftMargin=36, rightMargin=36,
                            topMargin=36, bottomMargin=36, title='Finance Tracker monthly report')
    styles = getSampleStyleSheet()
    story = [Paragraph('Finance Tracker | Monthly report', styles['Title']),
             Paragraph(period(data) + ' | INR', styles['Normal'])]
    for title, headers, rows in sections(data):
        story.extend([Spacer(1, 10), Paragraph(title, styles['Heading2'])])
        if not rows:
            story.append(Paragraph('No activity in this period.', styles['Normal']))
            continue
        widths = {2: [310, 200], 3: [230, 150, 130], 4: [180, 110, 110, 110],
                  5: [70, 65, 110, 165, 100]}[len(headers)]
        def display(value):
            if isinstance(value, Decimal):
                return f'{value:,.2f}'
            text = ILLEGAL_CHARACTERS_RE.sub('', str(value))
            if len(text) > 180:
                text = text[:177] + '...'
            return Paragraph(escape(text), styles['BodyText'])
        table = Table([headers] + [[display(v) for v in row] for row in rows],
                      colWidths=widths, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#08685D')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.HexColor('#EFF6F4'), colors.white]),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('ALIGN', (-1, 1), (-1, -1), 'RIGHT'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
        ]))
        story.append(table)
    doc.build(story)


def download_report(data, fmt):
    output = BytesIO()
    if fmt == 'pdf':
        pdf(data, output)
        mime = 'application/pdf'
    else:
        spreadsheet(data, output)
        mime = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    response = HttpResponse(output.getvalue(), content_type=mime)
    response['Content-Disposition'] = f'attachment; filename="Finance-Tracker-{data["start"]:%Y-%m}.{fmt}"'
    return response
