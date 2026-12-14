"""Generator dokumentów PDF (PZ, WZ, MM, raport inwestycji, protokół remanentowy)."""
from datetime import datetime
from decimal import Decimal
import io
import os

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.models import StockDocument, fmt_pln, fmt_qty

FONT_REGULAR = "Helvetica"
FONT_BOLD = "Helvetica-Bold"
_FONTS_INITIALIZED = False


def _ensure_unicode_fonts() -> tuple[str, str]:
    """Rejestruje czcionkę TrueType obsługującą polskie znaki diakrytyczne."""
    global FONT_REGULAR, FONT_BOLD, _FONTS_INITIALIZED
    if _FONTS_INITIALIZED:
        return FONT_REGULAR, FONT_BOLD

    candidates = [
        (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ),
        (
            "/usr/share/fonts/TTF/DejaVuSans.ttf",
            "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        ),
        (
            "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        ),
    ]
    for reg_path, bold_path in candidates:
        if os.path.exists(reg_path):
            pdfmetrics.registerFont(TTFont("MagazynSans", reg_path))
            FONT_REGULAR = "MagazynSans"
            if os.path.exists(bold_path):
                pdfmetrics.registerFont(TTFont("MagazynSans-Bold", bold_path))
                FONT_BOLD = "MagazynSans-Bold"
            else:
                FONT_BOLD = "MagazynSans"
            break

    _FONTS_INITIALIZED = True
    return FONT_REGULAR, FONT_BOLD


def _build_styles() -> dict[str, ParagraphStyle]:
    reg, bold = _ensure_unicode_fonts()
    return {
        "brand": ParagraphStyle(
            "brand", fontName=bold, fontSize=11, textColor=colors.HexColor("#52525b")
        ),
        "title": ParagraphStyle(
            "title", fontName=bold, fontSize=15, leading=19, textColor=colors.HexColor("#18181b")
        ),
        "subtitle": ParagraphStyle(
            "subtitle", fontName=reg, fontSize=9.5, leading=13, textColor=colors.HexColor("#52525b")
        ),
        "section": ParagraphStyle(
            "section", fontName=bold, fontSize=10.5, leading=14, textColor=colors.HexColor("#18181b")
        ),
        "cell": ParagraphStyle(
            "cell", fontName=reg, fontSize=8.5, leading=11, textColor=colors.HexColor("#18181b")
        ),
        "cell_right": ParagraphStyle(
            "cell_right",
            fontName=reg,
            fontSize=8.5,
            leading=11,
            alignment=TA_RIGHT,
            textColor=colors.HexColor("#18181b"),
        ),
        "cell_bold": ParagraphStyle(
            "cell_bold", fontName=bold, fontSize=8.5, leading=11, textColor=colors.HexColor("#18181b")
        ),
        "cell_bold_right": ParagraphStyle(
            "cell_bold_right",
            fontName=bold,
            fontSize=8.5,
            leading=11,
            alignment=TA_RIGHT,
            textColor=colors.HexColor("#18181b"),
        ),
        "th": ParagraphStyle(
            "th", fontName=bold, fontSize=8.5, leading=11, textColor=colors.white
        ),
        "th_right": ParagraphStyle(
            "th_right",
            fontName=bold,
            fontSize=8.5,
            leading=11,
            alignment=TA_RIGHT,
            textColor=colors.white,
        ),
        "small_center": ParagraphStyle(
            "small_center",
            fontName=reg,
            fontSize=8,
            leading=10,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#52525b"),
        ),
        "meta_label": ParagraphStyle(
            "meta_label", fontName=bold, fontSize=8.5, leading=11, textColor=colors.HexColor("#52525b")
        ),
        "meta_val": ParagraphStyle(
            "meta_val", fontName=reg, fontSize=9, leading=12, textColor=colors.HexColor("#18181b")
        ),
    }


def _escape(text) -> str:
    if text is None:
        return ""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _draw_footer(canvas, doc):
    reg, _ = _ensure_unicode_fonts()
    canvas.saveState()
    canvas.setFont(reg, 7.5)
    canvas.setFillColor(colors.HexColor("#71717a"))
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    canvas.drawString(15 * mm, 10 * mm, f"Magazyn – wygenerowano: {now_str}")
    canvas.drawRightString(A4[0] - 15 * mm, 10 * mm, f"Strona {doc.page}")
    canvas.restoreState()


DOC_TITLES = {
    "PZ": "PRZYJĘCIE ZEWNĘTRZNE (PZ)",
    "WZ": "WYDANIE ZEWNĘTRZNE (WZ)",
    "ZW": "ZWROT Z PRODUKCJI (ZW)",
}

SIGNATURE_LABELS = {
    "PZ": ("Przyjął na magazyn", "Dostarczył / Przekazał"),
    "WZ": ("Osoba wydająca", "Osoba pobierająca (data i podpis)"),
    "ZW": ("Przyjął zwrot na magazyn", "Osoba zwracająca z produkcji"),
}


def _append_stock_document_story(story: list, doc: StockDocument, styles: dict):
    title_text = DOC_TITLES.get(doc.doc_type, f"DOKUMENT MAGAZYNOWY ({doc.doc_type})")
    doc_date_str = doc.doc_date.strftime("%Y-%m-%d") if doc.doc_date else "—"
    confirmed_str = (
        doc.confirmed_at.strftime("%Y-%m-%d %H:%M") if doc.confirmed_at else "—"
    )

    # Nagłówek dokumentu
    header_table = Table(
        [
            [
                Paragraph("MAGAZYN – SYSTEM MAGAZYNOWY", styles["brand"]),
                Paragraph(
                    f"<b>Status:</b> {_escape(doc.status_label.upper())}",
                    styles["cell_right"],
                ),
            ],
            [
                Paragraph(f"{_escape(title_text)}", styles["title"]),
                Paragraph(
                    f"<b>Nr: {_escape(doc.doc_number)}</b>",
                    ParagraphStyle(
                        "docnum",
                        parent=styles["title"],
                        alignment=TA_RIGHT,
                        fontSize=13,
                    ),
                ),
            ],
        ],
        colWidths=[115 * mm, 65 * mm],
    )
    header_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    story.append(header_table)
    story.append(HRFlowable(width="100%", thickness=1.2, color=colors.HexColor("#27272a")))
    story.append(Spacer(1, 5 * mm))

    # Sekcja metadanych
    left_meta = [
        f"<b>Data dokumentu:</b> {doc_date_str}",
        f"<b>Data zatwierdzenia:</b> {confirmed_str}",
    ]
    if doc.source_location:
        left_meta.append(
            f"<b>Lokalizacja źródłowa:</b> {_escape(doc.source_location.full_code)}"
        )
    if doc.destination_location:
        left_meta.append(
            f"<b>Lokalizacja docelowa:</b> {_escape(doc.destination_location.full_code)}"
        )

    right_meta = []
    if doc.supplier_name:
        label = "Dostawca" if doc.doc_type == "PZ" else "Odbiorca / Kontrahent"
        right_meta.append(f"<b>{label}:</b> {_escape(doc.supplier_name)}")
    if doc.supplier_tax_id:
        right_meta.append(f"<b>NIP:</b> {_escape(doc.supplier_tax_id)}")
    if doc.external_doc_ref:
        right_meta.append(f"<b>Nr dok. zewnętrznego / FV:</b> {_escape(doc.external_doc_ref)}")
    if doc.parent_document:
        right_meta.append(
            f"<b>Źródłowy dokument WZ:</b> {_escape(doc.parent_document.doc_number)}"
        )
    if doc.investment:
        inv_text = f"{doc.investment.code} – {doc.investment.name}"
        if doc.investment.client_name:
            inv_text += f" ({doc.investment.client_name})"
        right_meta.append(f"<b>Inwestycja:</b> {_escape(inv_text)}")
    if doc.purpose:
        purpose_lbl = "Powód zwrotu" if doc.doc_type == "ZW" else "Przeznaczenie"
        right_meta.append(f"<b>{purpose_lbl}:</b> {_escape(doc.purpose)}")
    if doc.issued_by:
        if doc.doc_type == "WZ":
            issuer_label = "Osoba wydająca"
        elif doc.doc_type == "ZW":
            issuer_label = "Przyjmujący zwrot"
        else:
            issuer_label = "Przyjmujący"
        right_meta.append(f"<b>{issuer_label}:</b> {_escape(doc.issued_by)}")
    if doc.received_by:
        recv_lbl = "Osoba zwracająca" if doc.doc_type == "ZW" else "Osoba pobierająca"
        right_meta.append(f"<b>{recv_lbl}:</b> {_escape(doc.received_by)}")
    if doc.fifo_allocations:
        right_meta.append(f"<b>Źródłowe PZ (FIFO):</b> {_escape(doc.pz_links_summary)}")
    if not right_meta:
        right_meta.append("<b>Przeznaczenie:</b> Operacja magazynowa")

    meta_table = Table(
        [
            [
                Paragraph("<br/>".join(left_meta), styles["meta_val"]),
                Paragraph("<br/>".join(right_meta), styles["meta_val"]),
            ]
        ],
        colWidths=[88 * mm, 92 * mm],
    )
    meta_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4f4f5")),
                ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#d4d4d8")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    story.append(meta_table)
    story.append(Spacer(1, 6 * mm))

    # Tabela pozycji dokumentu
    table_data = [
        [
            Paragraph("Lp.", styles["th"]),
            Paragraph("SKU", styles["th"]),
            Paragraph("Nazwa produktu / materiału", styles["th"]),
            Paragraph("Lokalizacja", styles["th"]),
            Paragraph("Ilość", styles["th_right"]),
            Paragraph("J.m.", styles["th"]),
            Paragraph("Cena jedn.", styles["th_right"]),
            Paragraph("Wartość netto", styles["th_right"]),
        ]
    ]

    total_val = Decimal("0.00")
    for idx, item in enumerate(doc.items, start=1):
        val = Decimal(item.total_value or 0)
        total_val += val

        if doc.doc_type in ("PZ", "ZW"):
            loc_str = (
                item.effective_destination_location.full_code
                if item.effective_destination_location
                else "—"
            )
        elif doc.doc_type == "WZ":
            loc_str = (
                item.effective_source_location.full_code
                if item.effective_source_location
                else "—"
            )
        else:
            src_s = (
                item.effective_source_location.code
                if item.effective_source_location
                else "?"
            )
            dst_s = (
                item.effective_destination_location.code
                if item.effective_destination_location
                else "?"
            )
            loc_str = f"{src_s} → {dst_s}"

        prod_html = _escape(item.product.name if item.product else "")
        if item.fifo_allocations:
            prod_html += (
                f'<br/><font size="7" color="#52525b">'
                f"FIFO: {_escape(item.pz_sources_summary)}</font>"
            )

        table_data.append(
            [
                Paragraph(str(idx), styles["cell"]),
                Paragraph(_escape(item.product.sku if item.product else ""), styles["cell"]),
                Paragraph(prod_html, styles["cell"]),
                Paragraph(_escape(loc_str), styles["cell"]),
                Paragraph(fmt_qty(item.quantity), styles["cell_right"]),
                Paragraph(_escape(item.product.unit if item.product else ""), styles["cell"]),
                Paragraph(fmt_pln(item.unit_price), styles["cell_right"]),
                Paragraph(fmt_pln(val), styles["cell_bold_right"]),
            ]
        )

    if not doc.items:
        table_data.append(
            [
                Paragraph("—", styles["cell"]),
                Paragraph("", styles["cell"]),
                Paragraph("Brak pozycji na dokumencie", styles["cell"]),
                Paragraph("", styles["cell"]),
                Paragraph("", styles["cell"]),
                Paragraph("", styles["cell"]),
                Paragraph("", styles["cell"]),
                Paragraph(fmt_pln(0), styles["cell_right"]),
            ]
        )

    final_total = doc.total_value if doc.status == "CONFIRMED" else total_val
    table_data.append(
        [
            Paragraph("", styles["cell"]),
            Paragraph("", styles["cell"]),
            Paragraph("", styles["cell"]),
            Paragraph("", styles["cell"]),
            Paragraph("", styles["cell"]),
            Paragraph("", styles["cell"]),
            Paragraph("RAZEM:", styles["cell_bold_right"]),
            Paragraph(fmt_pln(final_total), styles["cell_bold_right"]),
        ]
    )

    items_table = Table(
        table_data,
        colWidths=[
            9 * mm,
            23 * mm,
            51 * mm,
            31 * mm,
            15 * mm,
            11 * mm,
            19 * mm,
            21 * mm,
        ],
        repeatRows=1,
    )
    items_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#27272a")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.HexColor("#fafafa")]),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#e4e4e7")),
                ("GRID", (0, 0), (-1, -2), 0.4, colors.HexColor("#d4d4d8")),
                ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#52525b")),
                ("LINEABOVE", (0, -1), (-1, -1), 1.0, colors.HexColor("#27272a")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(items_table)

    # Uwagi
    if doc.notes:
        story.append(Spacer(1, 5 * mm))
        story.append(Paragraph(f"<b>Uwagi:</b> {_escape(doc.notes)}", styles["cell"]))

    # Podpisy
    story.append(Spacer(1, 18 * mm))
    left_sig, right_sig = SIGNATURE_LABELS.get(
        doc.doc_type, ("Wystawił", "Potwierdził / Odebrał")
    )
    if doc.issued_by:
        left_sig = f"{left_sig}<br/><b>{_escape(doc.issued_by)}</b>"
    if doc.received_by:
        right_sig = f"{right_sig}<br/><b>{_escape(doc.received_by)}</b>"
    sig_table = Table(
        [
            [
                Paragraph("............................................................", styles["small_center"]),
                Paragraph("", styles["small_center"]),
                Paragraph("............................................................", styles["small_center"]),
            ],
            [
                Paragraph(left_sig, styles["small_center"]),
                Paragraph("", styles["small_center"]),
                Paragraph(right_sig, styles["small_center"]),
            ],
        ],
        colWidths=[75 * mm, 30 * mm, 75 * mm],
    )
    story.append(sig_table)


def generate_stock_documents_pdf(documents: list[StockDocument]) -> bytes:
    """Generuje plik PDF dla jednego lub wielu dokumentów magazynowych (PZ / WZ / MM)."""
    buffer = io.BytesIO()
    pdf = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=18 * mm,
        title="Dokument magazynowy – Magazyn",
    )
    styles = _build_styles()
    story: list = []

    for idx, doc in enumerate(documents):
        if idx > 0:
            story.append(PageBreak())
        _append_stock_document_story(story, doc, styles)

    pdf.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    return buffer.getvalue()


def generate_investment_report_pdf(report: dict) -> bytes:
    """Generuje raport PDF wartości materiałów wydanych i zarezerwowanych na inwestycjach."""
    buffer = io.BytesIO()
    pdf = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=18 * mm,
        title="Raport materiałów na inwestycjach – Magazyn",
    )
    styles = _build_styles()
    story: list = []

    inv = report.get("selected_investment")
    subtitle = (
        f"Inwestycja: {inv.code} – {inv.name}"
        if inv
        else "Zakres: Wszystkie inwestycje (zgodnie z wybranymi filtrami)"
    )

    story.append(Paragraph("MAGAZYN – RAPORT KOSZTÓW MATERIAŁÓW", styles["brand"]))
    story.append(Paragraph("ZESTAWIENIE MATERIAŁÓW NA INWESTYCJACH", styles["title"]))
    story.append(Paragraph(_escape(subtitle), styles["subtitle"]))
    story.append(Spacer(1, 3 * mm))
    story.append(HRFlowable(width="100%", thickness=1.2, color=colors.HexColor("#27272a")))
    story.append(Spacer(1, 5 * mm))

    # Podsumowanie
    kpi_rows = [
        [
            Paragraph(
                f"<b>Wydano na inwestycje (WZ):</b><br/>{fmt_pln(report['grand_total_value'])}",
                styles["meta_val"],
            ),
            Paragraph(
                f"<b>Aktywne rezerwacje (w magazynie):</b><br/>{fmt_pln(report['total_reserved_value'])}",
                styles["meta_val"],
            ),
            Paragraph(
                f"<b>Liczba pozycji wydań WZ:</b><br/>{report['items_count']}",
                styles["meta_val"],
            ),
        ]
    ]
    kpi_table = Table(kpi_rows, colWidths=[65 * mm, 65 * mm, 50 * mm])
    kpi_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4f4f5")),
                ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#d4d4d8")),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    story.append(kpi_table)
    story.append(Spacer(1, 6 * mm))

    # Tabela zbiorcza wg produktów
    story.append(Paragraph("1. Zestawienie zbiorcze zużytych materiałów (WZ)", styles["section"]))
    story.append(Spacer(1, 2 * mm))

    prod_rows = [
        [
            Paragraph("SKU", styles["th"]),
            Paragraph("Produkt / Materiał", styles["th"]),
            Paragraph("Kategoria", styles["th"]),
            Paragraph("Ilość", styles["th_right"]),
            Paragraph("Śr. cena", styles["th_right"]),
            Paragraph("Wartość netto", styles["th_right"]),
        ]
    ]
    for row in report["by_product"]:
        prod_rows.append(
            [
                Paragraph(_escape(row["sku"]), styles["cell"]),
                Paragraph(_escape(row["name"]), styles["cell"]),
                Paragraph(_escape(row["category"]), styles["cell"]),
                Paragraph(
                    f"{fmt_qty(row['total_quantity'])} {_escape(row['unit'])}",
                    styles["cell_right"],
                ),
                Paragraph(fmt_pln(row["avg_unit_price"]), styles["cell_right"]),
                Paragraph(fmt_pln(row["total_value"]), styles["cell_bold_right"]),
            ]
        )
    prod_rows.append(
        [
            Paragraph("", styles["cell"]),
            Paragraph("", styles["cell"]),
            Paragraph("", styles["cell"]),
            Paragraph("", styles["cell"]),
            Paragraph("RAZEM:", styles["cell_bold_right"]),
            Paragraph(fmt_pln(report["grand_total_value"]), styles["cell_bold_right"]),
        ]
    )
    prod_table = Table(
        prod_rows,
        colWidths=[24 * mm, 64 * mm, 30 * mm, 20 * mm, 20 * mm, 22 * mm],
        repeatRows=1,
    )
    prod_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#27272a")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.HexColor("#fafafa")]),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#e4e4e7")),
                ("GRID", (0, 0), (-1, -2), 0.4, colors.HexColor("#d4d4d8")),
                ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#52525b")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(prod_table)

    # Aktywne rezerwacje (jeśli są)
    if report["active_reservations"]:
        story.append(Spacer(1, 7 * mm))
        story.append(
            Paragraph(
                "2. Aktywne rezerwacje materiałów (nie wydane jeszcze z magazynu)",
                styles["section"],
            )
        )
        story.append(Spacer(1, 2 * mm))
        res_rows = [
            [
                Paragraph("Inwestycja", styles["th"]),
                Paragraph("SKU", styles["th"]),
                Paragraph("Materiał", styles["th"]),
                Paragraph("Lokalizacja", styles["th"]),
                Paragraph("Ilość", styles["th_right"]),
                Paragraph("Szac. wartość", styles["th_right"]),
            ]
        ]
        for r in report["active_reservations"]:
            res_rows.append(
                [
                    Paragraph(_escape(r.investment.code), styles["cell"]),
                    Paragraph(_escape(r.product.sku), styles["cell"]),
                    Paragraph(_escape(r.product.name), styles["cell"]),
                    Paragraph(_escape(r.location.full_code), styles["cell"]),
                    Paragraph(
                        f"{fmt_qty(r.quantity)} {_escape(r.product.unit)}",
                        styles["cell_right"],
                    ),
                    Paragraph(fmt_pln(r.estimated_value), styles["cell_bold_right"]),
                ]
            )
        res_table = Table(
            res_rows,
            colWidths=[24 * mm, 22 * mm, 58 * mm, 34 * mm, 20 * mm, 22 * mm],
            repeatRows=1,
        )
        res_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#3f3f46")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fafafa")]),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d4d4d8")),
                    ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#52525b")),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(res_table)

    pdf.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    return buffer.getvalue()


def generate_stocktake_pdf(summary: dict) -> bytes:
    """Generuje protokół różnic remanentowych w formacie PDF."""
    st = summary["stocktake"]
    buffer = io.BytesIO()
    pdf = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=18 * mm,
        title=f"Protokół remanentowy {st.code} – Magazyn",
    )
    styles = _build_styles()
    story: list = []

    story.append(Paragraph("MAGAZYN – INWENTARYZACJA / REMANENT", styles["brand"]))
    story.append(Paragraph(f"PROTOKÓŁ REMANENTOWY – {_escape(st.code)}", styles["title"]))
    story.append(
        Paragraph(
            f"{_escape(st.name)} | Zakres: {_escape(st.scope_label)} | Status: {_escape(st.status_label)}",
            styles["subtitle"],
        )
    )
    story.append(Spacer(1, 3 * mm))
    story.append(HRFlowable(width="100%", thickness=1.2, color=colors.HexColor("#27272a")))
    story.append(Spacer(1, 5 * mm))

    kpi = Table(
        [
            [
                Paragraph(
                    f"<b>Wartość księgowa:</b><br/>{fmt_pln(summary['system_total_value'])}",
                    styles["meta_val"],
                ),
                Paragraph(
                    f"<b>Nadwyżki ({summary['surplus_count']}):</b><br/>+{fmt_pln(summary['surplus_value'])}",
                    styles["meta_val"],
                ),
                Paragraph(
                    f"<b>Niedobory ({summary['shortage_count']}):</b><br/>-{fmt_pln(summary['shortage_value'])}",
                    styles["meta_val"],
                ),
                Paragraph(
                    f"<b>Bilans różnic:</b><br/>{fmt_pln(summary['net_difference_value'])}",
                    styles["meta_val"],
                ),
            ]
        ],
        colWidths=[45 * mm, 45 * mm, 45 * mm, 45 * mm],
    )
    kpi.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4f4f5")),
                ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#d4d4d8")),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(kpi)
    story.append(Spacer(1, 6 * mm))

    rows = [
        [
            Paragraph("Lokalizacja", styles["th"]),
            Paragraph("SKU", styles["th"]),
            Paragraph("Produkt", styles["th"]),
            Paragraph("Księgowo", styles["th_right"]),
            Paragraph("Z natury", styles["th_right"]),
            Paragraph("Różnica", styles["th_right"]),
            Paragraph("Wart. różnicy", styles["th_right"]),
        ]
    ]
    for it in summary["items"]:
        rows.append(
            [
                Paragraph(_escape(it.location.code), styles["cell"]),
                Paragraph(_escape(it.product.sku), styles["cell"]),
                Paragraph(_escape(it.product.name), styles["cell"]),
                Paragraph(fmt_qty(it.system_quantity), styles["cell_right"]),
                Paragraph(
                    fmt_qty(it.counted_quantity) if it.counted_quantity is not None else "—",
                    styles["cell_right"],
                ),
                Paragraph(it.difference_fmt, styles["cell_right"]),
                Paragraph(it.difference_value_fmt, styles["cell_bold_right"]),
            ]
        )

    tbl = Table(
        rows,
        colWidths=[20 * mm, 22 * mm, 58 * mm, 18 * mm, 18 * mm, 21 * mm, 23 * mm],
        repeatRows=1,
    )
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#27272a")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fafafa")]),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d4d4d8")),
                ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#52525b")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(tbl)
    story.append(Spacer(1, 18 * mm))

    sig = Table(
        [
            [
                Paragraph("............................................................", styles["small_center"]),
                Paragraph("", styles["small_center"]),
                Paragraph("............................................................", styles["small_center"]),
            ],
            [
                Paragraph("Komisja inwentaryzacyjna", styles["small_center"]),
                Paragraph("", styles["small_center"]),
                Paragraph("Zatwierdził (data i podpis)", styles["small_center"]),
            ],
        ],
        colWidths=[75 * mm, 30 * mm, 75 * mm],
    )
    story.append(sig)

    pdf.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    return buffer.getvalue()
