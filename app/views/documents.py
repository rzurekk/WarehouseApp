from decimal import Decimal
from flask import abort, flash, redirect, request
from sqlalchemy.orm import joinedload
from wtforms import StringField
from wtforms.validators import Optional
from flask_appbuilder import BaseView, ModelView, expose, has_access
from flask_appbuilder.actions import action
from flask_appbuilder.fieldwidgets import BS3TextFieldWidget
from flask_appbuilder.models.filters import BaseFilter
from flask_appbuilder.models.sqla.filters import FilterEqual
from flask_appbuilder.models.sqla.interface import SQLAInterface

from app.models import (
    FifoAllocation,
    StockDocument,
    StockDocumentItem,
    StockLot,
)
from app.services.inventory import (
    InventoryError,
    cancel_document,
    confirm_document,
    generate_document_number,
    get_current_user_display,
)
from app.services.pdf import generate_stock_documents_pdf
from app.views.helpers import (
    get_db_session,
    make_csv_response,
    make_pdf_response,
    make_xlsx_response,
)


class FilterItemByDocType(BaseFilter):
    """Filtruje pozycje dokumentów (StockDocumentItem) wg typu dokumentu nagłówkowego (PZ / WZ)."""

    name = "Typ dokumentu"
    arg_name = "doc_type"

    def apply(self, query, value):
        return query.join(
            StockDocument, StockDocumentItem.document_id == StockDocument.id
        ).filter(StockDocument.doc_type == value)


# ---------------------------------------------------------------------------
# Partie magazynowe FIFO i powiązania PZ → WZ
# ---------------------------------------------------------------------------


class StockLotModelView(ModelView):
    """Podgląd partii / warstw magazynowych FIFO powiązanych z dokumentami PZ."""

    datamodel = SQLAInterface(StockLot)
    list_title = "Partie magazynowe (FIFO / powiązanie z PZ)"
    show_title = "Szczegóły partii FIFO"
    base_permissions = ["can_list", "can_show", "can_export_xlsx", "can_export_csv"]

    list_columns = [
        "received_date",
        "pz_reference",
        "product",
        "location",
        "initial_quantity_fmt",
        "remaining_quantity_fmt",
        "unit_price_fmt",
        "remaining_value_fmt",
        "status_badge",
    ]
    order_columns = ["received_date"]
    search_columns = [
        "received_date",
        "pz_document",
        "product",
        "location",
        "initial_quantity",
        "remaining_quantity",
        "unit_price",
    ]
    show_columns = [
        "received_date",
        "pz_document",
        "product",
        "location",
        "initial_quantity_fmt",
        "remaining_quantity_fmt",
        "unit_price_fmt",
        "remaining_value_fmt",
        "status_badge",
        "created_at",
    ]

    label_columns = {
        "received_date": "Data przyjęcia (FIFO)",
        "pz_document": "Dokument PZ",
        "pz_reference": "Dokument PZ",
        "product": "Produkt",
        "location": "Lokalizacja (Regał / Półka)",
        "initial_quantity": "Ilość początkowa",
        "initial_quantity_fmt": "Ilość z PZ",
        "remaining_quantity": "Pozostało",
        "remaining_quantity_fmt": "Pozostało na stanie",
        "unit_price": "Cena jedn. netto z PZ",
        "unit_price_fmt": "Cena z PZ",
        "remaining_value_fmt": "Wartość pozostała",
        "status_badge": "Status partii",
        "created_at": "Utworzono",
    }
    base_order = ("received_date", "asc")

    def _serialize_lots(self, items: list[StockLot]):
        headers = [
            "Data przyjęcia (FIFO)",
            "Dokument PZ",
            "SKU",
            "Produkt",
            "Lokalizacja",
            "Ilość początkowa",
            "Pozostało",
            "Jednostka",
            "Cena netto z PZ (PLN)",
            "Wartość pozostała (PLN)",
        ]
        rows = [
            [
                l.received_date.isoformat() if l.received_date else "",
                l.pz_reference,
                l.product.sku if l.product else "",
                l.product.name if l.product else "",
                l.location.full_code if l.location else "",
                l.initial_quantity,
                l.remaining_quantity,
                l.product.unit if l.product else "",
                l.unit_price,
                l.remaining_value,
            ]
            for l in items
        ]
        return headers, rows

    @action(
        "export_xlsx",
        "Eksportuj partie FIFO do Excel (.xlsx)",
        None,
        "fa-file-excel-o",
        single=False,
    )
    def export_xlsx_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_lots(items)
        return make_xlsx_response("partie_fifo.xlsx", "Partie FIFO", headers, rows)

    @action(
        "export_csv",
        "Eksportuj partie FIFO do CSV",
        None,
        "fa-file-text-o",
        single=False,
    )
    def export_csv_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_lots(items)
        return make_csv_response("partie_fifo.csv", headers, rows)


