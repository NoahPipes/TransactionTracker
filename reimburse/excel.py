"""Appends reimbursement rows to an .xlsx (bytes in, bytes out)."""
from datetime import date, datetime
from io import BytesIO
from copy import copy

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter, range_boundaries

HEADERS = {"date": "Date", "merchant": "Description", "category": "Category",
           "amount": "Amount", "card": "Card", "note": "Note"}
WIDTHS = {"date": 12, "merchant": 30, "category": 12, "amount": 11, "card": 26, "note": 30}


def _write_headers(ws, columns):
    """Header row for a brand-new sheet (existing sheets keep whatever headers they have)."""
    for i, key in enumerate(columns, 1):
        if key == "-":
            continue
        ws.cell(1, i, HEADERS.get(key, key.title())).font = Font(bold=True)
        ws.column_dimensions[get_column_letter(i)].width = WIDTHS.get(key, 14)


def new_workbook_bytes(columns, title="Reimbursements"):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    _write_headers(ws, columns)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def _last_row(ws, ncols):
    for r in range(ws.max_row, 0, -1):
        if any(ws.cell(r, c).value not in (None, "") for c in range(1, ncols + 1)):
            return r
    return 0


def append_rows(xlsx_bytes, rows, columns, sheet_name="", date_format="m/d/yyyy", create_if_missing=False):
    """rows: list of dicts with keys date (YYYY-MM-DD), merchant, category, amount, card, note.
    create_if_missing: add the named sheet (with a header row) if the workbook doesn't have it yet."""
    wb = load_workbook(BytesIO(xlsx_bytes))
    if sheet_name and sheet_name not in wb.sheetnames and create_if_missing:
        ws = wb.create_sheet(sheet_name)  # added at the end, so the first sheet stays the first sheet
        _write_headers(ws, columns)
    else:
        ws = wb[sheet_name] if sheet_name else wb.worksheets[0]
    ncols = len(columns)
    last = _last_row(ws, ncols)
    template = last if last > 1 else None  # copy formatting from the previous data row

    for row in rows:
        last += 1
        for ci, key in enumerate(columns, 1):
            if key == "-":
                continue
            val = row.get(key)
            if key == "date" and isinstance(val, str):
                val = datetime.strptime(val, "%Y-%m-%d").date()
            cell = ws.cell(last, ci, val)
            if template:
                src = ws.cell(template, ci)
                if src.has_style:
                    cell.font, cell.border, cell.fill = copy(src.font), copy(src.border), copy(src.fill)
                    cell.alignment, cell.number_format = copy(src.alignment), src.number_format
            if key == "date" and isinstance(val, date) and cell.number_format == "General":
                cell.number_format = date_format
            if key == "amount" and cell.number_format == "General":
                cell.number_format = '"$"#,##0.00'

    # If the data sits inside an Excel Table, stretch the table to include new rows.
    for table in ws.tables.values():
        min_c, min_r, max_c, max_r = range_boundaries(table.ref)
        if min_r <= _first_data_header(ws, ncols) and max_r < last:
            table.ref = f"{get_column_letter(min_c)}{min_r}:{get_column_letter(max_c)}{last}"
            if table.autoFilter is not None:
                table.autoFilter.ref = table.ref

    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def _first_data_header(ws, ncols):
    for r in range(1, ws.max_row + 1):
        if any(ws.cell(r, c).value not in (None, "") for c in range(1, ncols + 1)):
            return r
    return 1
