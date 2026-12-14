import csv
import io
from decimal import Decimal
import barcode
from barcode.writer import SVGWriter
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def _normalize_cell(value):
    if isinstance(value, Decimal):
        return float(value)
    return value


def export_to_csv(headers: list[str], rows: list[list]) -> bytes:
    """Generuje plik CSV (UTF-8 BOM, separator ';') przyjazny dla polskiego Excela."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(["" if v is None else str(v) for v in row])
    return buffer.getvalue().encode("utf-8-sig")


def export_to_xlsx(
    sheet_title: str,
    headers: list[str],
    rows: list[list],
    summary_row: list | None = None,
) -> bytes:
    """Generuje sformatowany arkusz Excel (.xlsx)."""
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]

    header_fill = PatternFill(start_color="2C3E50", end_color="2C3E50", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=11)
    summary_fill = PatternFill(start_color="ECF0F1", end_color="ECF0F1", fill_type="solid")
    summary_font = Font(bold=True, size=11)

    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for row in rows:
        ws.append([_normalize_cell(v) for v in row])

    if summary_row:
        ws.append([_normalize_cell(v) for v in summary_row])
        last_row = ws.max_row
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=last_row, column=col_idx)
            cell.fill = summary_fill
            cell.font = summary_font

    # Automatyczna szerokość kolumn i zamrożenie nagłówka
    ws.freeze_panes = "A2"
    for col_idx in range(1, len(headers) + 1):
        max_len = len(str(headers[col_idx - 1]))
        for row_idx in range(2, ws.max_row + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, len(str(val)))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 48)

    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()


def generate_barcode_svg(code_value: str) -> str:
    """
    Generuje kod kreskowy jako SVG (EAN-13 dla 12/13 cyfr, w przeciwnym razie Code128).
    """
    clean = (code_value or "").strip()
    if not clean:
        clean = "00000000"

    writer = SVGWriter()
    options = {
        "module_width": 0.35,
        "module_height": 14.0,
        "font_size": 10,
        "text_distance": 4.5,
        "quiet_zone": 4.0,
    }

    buffer = io.BytesIO()
    try:
        if clean.isdigit() and len(clean) in (12, 13):
            cls = barcode.get_barcode_class("ean13")
            cls(clean[:12], writer=writer).write(buffer, options=options)
        else:
            cls = barcode.get_barcode_class("code128")
            cls(clean, writer=writer).write(buffer, options=options)
    except Exception:
        buffer = io.BytesIO()
        cls = barcode.get_barcode_class("code128")
        cls(clean, writer=writer).write(buffer, options=options)

    svg_text = buffer.getvalue().decode("utf-8")
    # Usuń deklarację XML aby SVG można było bezpiecznie osadzić bezpośrednio w HTML
    if svg_text.startswith("<?xml"):
        idx = svg_text.find("?>")
        if idx != -1:
            svg_text = svg_text[idx + 2 :].lstrip()
    return svg_text