class FifoAllocationModelView(ModelView):
    """Ścisłe powiązania wydań WZ z dokumentami PZ (metoda FIFO)."""

    datamodel = SQLAInterface(FifoAllocation)
    list_title = "Powiązania FIFO (PZ → WZ)"
    show_title = "Szczegóły powiązania FIFO"
    base_permissions = ["can_list", "can_show", "can_export_xlsx", "can_export_csv"]

    list_columns = [
        "created_at",
        "wz_document",
        "pz_reference",
        "product",
        "location",
        "quantity_fmt",
        "unit_price_fmt",
        "total_value_fmt",
    ]
    order_columns = ["created_at"]
    search_columns = [
        "created_at",
        "wz_document",
        "pz_document",
        "product",
        "location",
        "quantity",
        "unit_price",
        "total_value",
    ]
    show_columns = [
        "created_at",
        "wz_document",
        "pz_document",
        "stock_lot",
        "product",
        "location",
        "quantity_fmt",
        "unit_price_fmt",
        "total_value_fmt",
    ]

    label_columns = {
        "created_at": "Data rozliczenia",
        "wz_document": "Dokument wydania (WZ)",
        "pz_document": "Źródłowy dokument PZ",
        "pz_reference": "Źródłowy dokument PZ",
        "stock_lot": "Partia FIFO",
        "product": "Produkt",
        "location": "Lokalizacja",
        "quantity": "Ilość",
        "quantity_fmt": "Zdjęta ilość",
        "unit_price": "Cena z PZ (PLN)",
        "unit_price_fmt": "Cena z PZ",
        "total_value": "Wartość (PLN)",
        "total_value_fmt": "Wartość netto",
    }
    base_order = ("id", "desc")

    def _serialize_allocs(self, items: list[FifoAllocation]):
        headers = [
            "Data",
            "Dokument WZ",
            "Źródłowa PZ",
            "SKU",
            "Produkt",
            "Lokalizacja",
            "Ilość",
            "Jednostka",
            "Cena netto z PZ (PLN)",
            "Wartość netto (PLN)",
        ]
        rows = [
            [
                a.created_at.strftime("%Y-%m-%d %H:%M") if a.created_at else "",
                a.wz_document.doc_number if a.wz_document else "",
                a.pz_reference,
                a.product.sku if a.product else "",
                a.product.name if a.product else "",
                a.location.full_code if a.location else "",
                a.quantity,
                a.product.unit if a.product else "",
                a.unit_price,
                a.total_value,
            ]
            for a in items
        ]
        return headers, rows

    @action(
        "export_xlsx",
        "Eksportuj powiązania FIFO do Excel (.xlsx)",
        None,
        "fa-file-excel-o",
        single=False,
    )
    def export_xlsx_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_allocs(items)
        return make_xlsx_response("powiazania_fifo.xlsx", "Powiązania FIFO", headers, rows)

    @action(
        "export_csv",
        "Eksportuj powiązania FIFO do CSV",
        None,
        "fa-file-text-o",
        single=False,
    )
    def export_csv_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_allocs(items)
        return make_csv_response("powiazania_fifo.csv", headers, rows)


# ---------------------------------------------------------------------------
# 1. Spersonalizowany widok PRZYJĘĆ ZEWNĘTRZNYCH (PZ) oraz ich pozycji
# ---------------------------------------------------------------------------


class PzItemModelView(ModelView):
    """Pozycje dokumentów PZ (wymagana cena zakupu netto i lokalizacja docelowa)."""

    datamodel = SQLAInterface(StockDocumentItem)
    route_base = "/pz-items"
    list_title = "Pozycje przyjęć (PZ)"
    add_title = "Dodaj pozycję do PZ"
    edit_title = "Edytuj pozycję PZ"
    show_title = "Szczegóły pozycji PZ"

    base_filters = [["document", FilterItemByDocType, "PZ"]]
    add_form_query_rel_fields = {
        "document": [
            ["doc_type", FilterEqual, "PZ"],
            ["status", FilterEqual, "DRAFT"],
        ]
    }
    edit_form_query_rel_fields = add_form_query_rel_fields

    list_columns = [
        "document",
        "product",
        "quantity_fmt",
        "unit_price_fmt",
        "total_value_fmt",
        "destination_location",
        "notes",
    ]
    order_columns = ["notes"]
    search_columns = [
        "document",
        "product",
        "destination_location",
        "quantity",
        "unit_price",
        "total_value",
        "notes",
    ]
    add_columns = [
        "document",
        "product",
        "quantity",
        "unit_price",
        "destination_location",
        "notes",
    ]
    edit_columns = add_columns
    show_columns = list_columns

    label_columns = {
        "document": "Dokument PZ",
        "product": "Produkt / Materiał",
        "quantity": "Ilość przyjmowana",
        "quantity_fmt": "Ilość",
        "unit_price": "Cena jedn. netto z faktury (PLN)",
        "unit_price_fmt": "Cena jedn. netto",
        "total_value": "Wartość netto (PLN)",
        "total_value_fmt": "Wartość netto",
        "destination_location": "Lokalizacja przyjęcia (puste = domyślna z nagłówka PZ)",
        "notes": "Uwagi",
    }
    description_columns = {
        "unit_price": "Wymagana cena zakupu netto – utworzy nową partię FIFO po zatwierdzeniu PZ.",
    }
    base_order = ("id", "desc")

    def _validate_pz_item(self, item: StockDocumentItem):
        if item.document and item.document.doc_type != "PZ":
            raise InventoryError("Ta pozycja musi należeć do dokumentu typu PZ.")
        if item.document and item.document.status != "DRAFT":
            raise InventoryError(
                f"Nie można modyfikować pozycji dokumentu {item.document.doc_number}, "
                f"ponieważ ma status '{item.document.status_label}'."
            )
        if item.unit_price is None:
            raise InventoryError(
                "Dla pozycji na dokumencie PZ wymagane jest podanie ceny jednostkowej netto."
            )
        if Decimal(item.unit_price) < 0:
            raise InventoryError("Cena jednostkowa netto nie może być ujemna.")
        item.total_value = (Decimal(item.quantity or 0) * Decimal(item.unit_price)).quantize(
            Decimal("0.01")
        )

    def pre_add(self, item: StockDocumentItem):
        self._validate_pz_item(item)

    def pre_update(self, item: StockDocumentItem):
        self._validate_pz_item(item)

    def pre_delete(self, item: StockDocumentItem):
        if item.document and item.document.status != "DRAFT":
            raise InventoryError(
                f"Nie można usuwać pozycji zatwierdzonego lub anulowanego dokumentu {item.document.doc_number}."
            )


