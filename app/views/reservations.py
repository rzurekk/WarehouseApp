from flask import flash, redirect
from flask_appbuilder import ModelView
from flask_appbuilder.actions import action
from flask_appbuilder.models.sqla.interface import SQLAInterface

from app.models import MaterialReservation
from app.services.inventory import InventoryError
from app.services.reservations import (
    ReservationError,
    fulfill_reservation_to_wz,
    release_reservation,
    validate_reservation,
)
from app.views.helpers import get_db_session, make_csv_response, make_xlsx_response


class MaterialReservationModelView(ModelView):
    datamodel = SQLAInterface(MaterialReservation)
    list_title = "Rezerwacje materiałów pod inwestycje"
    add_title = "Nowa rezerwacja materiału"
    edit_title = "Edytuj rezerwację materiału"
    show_title = "Szczegóły rezerwacji materiału"

    list_columns = [
        "investment",
        "product",
        "location",
        "quantity_fmt",
        "estimated_value_fmt",
        "status_badge",
        "reserved_at",
        "expires_at",
        "fulfilled_document",
        "notes",
    ]
    order_columns = ["reserved_at", "expires_at", "notes"]
    search_columns = [
        "investment",
        "product",
        "location",
        "status",
        "quantity",
        "reserved_at",
        "expires_at",
        "fulfilled_document",
        "notes",
    ]
    add_columns = [
        "investment",
        "product",
        "location",
        "quantity",
        "expires_at",
        "notes",
    ]
    edit_columns = add_columns
    show_columns = list_columns

    label_columns = {
        "investment": "Inwestycja",
        "product": "Produkt / Materiał",
        "location": "Lokalizacja (Regał / Półka)",
        "quantity": "Ilość do rezerwacji",
        "quantity_fmt": "Zarezerwowana ilość",
        "estimated_value_fmt": "Szacowana wartość",
        "status": "Status",
        "status_badge": "Status",
        "reserved_at": "Data rezerwacji",
        "expires_at": "Ważna do (opcjonalnie)",
        "fulfilled_document": "Dokument WZ (realizacja)",
        "notes": "Uwagi",
    }
    description_columns = {
        "quantity": "Rezerwacja blokuje ilość w stanie wolnym (towar zostaje fizycznie w magazynie).",
    }
    base_order = ("reserved_at", "desc")

    def pre_add(self, item: MaterialReservation):
        session = get_db_session()
        item.status = "ACTIVE"
        validate_reservation(session, item)

    def pre_update(self, item: MaterialReservation):
        if item.status != "ACTIVE":
            raise ReservationError(
                f"Nie można edytować rezerwacji w statusie '{item.status_label}'."
            )
        session = get_db_session()
        validate_reservation(session, item)

    def pre_delete(self, item: MaterialReservation):
        if item.status == "FULFILLED":
            raise ReservationError(
                "Nie można usunąć zrealizowanej rezerwacji powiązanej z dokumentem WZ."
            )

    @action(
        "fulfill_wz",
        "Zrealizuj rezerwację (utwórz i zatwierdź WZ)",
        "Utworzyć i zatwierdzić standardowy dokument WZ dla wybranych rezerwacji? Towar opuści magazyn.",
        "fa-truck",
        single=True,
    )
    def fulfill_wz_action(self, items):
        if not isinstance(items, list):
            items = [items]
        session = get_db_session()
        created_docs = []
        for res in items:
            try:
                doc = fulfill_reservation_to_wz(session, res)
                session.commit()
                created_docs.append(doc.doc_number)
            except (ReservationError, InventoryError) as exc:
                session.rollback()
                flash(str(exc), "danger")
        if created_docs:
            flash(
                f"Zrealizowano rezerwacje i wystawiono dokumenty WZ: {', '.join(created_docs)}.",
                "success",
            )
        self.update_redirect()
        return redirect(self.get_redirect())

    @action(
        "release_res",
        "Zwolnij / Anuluj rezerwację",
        "Zwolnić wybrane rezerwacje i przywrócić towar do stanu wolnego?",
        "fa-unlock",
        single=True,
    )
    def release_res_action(self, items):
        if not isinstance(items, list):
            items = [items]
        session = get_db_session()
        released = 0
        for res in items:
            try:
                release_reservation(session, res)
                session.commit()
                released += 1
            except ReservationError as exc:
                session.rollback()
                flash(str(exc), "danger")
        if released:
            flash(f"Zwolniono rezerwacje: {released}.", "info")
        self.update_redirect()
        return redirect(self.get_redirect())

    def _serialize_reservations(self, items: list[MaterialReservation]):
        headers = [
            "Inwestycja",
            "SKU",
            "Produkt",
            "Lokalizacja",
            "Zarezerwowana ilość",
            "Jednostka",
            "Szacowana wartość (PLN)",
            "Status",
            "Data rezerwacji",
            "Ważna do",
            "Dokument WZ",
            "Uwagi",
        ]
        rows = [
            [
                f"{r.investment.code} – {r.investment.name}" if r.investment else "",
                r.product.sku if r.product else "",
                r.product.name if r.product else "",
                r.location.full_code if r.location else "",
                r.quantity,
                r.product.unit if r.product else "",
                r.estimated_value,
                r.status_label,
                r.reserved_at.strftime("%Y-%m-%d %H:%M") if r.reserved_at else "",
                r.expires_at.isoformat() if r.expires_at else "",
                r.fulfilled_document.doc_number if r.fulfilled_document else "",
                r.notes or "",
            ]
            for r in items
        ]
        return headers, rows

    @action(
        "export_xlsx",
        "Eksportuj rezerwacje do Excel (.xlsx)",
        None,
        "fa-file-excel-o",
        single=False,
    )
    def export_xlsx_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_reservations(items)
        return make_xlsx_response("rezerwacje_materialow.xlsx", "Rezerwacje", headers, rows)

    @action(
        "export_csv",
        "Eksportuj rezerwacje do CSV",
        None,
        "fa-file-text-o",
        single=False,
    )
    def export_csv_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_reservations(items)
        return make_csv_response("rezerwacje_materialow.csv", headers, rows)
