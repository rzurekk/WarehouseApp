from wtforms import SelectField
from wtforms.validators import DataRequired
from flask_appbuilder import ModelView
from flask_appbuilder.actions import action
from flask_appbuilder.fieldwidgets import Select2Widget
from flask_appbuilder.models.sqla.interface import SQLAInterface

from app.models import UNITS_OF_MEASURE, Category, Product
from app.views.helpers import make_csv_response, make_xlsx_response


class CategoryModelView(ModelView):
    datamodel = SQLAInterface(Category)
    list_title = "Kategorie produktów"
    add_title = "Dodaj kategorię"
    edit_title = "Edytuj kategorię"
    show_title = "Szczegóły kategorii"

    list_columns = ["code", "name", "description"]
    order_columns = ["code", "name", "description"]
    search_columns = ["code", "name", "description"]
    add_columns = ["code", "name", "description"]
    edit_columns = ["code", "name", "description"]
    show_columns = ["code", "name", "description"]

    label_columns = {
        "code": "Kod kategorii",
        "name": "Nazwa kategorii",
        "description": "Opis",
    }
    base_order = ("name", "asc")


class ProductModelView(ModelView):
    datamodel = SQLAInterface(Product)
    list_title = "Katalog produktów"
    add_title = "Dodaj produkt"
    edit_title = "Edytuj produkt"
    show_title = "Karta produktu"

    list_columns = [
        "sku",
        "barcode_link",
        "name",
        "category",
        "total_stock_fmt",
        "total_reserved_fmt",
        "total_available_fmt",
        "min_stock_fmt",
        "stock_status_badge",
        "average_unit_price_fmt",
        "total_value_fmt",
    ]
    order_columns = ["sku", "name"]
    search_columns = [
        "sku",
        "barcode",
        "name",
        "description",
        "category",
        "unit",
        "min_stock_level",
        "last_purchase_price",
        "is_active",
    ]
    # Bez pola ceny – cenę netto podaje się wyłącznie na dokumencie PZ!
    add_columns = [
        "sku",
        "barcode",
        "name",
        "category",
        "unit",
        "min_stock_level",
        "description",
        "is_active",
    ]
    edit_columns = add_columns
    show_columns = [
        "sku",
        "barcode",
        "barcode_link",
        "name",
        "category",
        "unit",
        "total_stock_fmt",
        "total_reserved_fmt",
        "total_available_fmt",
        "min_stock_fmt",
        "stock_status_badge",
        "average_unit_price_fmt",
        "last_purchase_price_fmt",
        "total_value_fmt",
        "description",
        "is_active",
        "created_at",
    ]

    add_form_extra_fields = {
        "unit": SelectField(
            "Jednostka miary",
            choices=UNITS_OF_MEASURE,
            widget=Select2Widget(),
            validators=[DataRequired()],
        )
    }
    edit_form_extra_fields = add_form_extra_fields

    label_columns = {
        "sku": "Kod SKU",
        "barcode": "Kod kreskowy (EAN / Code128)",
        "barcode_link": "Kod kreskowy",
        "name": "Nazwa produktu",
        "description": "Opis",
        "category": "Kategoria",
        "unit": "Jednostka",
        "average_unit_price_fmt": "Śr. cena netto (z PZ)",
        "last_purchase_price": "Ostatnia cena z PZ (PLN)",
        "last_purchase_price_fmt": "Ostatnia cena z PZ",
        "min_stock_level": "Stan minimalny (alert)",
        "min_stock_fmt": "Stan min.",
        "total_stock_fmt": "Stan fizyczny",
        "total_reserved_fmt": "Zarezerwowane",
        "total_available_fmt": "Wolne",
        "total_value_fmt": "Wartość stanu",
        "stock_status_badge": "Status",
        "is_active": "Aktywny",
        "created_at": "Data utworzenia",
    }
    base_order = ("name", "asc")

    def _serialize_products(self, items: list[Product]):
        headers = [
            "SKU",
            "Kod kreskowy",
            "Nazwa produktu",
            "Kategoria",
            "Jednostka",
            "Stan fizyczny",
            "Zarezerwowane",
            "Stan wolny",
            "Stan minimalny",
            "Śr. cena netto z PZ (PLN)",
            "Wartość stanu (PLN)",
            "Aktywny",
        ]
        rows = [
            [
                p.sku,
                p.barcode or "",
                p.name,
                p.category.name if p.category else "",
                p.unit,
                p.total_stock,
                p.total_reserved,
                p.total_available,
                p.min_stock_level,
                p.average_unit_price,
                p.total_value,
                "Tak" if p.is_active else "Nie",
            ]
            for p in items
        ]
        return headers, rows

    @action(
        "export_xlsx",
        "Eksportuj zaznaczone do Excel (.xlsx)",
        None,
        "fa-file-excel-o",
        single=False,
    )
    def export_xlsx_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_products(items)
        return make_xlsx_response("produkty.xlsx", "Produkty", headers, rows)

    @action(
        "export_csv",
        "Eksportuj zaznaczone do CSV",
        None,
        "fa-file-text-o",
        single=False,
    )
    def export_csv_action(self, items):
        if not isinstance(items, list):
            items = [items]
        headers, rows = self._serialize_products(items)
        return make_csv_response("produkty.csv", headers, rows)