class PzDocumentModelView(ModelView):
    """Spersonalizowany widok dokumentów PZ (Przyjęcia zewnętrzne)."""

    datamodel = SQLAInterface(StockDocument)
    route_base = "/pz"
    list_title = "Przyjęcia zewnętrzne (PZ)"
    add_title = "Nowe przyjęcie zewnętrzne (PZ)"
    edit_title = "Edytuj dokument PZ"
    show_title = "Dokument przyjęcia (PZ)"

    base_filters = [["doc_type", FilterEqual, "PZ"]]
    related_views = [PzItemModelView]

    list_columns = [
        "doc_number",
        "status_badge",
        "doc_date",
        "supplier_summary",
        "external_doc_ref",
        "destination_location",
        "items_count",
        "total_value_fmt",
        "pdf_link",
    ]
    order_columns = ["doc_number", "doc_date", "external_doc_ref"]
    search_columns = [
        "doc_number",
        "status",
        "doc_date",
        "supplier_name",
        "supplier_tax_id",
        "external_doc_ref",
        "destination_location",
        "total_value",
        "notes",
    ]
    add_columns = [
        "doc_number",
        "doc_date",
        "supplier_name",
        "supplier_tax_id",
        "external_doc_ref",
        "destination_location",
        "notes",
    ]
    edit_columns = add_columns
    show_columns = [
        "doc_number",
        "status_badge",
        "doc_date",
        "supplier_name",
        "supplier_tax_id",
        "external_doc_ref",
        "destination_location",
        "issued_by",
        "items_count",
        "total_value_fmt",
        "pdf_link",
        "confirmed_at",
        "notes",
        "created_at",
    ]

    add_form_extra_fields = {
        "doc_number": StringField(
            "Numer PZ (zostaw puste dla autogeneracji)",
            widget=BS3TextFieldWidget(),
            validators=[Optional()],
        )
    }
    edit_form_extra_fields = add_form_extra_fields

    label_columns = {
        "doc_number": "Numer PZ",
        "status": "Status",
        "status_badge": "Status",
        "doc_date": "Data przyjęcia",
        "supplier_name": "Dostawca (nazwa firmy)",
        "supplier_tax_id": "NIP dostawcy",
        "supplier_summary": "Dostawca",
        "external_doc_ref": "Nr faktury / WZ dostawcy",
        "destination_location": "Domyślna lokalizacja przyjęcia (Regał / Półka)",
        "issued_by": "Przyjmujący (auto)",
        "items_count": "Pozycje",
        "total_value": "Wartość netto (PLN)",
        "total_value_fmt": "Wartość netto",
        "pdf_link": "Wydruk PDF",
        "confirmed_at": "Data zatwierdzenia",
        "notes": "Uwagi",
        "created_at": "Utworzono",
    }
    description_columns = {
        "doc_number": "Puste = autogeneracja w formacie PZ/0001/2026.",
        "supplier_name": "Wpisz bezpośrednio dla tej dostawy (obsługuje również jednorazowych dostawców).",
        "external_doc_ref": "Numer faktury zakupu lub dokumentu dostawy od dostawcy.",
    }
    base_order = ("doc_date", "desc")

    def pre_add(self, item: StockDocument):
        session = get_db_session()
        item.doc_type = "PZ"
        if not item.doc_number or not item.doc_number.strip():
            item.doc_number = generate_document_number(session, "PZ", item.doc_date)
        item.status = "DRAFT"
        current_user = get_current_user_display()
        if current_user:
            item.issued_by = current_user

    def pre_update(self, item: StockDocument):
        if item.status != "DRAFT":
            raise InventoryError(
                f"Dokument {item.doc_number} jest już zatwierdzony lub anulowany i nie podlega edycji."
            )
        item.doc_type = "PZ"

    def pre_delete(self, item: StockDocument):
        if item.status == "CONFIRMED":
            raise InventoryError(
                f"Nie można usunąć zatwierdzonego dokumentu {item.doc_number}. "
                "Użyj akcji 'Anuluj / Stornuj PZ'."
            )

    @action(
        "confirm_pz",
        "Zatwierdź PZ (utwórz partie FIFO)",
        "Zatwierdzić wybrane dokumenty PZ i wprowadzić partie FIFO na stan magazynu?",
        "fa-check-circle",
        single=True,
    )
    def confirm_pz_action(self, items):
        if not isinstance(items, list):
            items = [items]
        session = get_db_session()
        confirmed = []
        for doc in items:
            try:
                confirm_document(session, doc)
                session.commit()
                confirmed.append(doc.doc_number)
            except InventoryError as exc:
                session.rollback()
                flash(str(exc), "danger")
        if confirmed:
            flash(f"Zatwierdzono dokumenty PZ (utworzono partie FIFO): {', '.join(confirmed)}.", "success")
        self.update_redirect()
        return redirect(self.get_redirect())

    @action(
        "cancel_pz",
        "Anuluj / Stornuj PZ",
        "Anulować wybrane dokumenty PZ? (Możliwe tylko jeśli partie nie zostały jeszcze wydane na WZ.)",
        "fa-ban",
        single=True,
    )
    def cancel_pz_action(self, items):
        if not isinstance(items, list):
            items = [items]
        session = get_db_session()
        cancelled = []
        for doc in items:
            try:
                cancel_document(session, doc)
                session.commit()
                cancelled.append(doc.doc_number)
            except InventoryError as exc:
                session.rollback()
                flash(str(exc), "danger")
        if cancelled:
            flash(f"Anulowano dokumenty PZ: {', '.join(cancelled)}.", "warning")
        self.update_redirect()
        return redirect(self.get_redirect())

    @action("export_pdf", "Pobierz PZ jako PDF", None, "fa-file-pdf-o", single=False)
    def export_pdf_action(self, items):
        if not isinstance(items, list):
            items = [items]
        payload = generate_stock_documents_pdf(items)
        filename = (
            f"{items[0].doc_number.replace('/', '_')}.pdf"
            if len(items) == 1
            else "dokumenty_pz.pdf"
        )
        return make_pdf_response(filename, payload, inline=False)

    def _serialize_pz(self, items: list[StockDocument]):
        headers = [
            "Numer PZ",
            "Status",
            "Data przyjęcia",
            "Dostawca",
            "NIP",
            "Nr faktury / dok. zewn.",
            "Lokalizacja domyślna",
            "Liczba pozycji",
            "Wartość netto (PLN)",
            "Uwagi",
        ]
        rows = [
            [
                d.doc_number,
                d.status_label,
                d.doc_date.isoformat() if d.doc_date else "",
                d.supplier_name or "",
                d.supplier_tax_id or "",
                d.external_doc_ref or "",
                d.destination_location.full_code if d.destination_location else "",
                d.items_count,
                d.total_value if d.status == "CONFIRMED" else d.computed_total_value,
                d.notes or "",
            ]
            for d in items
        ]
        return headers, rows

    @action("export_xlsx", "Eksportuj PZ do Excel (.xlsx)", None, "fa-file-excel-o", single=False)
    def export_xlsx_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_pz(items)
        return make_xlsx_response("przyjecia_pz.xlsx", "Przyjęcia PZ", headers, rows)

    @action("export_csv", "Eksportuj PZ do CSV", None, "fa-file-text-o", single=False)
    def export_csv_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_pz(items)
        return make_csv_response("przyjecia_pz.csv", headers, rows)


