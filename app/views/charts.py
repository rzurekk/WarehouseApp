from flask_appbuilder.charts.views import GroupByChartView
from flask_appbuilder.models.group import aggregate_count, aggregate_sum
from flask_appbuilder.models.sqla.filters import FilterEqual, FilterNotEqual
from flask_appbuilder.models.sqla.interface import SQLAInterface

from app.models import Product, StockLevel, StockMovement


class StockValueByLocationChartView(GroupByChartView):
    datamodel = SQLAInterface(StockLevel)
    chart_title = "Wartość zapasów wg lokalizacji (Regał / Półka)"
    chart_type = "BarChart"
    label_columns = {
        "location": "Lokalizacja",
        "product": "Produkt",
        "stock_value": "Wartość zapasów (PLN)",
        "quantity": "Łączna ilość",
    }
    definitions = [
        {
            "label": "Wartość zapasów wg lokalizacji (PLN)",
            "group": "location",
            "series": [(aggregate_sum, "stock_value")],
        },
        {
            "label": "Wartość zapasów wg produktu (PLN)",
            "group": "product",
            "series": [(aggregate_sum, "stock_value")],
        },
    ]


class ProductsByCategoryChartView(GroupByChartView):
    datamodel = SQLAInterface(Product)
    chart_title = "Liczba produktów wg kategorii"
    chart_type = "PieChart"
    label_columns = {
        "category": "Kategoria",
        "id": "Liczba produktów",
    }
    definitions = [
        {
            "label": "Produkty w kategoriach",
            "group": "category",
            "series": [(aggregate_count, "id")],
        }
    ]


class InvestmentValueChartView(GroupByChartView):
    datamodel = SQLAInterface(StockMovement)
    chart_title = "Wartość materiałów wydanych na inwestycje (WZ – PLN)"
    chart_type = "BarChart"
    base_filters = [
        ["movement_type", FilterEqual, "WZ"],
        ["investment_id", FilterNotEqual, None],
    ]
    label_columns = {
        "investment": "Inwestycja",
        "total_value": "Wartość materiałów (PLN)",
        "product": "Produkt",
    }
    definitions = [
        {
            "label": "Wartość materiałów wg inwestycji (PLN)",
            "group": "investment",
            "series": [(aggregate_sum, "total_value")],
        },
        {
            "label": "Najdroższe materiały na inwestycjach (PLN)",
            "group": "product",
            "series": [(aggregate_sum, "total_value")],
        },
    ]


class MovementsByTypeChartView(GroupByChartView):
    datamodel = SQLAInterface(StockMovement)
    chart_title = "Operacje magazynowe wg typu ruchu"
    chart_type = "PieChart"
    label_columns = {
        "movement_type": "Typ operacji",
        "id": "Liczba operacji",
        "total_value": "Wartość obrotów (PLN)",
    }
    definitions = [
        {
            "label": "Liczba operacji wg typu",
            "group": "movement_type",
            "series": [(aggregate_count, "id")],
        },
        {
            "label": "Wartość obrotów wg typu (PLN)",
            "group": "movement_type",
            "series": [(aggregate_sum, "total_value")],
        },
    ]
