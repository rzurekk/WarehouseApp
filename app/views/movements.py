from flask_appbuilder import ModelView
from flask_appbuilder.actions import action
from flask_appbuilder.models.sqla.interface import SQLAInterface

from app.models import StockMovement
from app.views.helpers import make_csv_response, make_xlsx_response


class StockMovementModelView(ModelView):
    datamodel = SQLAInterface(StockMovement)
    list_title = "Historia ruchów magazynowych (Rejestr)"
    show_title = "Szczegóły ruchu magazynowego"
    base_permissions = ["can_list", "can_show", "can_export_xlsx", "can_export_csv"]

    list_columns = [
        "movement_date",
        "movement_type_label",
        "reference",
        "product",
        "location",
        "investment",
        "quantity_change_badge",
        "quantity_after",
        "total_value_fmt",
    ]
    order_columns = ["movement_date", "reference", "quantity_after"]
    search_columns = [
        "movement_date",
        "movement_type",
        "reference",
        "product",
        "location",
        "document",
        "investment",
        "stocktake",
        "quantity_change",
        "total_value",
        "notes",
    ]
    show_columns = [
        "movement_date",
        "movement_type_label",
        "reference",
        "product",
        "location",
        "document",
        "investment",
        "stocktake",
        "quantity_change_badge",
        "quantity_after",
        "unit_price",
        "total_value_fmt",
        "notes",
    ]

    label_columns = {
        "movement_date": "Data i czas",
        "movement_type": "Kod operacji",
        "movement_type_label": "Typ operacji",
        "reference": "Dokument / Numer ref.",
        "product": "Produkt",
        "location": "Lokalizacja (Regał / Półka)",
        "document": "Dokument magazynowy",
        "investment": "Inwestycja",
        "stocktake": "Remanent",
        "quantity_change": "Zmiana ilości",
        "quantity_change_badge": "Zmiana ilości",
        "quantity_after": "Stan po operacji",
        "unit_price": "Cena jedn. (PLN)",
        "total_value": "Wartość (PLN)",
        "total_value_fmt": "Wartość operacji",
        "notes": "Uwagi",
    }
    base_order = ("movement_date", "desc")

    def _serialize_movements(self, items: list[StockMovement]):
        headers = [
            "Data i czas",
            "Typ operacji",
            "Numer ref.",
            "SKU",
            "Produkt",
            "Lokalizacja",
            "Inwestycja",
            "Zmiana ilości",
            "Stan po operacji",
            "Cena jedn. (PLN)",
            "Wartość operacji (PLN)",
            "Uwagi",
        ]
        rows = [
            [
                m.movement_date.strftime("%Y-%m-%d %H:%M") if m.movement_date else "",
                m.movement_type_label,
                m.reference or "",
                m.product.sku if m.product else "",
                m.product.name if m.product else "",
                m.location.full_code if m.location else "",
                f"{m.investment.code} – {m.investment.name}" if m.investment else "",
                m.quantity_change,
                m.quantity_after,
                m.unit_price,
                m.total_value,
                m.notes or "",
            ]
            for m in items
        ]
        return headers, rows

    @action(
        "export_xlsx",
        "Eksportuj ruchy do Excel (.xlsx)",
        None,
        "fa-file-excel-o",
        single=False,
    )
    def export_xlsx_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_movements(items)
        return make_xlsx_response("historia_ruchow.xlsx", "Historia ruchów", headers, rows)

    @action(
        "export_csv",
        "Eksportuj ruchy do CSV",
        None,
        "fa-file-text-o",
        single=False,
    )
    def export_csv_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_movements(items)
        return make_csv_response("historia_ruchow.csv", headers, rows)