# ---------------------------------------------------------------------------
# 2. Spersonalizowany widok WYDAŃ ZEWNĘTRZNYCH (WZ) oraz ich pozycji (FIFO)
# ---------------------------------------------------------------------------


class WzItemModelView(ModelView):
    """Pozycje dokumentów WZ (bez ręcznej ceny – ścisłe rozliczenie FIFO z najstarszych PZ)."""

    datamodel = SQLAInterface(StockDocumentItem)
    route_base = "/wz-items"
    list_title = "Pozycje wydań (WZ)"
    add_title = "Dodaj pozycję do WZ"
    edit_title = "Edytuj pozycję WZ"
    show_title = "Szczegóły pozycji WZ"

    base_filters = [["document", FilterItemByDocType, "WZ"]]
    add_form_query_rel_fields = {
        "document": [
            ["doc_type", FilterEqual, "WZ"],
            ["status", FilterEqual, "DRAFT"],
        ]
    }
    edit_form_query_rel_fields = add_form_query_rel_fields

    list_columns = [
        "document",
        "product",
        "quantity_fmt",
        "unit_price_fmt",
        "total_value_fmt",
        "pz_sources_summary",
        "source_location",
        "notes",
    ]
    order_columns = ["notes"]
    search_columns = [
        "document",
        "product",
        "source_location",
        "quantity",
        "total_value",
        "notes",
    ]
    # Bez unit_price – cena i wartość WZ naliczają się ściśle metodą FIFO z PZ!
    add_columns = [
        "document",
        "product",
        "quantity",
        "source_location",
        "notes",
    ]
    edit_columns = add_columns
    show_columns = list_columns

    label_columns = {
        "document": "Dokument WZ",
        "product": "Produkt / Materiał",
        "quantity": "Ilość wydawana",
        "quantity_fmt": "Ilość",
        "unit_price_fmt": "Cena FIFO",
        "total_value": "Wartość FIFO (PLN)",
        "total_value_fmt": "Wartość FIFO",
        "pz_sources_summary": "Źródłowe PZ (FIFO)",
        "source_location": "Lokalizacja wydania (puste = domyślna z nagłówka WZ)",
        "notes": "Uwagi",
    }
    base_order = ("id", "desc")

    def _validate_wz_item(self, item: StockDocumentItem):
        if item.document and item.document.doc_type != "WZ":
            raise InventoryError("Ta pozycja musi należeć do dokumentu typu WZ.")
        if item.document and item.document.status != "DRAFT":
            raise InventoryError(
                f"Nie można modyfikować pozycji dokumentu {item.document.doc_number}, "
                f"ponieważ ma status '{item.document.status_label}'."
            )
        item.unit_price = None
        item.total_value = Decimal("0.00")

    def pre_add(self, item: StockDocumentItem):
        self._validate_wz_item(item)

    def pre_update(self, item: StockDocumentItem):
        self._validate_wz_item(item)

    def pre_delete(self, item: StockDocumentItem):
        if item.document and item.document.status != "DRAFT":
            raise InventoryError(
                f"Nie można usuwać pozycji zatwierdzonego lub anulowanego dokumentu {item.document.doc_number}."
            )


