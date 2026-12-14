from flask import request
from flask_appbuilder import BaseView, ModelView, expose, has_access
from flask_appbuilder.actions import action
from flask_appbuilder.models.sqla.interface import SQLAInterface

from app.models import Category, Location, StockLevel
from app.services.reports import get_low_stock_products
from app.views.helpers import get_db_session, make_csv_response, make_xlsx_response


class LocationModelView(ModelView):
    datamodel = SQLAInterface(Location)
    list_title = "Lokalizacje w magazynie (Regały / Półki / Strefy)"
    add_title = "Dodaj lokalizację (Regał / Półka)"
    edit_title = "Edytuj lokalizację"
    show_title = "Szczegóły lokalizacji"

    list_columns = [
        "code",
        "zone",
        "rack",
        "shelf",
        "products_count",
        "total_stock_value_fmt",
        "description",
        "is_active",
    ]
    order_columns = ["code", "zone", "rack", "shelf", "description", "is_active"]
    search_columns = ["code", "zone", "rack", "shelf", "description", "is_active"]
    add_columns = ["code", "zone", "rack", "shelf", "description", "is_active"]
    edit_columns = add_columns
    show_columns = list_columns

    label_columns = {
        "code": "Kod lokalizacji (np. A-01-01)",
        "zone": "Strefa",
        "rack": "Regał",
        "shelf": "Półka / Poziom",
        "products_count": "Liczba pozycji",
        "total_stock_value_fmt": "Wartość zapasów",
        "description": "Opis",
        "is_active": "Aktywna",
    }
    base_order = ("code", "asc")


class StockLevelModelView(ModelView):
    datamodel = SQLAInterface(StockLevel)
    list_title = "Bieżące stany magazynowe (wg lokalizacji)"
    show_title = "Szczegóły stanu magazynowego"
    base_permissions = ["can_list", "can_show", "can_export_xlsx", "can_export_csv"]

    list_columns = [
        "product_sku",
        "product",
        "location",
        "quantity_fmt",
        "reserved_quantity_fmt",
        "available_quantity_fmt",
        "average_unit_price_fmt",
        "stock_value_fmt",
        "updated_at",
    ]
    order_columns = ["updated_at"]
    search_columns = [
        "product",
        "location",
        "quantity",
        "stock_value",
        "updated_at",
    ]
    show_columns = [
        "product",
        "location",
        "location_rack_shelf",
        "quantity_fmt",
        "reserved_quantity_fmt",
        "available_quantity_fmt",
        "average_unit_price_fmt",
        "stock_value_fmt",
        "updated_at",
    ]

    label_columns = {
        "product_sku": "SKU",
        "product": "Produkt",
        "location": "Lokalizacja (Regał / Półka)",
        "location_rack_shelf": "Strefa / Regał / Półka",
        "quantity": "Ilość",
        "quantity_fmt": "Stan fizyczny",
        "reserved_quantity_fmt": "Zarezerwowane",
        "available_quantity_fmt": "Stan wolny",
        "average_unit_price_fmt": "Śr. cena netto",
        "stock_value": "Wartość (PLN)",
        "stock_value_fmt": "Wartość stanu",
        "updated_at": "Ostatnia zmiana",
    }
    base_order = ("updated_at", "desc")

    def _serialize_levels(self, items: list[StockLevel]):
        headers = [
            "SKU",
            "Produkt",
            "Kategoria",
            "Kod lokalizacji",
            "Strefa",
            "Regał",
            "Półka",
            "Stan fizyczny",
            "Zarezerwowane",
            "Stan wolny",
            "Jednostka",
            "Śr. cena jedn. netto (PLN)",
            "Wartość stanu (PLN)",
        ]
        rows = [
            [
                sl.product.sku if sl.product else "",
                sl.product.name if sl.product else "",
                sl.product.category.name if sl.product and sl.product.category else "",
                sl.location.code if sl.location else "",
                sl.location.zone or "" if sl.location else "",
                sl.location.rack or "" if sl.location else "",
                sl.location.shelf or "" if sl.location else "",
                sl.quantity,
                sl.reserved_quantity,
                sl.available_quantity,
                sl.product.unit if sl.product else "",
                sl.average_unit_price,
                sl.computed_value,
            ]
            for sl in items
        ]
        return headers, rows

    @action(
        "export_xlsx",
        "Eksportuj stany do Excel (.xlsx)",
        None,
        "fa-file-excel-o",
        single=False,
    )
    def export_xlsx_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_levels(items)
        return make_xlsx_response("stany_magazynowe.xlsx", "Stany magazynowe", headers, rows)

    @action(
        "export_csv",
        "Eksportuj stany do CSV",
        None,
        "fa-file-text-o",
        single=False,
    )
    def export_csv_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_levels(items)
        return make_csv_response("stany_magazynowe.csv", headers, rows)


class LowStockAlertView(BaseView):
    """Widok alertów niskiego stanu magazynowego z filtrowaniem i eksportem."""

    route_base = "/low-stock-alerts"

    @expose("/")
    @has_access
    def index(self):
        session = get_db_session()
        category_id = request.args.get("category_id", type=int)
        q = (request.args.get("q") or "").strip().lower()
        export_fmt = request.args.get("export")

        alerts = get_low_stock_products(session)
        if category_id:
            alerts = [a for a in alerts if a["product"].category_id == category_id]
        if q:
            alerts = [
                a
                for a in alerts
                if q in a["product"].name.lower()
                or q in a["product"].sku.lower()
                or (a["product"].barcode and q in a["product"].barcode.lower())
            ]

        total_restock_cost = sum((a["restock_cost"] for a in alerts), 0)

        if export_fmt in ("csv", "xlsx"):
            headers = [
                "SKU",
                "Produkt",
                "Kategoria",
                "Jednostka",
                "Stan bieżący",
                "Stan minimalny",
                "Brakująca ilość",
                "Śr. cena netto z PZ (PLN)",
                "Szac. koszt uzupełnienia (PLN)",
            ]
            rows = [
                [
                    a["product"].sku,
                    a["product"].name,
                    a["product"].category.name if a["product"].category else "",
                    a["product"].unit,
                    a["total_stock"],
                    a["min_stock_level"],
                    a["shortage"],
                    a["product"].average_unit_price,
                    a["restock_cost"],
                ]
                for a in alerts
            ]
            if export_fmt == "csv":
                return make_csv_response("alerty_niskiego_stanu.csv", headers, rows)
            summary = ["RAZEM", "", "", "", "", "", "", "", total_restock_cost]
            return make_xlsx_response(
                "alerty_niskiego_stanu.xlsx",
                "Alerty niskiego stanu",
                headers,
                rows,
                summary_row=summary,
            )

        categories = session.query(Category).order_by(Category.name).all()
        return self.render_template(
            "low_stock_alerts.html",
            alerts=alerts,
            categories=categories,
            selected_category_id=category_id,
            search_query=request.args.get("q", ""),
            total_restock_cost=total_restock_cost,
            appbuilder=self.appbuilder,
        )