class WzDocumentModelView(ModelView):
    """Spersonalizowany widok dokumentów WZ (Wydania zewnętrzne z FIFO, osobą wydającą i pobierającą)."""

    datamodel = SQLAInterface(StockDocument)
    route_base = "/wz"
    list_title = "Wydania zewnętrzne (WZ)"
    add_title = "Nowe wydanie zewnętrzne (WZ)"
    edit_title = "Edytuj dokument WZ"
    show_title = "Dokument wydania (WZ)"

    base_filters = [["doc_type", FilterEqual, "WZ"]]
    related_views = [WzItemModelView, FifoAllocationModelView]

    list_columns = [
        "doc_number",
        "status_badge",
        "doc_date",
        "investment",
        "purpose",
        "issued_by",
        "received_by",
        "pz_links_summary",
        "items_count",
        "total_value_fmt",
        "pdf_link",
    ]
    order_columns = ["doc_number", "doc_date", "purpose", "issued_by", "received_by"]
    search_columns = [
        "doc_number",
        "status",
        "doc_date",
        "investment",
        "purpose",
        "issued_by",
        "received_by",
        "source_location",
        "total_value",
        "notes",
    ]
    # Osoba wydająca (issued_by) wypełniana automatycznie; brak pól dostawcy/PZ!
    add_columns = [
        "doc_number",
        "doc_date",
        "investment",
        "purpose",
        "received_by",
        "source_location",
        "notes",
    ]
    edit_columns = add_columns
    show_columns = [
        "doc_number",
        "status_badge",
        "doc_date",
        "investment",
        "purpose",
        "issued_by",
        "received_by",
        "source_location",
        "pz_links_summary",
        "items_count",
        "total_value_fmt",
        "pdf_link",
        "confirmed_at",
        "notes",
        "created_at",
    ]

    add_form_extra_fields = {
        "doc_number": StringField(
            "Numer WZ (zostaw puste dla autogeneracji)",
            widget=BS3TextFieldWidget(),
            validators=[Optional()],
        )
    }
    edit_form_extra_fields = add_form_extra_fields

    label_columns = {
        "doc_number": "Numer WZ",
        "status": "Status",
        "status_badge": "Status",
        "doc_date": "Data wydania",
        "investment": "Inwestycja (opcjonalnie)",
        "purpose": "Przeznaczenie",
        "issued_by": "Osoba wydająca (auto)",
        "received_by": "Osoba pobierająca",
        "source_location": "Domyślna lokalizacja wydania (Regał / Półka)",
        "pz_links_summary": "Źródłowe PZ (FIFO)",
        "items_count": "Pozycje",
        "total_value": "Wartość FIFO (PLN)",
        "total_value_fmt": "Wartość netto (FIFO)",
        "pdf_link": "Wydruk PDF",
        "confirmed_at": "Data zatwierdzenia",
        "notes": "Uwagi",
        "created_at": "Utworzono",
    }
    description_columns = {
        "doc_number": "Puste = autogeneracja w formacie WZ/0001/2026.",
        "investment": "Opcjonalnie przypisz inwestycję – wartość z FIFO doliczy się automatycznie do jej kosztów.",
        "purpose": "Cel wydania materiału (np. montaż rozdzielnicy, prace serwisowe, etap II).",
        "received_by": "Imię i nazwisko osoby fizycznie pobierającej towar (osobno od przeznaczenia). Osoba wydająca zapisywana jest automatycznie.",
    }
    base_order = ("doc_date", "desc")

    def pre_add(self, item: StockDocument):
        session = get_db_session()
        item.doc_type = "WZ"
        if not item.doc_number or not item.doc_number.strip():
            item.doc_number = generate_document_number(session, "WZ", item.doc_date)
        item.status = "DRAFT"
        current_user = get_current_user_display()
        if current_user:
            item.issued_by = current_user

    def pre_update(self, item: StockDocument):
        if item.status != "DRAFT":
            raise InventoryError(
                f"Dokument {item.doc_number} jest już zatwierdzony lub anulowany i nie podlega edycji."
            )
        item.doc_type = "WZ"

    def pre_delete(self, item: StockDocument):
        if item.status == "CONFIRMED":
            raise InventoryError(
                f"Nie można usunąć zatwierdzonego dokumentu {item.doc_number}. "
                "Użyj akcji 'Anuluj / Stornuj WZ'."
            )

    @action(
        "confirm_wz",
        "Zatwierdź WZ (zdejmij stany FIFO)",
        "Zatwierdzić wybrane dokumenty WZ i rozliczyć wydanie metodą FIFO z najstarszych PZ?",
        "fa-check-circle",
        single=True,
    )
    def confirm_wz_action(self, items):
        if not isinstance(items, list):
            items = [items]
        session = get_db_session()
        confirmed = []
        for doc in items:
            try:
                confirm_document(session, doc)
                session.commit()
                confirmed.append(doc.doc_number)
            except InventoryError as exc:
                session.rollback()
                flash(str(exc), "danger")
        if confirmed:
            flash(f"Zatwierdzono dokumenty WZ (rozliczono FIFO): {', '.join(confirmed)}.", "success")
        self.update_redirect()
        return redirect(self.get_redirect())

    @action(
        "cancel_wz",
        "Anuluj / Stornuj WZ",
        "Anulować wybrane dokumenty WZ i zwrócić wydany towar na oryginalne partie PZ?",
        "fa-ban",
        single=True,
    )
    def cancel_wz_action(self, items):
        if not isinstance(items, list):
            items = [items]
        session = get_db_session()
        cancelled = []
        for doc in items:
            try:
                cancel_document(session, doc)
                session.commit()
                cancelled.append(doc.doc_number)
            except InventoryError as exc:
                session.rollback()
                flash(str(exc), "danger")
        if cancelled:
            flash(f"Anulowano dokumenty WZ (zwrócono partie FIFO): {', '.join(cancelled)}.", "warning")
        self.update_redirect()
        return redirect(self.get_redirect())

    @action("export_pdf", "Pobierz WZ jako PDF", None, "fa-file-pdf-o", single=False)
    def export_pdf_action(self, items):
        if not isinstance(items, list):
            items = [items]
        payload = generate_stock_documents_pdf(items)
        filename = (
            f"{items[0].doc_number.replace('/', '_')}.pdf"
            if len(items) == 1
            else "dokumenty_wz.pdf"
        )
        return make_pdf_response(filename, payload, inline=False)

    def _serialize_wz(self, items: list[StockDocument]):
        headers = [
            "Numer WZ",
            "Status",
            "Data wydania",
            "Inwestycja",
            "Przeznaczenie",
            "Osoba wydająca",
            "Osoba pobierająca",
            "Źródłowe PZ (FIFO)",
            "Liczba pozycji",
            "Wartość netto FIFO (PLN)",
            "Uwagi",
        ]
        rows = [
            [
                d.doc_number,
                d.status_label,
                d.doc_date.isoformat() if d.doc_date else "",
                f"{d.investment.code} – {d.investment.name}" if d.investment else "",
                d.purpose or "",
                d.issued_by or "",
                d.received_by or "",
                d.pz_links_summary,
                d.items_count,
                d.total_value if d.status == "CONFIRMED" else d.computed_total_value,
                d.notes or "",
            ]
            for d in items
        ]
        return headers, rows

    @action("export_xlsx", "Eksportuj WZ do Excel (.xlsx)", None, "fa-file-excel-o", single=False)
    def export_xlsx_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_wz(items)
        return make_xlsx_response("wydania_wz.xlsx", "Wydania WZ", headers, rows)

    @action("export_csv", "Eksportuj WZ do CSV", None, "fa-file-text-o", single=False)
    def export_csv_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_wz(items)
        return make_csv_response("wydania_wz.csv", headers, rows)


# ---------------------------------------------------------------------------
# 3. Spersonalizowany widok ZWROTÓW Z PRODUKCJI (ZW) oraz ich pozycji (FIFO)
# ---------------------------------------------------------------------------


class ZwItemModelView(ModelView):
    """Pozycje dokumentów ZW (bez ręcznej ceny – zwrot wraca dokładnie na partie FIFO z WZ)."""

    datamodel = SQLAInterface(StockDocumentItem)
    route_base = "/zw-items"
    list_title = "Pozycje zwrotów (ZW)"
    add_title = "Dodaj pozycję do ZW"
    edit_title = "Edytuj pozycję ZW"
    show_title = "Szczegóły pozycji ZW"

    base_filters = [["document", FilterItemByDocType, "ZW"]]
    add_form_query_rel_fields = {
        "document": [
            ["doc_type", FilterEqual, "ZW"],
            ["status", FilterEqual, "DRAFT"],
        ]
    }
    edit_form_query_rel_fields = add_form_query_rel_fields

    list_columns = [
        "document",
        "product",
        "quantity_fmt",
        "unit_price_fmt",
        "total_value_fmt",
        "pz_sources_summary",
        "destination_location",
        "notes",
    ]
    order_columns = ["notes"]
    search_columns = [
        "document",
        "product",
        "destination_location",
        "quantity",
        "total_value",
        "notes",
    ]
    add_columns = [
        "document",
        "product",
        "quantity",
        "destination_location",
        "notes",
    ]
    edit_columns = add_columns
    show_columns = list_columns

    label_columns = {
        "document": "Dokument ZW",
        "product": "Zwracany materiał / produkt",
        "quantity": "Zwracana ilość",
        "quantity_fmt": "Ilość",
        "unit_price_fmt": "Cena FIFO",
        "total_value": "Wartość zwrotu (PLN)",
        "total_value_fmt": "Wartość zwrotu",
        "pz_sources_summary": "Zwrócono na partie PZ (FIFO)",
        "destination_location": "Lokalizacja zwrotu (puste = pierwotna z WZ)",
        "notes": "Uwagi",
    }
    base_order = ("id", "desc")

    def _validate_zw_item(self, item: StockDocumentItem):
        if item.document and item.document.doc_type != "ZW":
            raise InventoryError("Ta pozycja musi należeć do dokumentu typu ZW.")
        if item.document and item.document.status != "DRAFT":
            raise InventoryError(
                f"Nie można modyfikować pozycji dokumentu {item.document.doc_number}, "
                f"ponieważ ma status '{item.document.status_label}'."
            )
        item.unit_price = None
        item.total_value = Decimal("0.00")

    def pre_add(self, item: StockDocumentItem):
        self._validate_zw_item(item)

    def pre_update(self, item: StockDocumentItem):
        self._validate_zw_item(item)

    def pre_delete(self, item: StockDocumentItem):
        if item.document and item.document.status != "DRAFT":
            raise InventoryError(
                f"Nie można usuwać pozycji zatwierdzonego lub anulowanego dokumentu {item.document.doc_number}."
            )


class ZwDocumentModelView(ModelView):
    """Spersonalizowany widok dokumentów ZW (Zwroty niewykorzystanych materiałów z produkcji)."""

    datamodel = SQLAInterface(StockDocument)
    route_base = "/zw"
    list_title = "Zwroty z produkcji (ZW)"
    add_title = "Nowy zwrot z produkcji (ZW)"
    edit_title = "Edytuj dokument ZW"
    show_title = "Dokument zwrotu (ZW)"

    base_filters = [["doc_type", FilterEqual, "ZW"]]
    add_form_query_rel_fields = {
        "parent_document": [
            ["doc_type", FilterEqual, "WZ"],
            ["status", FilterEqual, "CONFIRMED"],
        ]
    }
    edit_form_query_rel_fields = add_form_query_rel_fields
    related_views = [ZwItemModelView, FifoAllocationModelView]

    list_columns = [
        "doc_number",
        "status_badge",
        "doc_date",
        "parent_document",
        "investment",
        "purpose",
        "received_by",
        "issued_by",
        "pz_links_summary",
        "items_count",
        "total_value_fmt",
        "pdf_link",
    ]
    order_columns = ["doc_number", "doc_date", "purpose", "issued_by", "received_by"]
    search_columns = [
        "doc_number",
        "status",
        "doc_date",
        "parent_document",
        "investment",
        "purpose",
        "issued_by",
        "received_by",
        "destination_location",
        "total_value",
        "notes",
    ]
    add_columns = [
        "doc_number",
        "doc_date",
        "parent_document",
        "purpose",
        "received_by",
        "destination_location",
        "notes",
    ]
    edit_columns = add_columns
    show_columns = [
        "doc_number",
        "status_badge",
        "doc_date",
        "parent_document",
        "investment",
        "purpose",
        "received_by",
        "issued_by",
        "destination_location",
        "pz_links_summary",
        "items_count",
        "total_value_fmt",
        "pdf_link",
        "confirmed_at",
        "notes",
        "created_at",
    ]

    add_form_extra_fields = {
        "doc_number": StringField(
            "Numer ZW (zostaw puste dla autogeneracji)",
            widget=BS3TextFieldWidget(),
            validators=[Optional()],
        )
    }
    edit_form_extra_fields = add_form_extra_fields

    label_columns = {
        "doc_number": "Numer ZW",
        "status": "Status",
        "status_badge": "Status",
        "doc_date": "Data zwrotu",
        "parent_document": "Źródłowy dokument WZ",
        "investment": "Inwestycja (z WZ)",
        "purpose": "Powód zwrotu",
        "received_by": "Osoba zwracająca z produkcji",
        "issued_by": "Przyjmujący zwrot na magazyn (auto)",
        "destination_location": "Lokalizacja zwrotu (puste = z WZ)",
        "pz_links_summary": "Zwrócone partie PZ (FIFO)",
        "items_count": "Pozycje",
        "total_value": "Wartość zwrotu (PLN)",
        "total_value_fmt": "Wartość zwrotu (FIFO)",
        "pdf_link": "Wydruk PDF",
        "confirmed_at": "Data zatwierdzenia",
        "notes": "Uwagi",
        "created_at": "Utworzono",
    }
    description_columns = {
        "doc_number": "Puste = autogeneracja w formacie ZW/0001/2026.",
        "parent_document": "Wybierz zatwierdzony dokument WZ, z którego zwracany jest materiał. Inwestycja zostanie odziedziczona automatycznie.",
        "purpose": "Np. nadmiar materiału po zakończeniu etapu, zmiana projektu.",
        "received_by": "Imię i nazwisko osoby oddającej materiał z produkcji na magazyn.",
    }
    base_order = ("doc_date", "desc")

    def pre_add(self, item: StockDocument):
        session = get_db_session()
        item.doc_type = "ZW"
        if not item.doc_number or not item.doc_number.strip():
            item.doc_number = generate_document_number(session, "ZW", item.doc_date)
        item.status = "DRAFT"
        if item.parent_document is not None:
            if item.investment_id is None:
                item.investment_id = item.parent_document.investment_id
            if item.destination_location_id is None:
                item.destination_location_id = item.parent_document.source_location_id
        current_user = get_current_user_display()
        if current_user:
            item.issued_by = current_user

    def pre_update(self, item: StockDocument):
        if item.status != "DRAFT":
            raise InventoryError(
                f"Dokument {item.doc_number} jest już zatwierdzony lub anulowany i nie podlega edycji."
            )
        item.doc_type = "ZW"
        if item.parent_document is not None:
            item.investment_id = item.parent_document.investment_id

    def pre_delete(self, item: StockDocument):
        if item.status == "CONFIRMED":
            raise InventoryError(
                f"Nie można usunąć zatwierdzonego dokumentu {item.doc_number}. "
                "Użyj akcji 'Anuluj / Stornuj ZW'."
            )

    @action(
        "confirm_zw",
        "Zatwierdź ZW (zwróć na partie FIFO)",
        "Zatwierdzić wybrane zwroty ZW, przywrócić ilości na oryginalne partie FIFO i pomniejszyć koszt inwestycji?",
        "fa-check-circle",
        single=True,
    )
    def confirm_zw_action(self, items):
        if not isinstance(items, list):
            items = [items]
        session = get_db_session()
        confirmed = []
        for doc in items:
            try:
                confirm_document(session, doc)
                session.commit()
                confirmed.append(doc.doc_number)
            except InventoryError as exc:
                session.rollback()
                flash(str(exc), "danger")
        if confirmed:
            flash(f"Zatwierdzono zwroty ZW (przywrócono partie FIFO): {', '.join(confirmed)}.", "success")
        self.update_redirect()
        return redirect(self.get_redirect())

    @action(
        "cancel_zw",
        "Anuluj / Stornuj ZW",
        "Anulować wybrane zwroty ZW?",
        "fa-ban",
        single=True,
    )
    def cancel_zw_action(self, items):
        if not isinstance(items, list):
            items = [items]
        session = get_db_session()
        cancelled = []
        for doc in items:
            try:
                cancel_document(session, doc)
                session.commit()
                cancelled.append(doc.doc_number)
            except InventoryError as exc:
                session.rollback()
                flash(str(exc), "danger")
        if cancelled:
            flash(f"Anulowano zwroty ZW: {', '.join(cancelled)}.", "warning")
        self.update_redirect()
        return redirect(self.get_redirect())

    @action("export_pdf", "Pobierz ZW jako PDF", None, "fa-file-pdf-o", single=False)
    def export_pdf_action(self, items):
        if not isinstance(items, list):
            items = [items]
        payload = generate_stock_documents_pdf(items)
        filename = (
            f"{items[0].doc_number.replace('/', '_')}.pdf"
            if len(items) == 1
            else "zwroty_zw.pdf"
        )
        return make_pdf_response(filename, payload, inline=False)

    def _serialize_zw(self, items: list[StockDocument]):
        headers = [
            "Numer ZW",
            "Status",
            "Data zwrotu",
            "Źródłowy WZ",
            "Inwestycja",
            "Powód zwrotu",
            "Osoba zwracająca",
            "Przyjmujący na magazyn",
            "Zwrócone partie PZ (FIFO)",
            "Liczba pozycji",
            "Wartość zwrotu FIFO (PLN)",
            "Uwagi",
        ]
        rows = [
            [
                d.doc_number,
                d.status_label,
                d.doc_date.isoformat() if d.doc_date else "",
                d.parent_document.doc_number if d.parent_document else "",
                f"{d.investment.code} – {d.investment.name}" if d.investment else "",
                d.purpose or "",
                d.received_by or "",
                d.issued_by or "",
                d.pz_links_summary,
                d.items_count,
                d.total_value if d.status == "CONFIRMED" else d.computed_total_value,
                d.notes or "",
            ]
            for d in items
        ]
        return headers, rows

    @action("export_xlsx", "Eksportuj ZW do Excel (.xlsx)", None, "fa-file-excel-o", single=False)
    def export_xlsx_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_zw(items)
        return make_xlsx_response("zwroty_zw.xlsx", "Zwroty ZW", headers, rows)

    @action("export_csv", "Eksportuj ZW do CSV", None, "fa-file-text-o", single=False)
    def export_csv_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_zw(items)
        return make_csv_response("zwroty_zw.csv", headers, rows)


# ---------------------------------------------------------------------------
# Podgląd i wydruk PDF pojedynczego dokumentu (PZ / WZ / ZW)
# ---------------------------------------------------------------------------


class DocumentPdfView(BaseView):
    """Bezpośredni podgląd / pobranie pojedynczego dokumentu (PZ / WZ) w formacie PDF."""

    route_base = "/pdf"

    @expose("/document/<int:doc_id>")
    @has_access
    def document_pdf(self, doc_id: int):
        session = get_db_session()
        doc = (
            session.query(StockDocument)
            .options(
                joinedload(StockDocument.items).joinedload(StockDocumentItem.product),
                joinedload(StockDocument.items).joinedload(
                    StockDocumentItem.source_location
                ),
                joinedload(StockDocument.items).joinedload(
                    StockDocumentItem.destination_location
                ),
                joinedload(StockDocument.items)
                .joinedload(StockDocumentItem.fifo_allocations)
                .joinedload(FifoAllocation.pz_document),
                joinedload(StockDocument.fifo_allocations).joinedload(
                    FifoAllocation.pz_document
                ),
                joinedload(StockDocument.investment),
                joinedload(StockDocument.source_location),
                joinedload(StockDocument.destination_location),
            )
            .filter(StockDocument.id == doc_id)
            .first()
        )
        if doc is None:
            abort(404)

        payload = generate_stock_documents_pdf([doc])
        safe_num = doc.doc_number.replace("/", "_")
        download = request.args.get("download") == "1"
        return make_pdf_response(f"{safe_num}.pdf", payload, inline=not download)
