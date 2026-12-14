from app.views.catalog import CategoryModelView, ProductModelView
from app.views.charts import (
    InvestmentValueChartView,
    MovementsByTypeChartView,
    ProductsByCategoryChartView,
    StockValueByLocationChartView,
)
from app.views.dashboard import BarcodeView
from app.views.documents import (
    DocumentPdfView,
    FifoAllocationModelView,
    PzDocumentModelView,
    PzItemModelView,
    StockLotModelView,
    WzDocumentModelView,
    WzItemModelView,
    ZwDocumentModelView,
    ZwItemModelView,
)
from app.views.investments import InvestmentModelView, InvestmentReportView
from app.views.movements import StockMovementModelView
from app.views.reservations import MaterialReservationModelView
from app.views.stocktake import (
    StocktakeItemModelView,
    StocktakeModelView,
    StocktakeReportView,
)
from app.views.warehouse import (
    LocationModelView,
    LowStockAlertView,
    StockLevelModelView,
)


def register_views(appbuilder, db):
    """Rejestruje wszystkie widoki, relacje, menu i wykresy w Flask-AppBuilder."""
    ProductModelView.related_views = [
        StockLevelModelView,
        StockLotModelView,
        MaterialReservationModelView,
        StockMovementModelView,
    ]
    LocationModelView.related_views = [
        StockLevelModelView,
        StockLotModelView,
        MaterialReservationModelView,
    ]

    # 1. Katalog
    appbuilder.add_view(
        ProductModelView,
        "Produkty",
        icon="fa-cubes",
        category="Katalog",
        category_icon="fa-book",
    )
    appbuilder.add_view(
        CategoryModelView,
        "Kategorie",
        icon="fa-tags",
        category="Katalog",
    )

    # 2. Magazyn (1 magazyn z lokalizacjami typu regał / półka + partie FIFO)
    appbuilder.add_view(
        StockLevelModelView,
        "Stany magazynowe",
        icon="fa-archive",
        category="Magazyn",
        category_icon="fa-home",
    )
    appbuilder.add_view(
        StockLotModelView,
        "Partie magazynowe (FIFO / PZ)",
        icon="fa-bars",
        category="Magazyn",
    )
    appbuilder.add_view(
        LocationModelView,
        "Lokalizacje (Regały / Półki)",
        icon="fa-map-marker",
        category="Magazyn",
    )
    appbuilder.add_separator("Magazyn")
    appbuilder.add_view(
        LowStockAlertView,
        "Alerty niskiego stanu",
        href="/low-stock-alerts/",
        icon="fa-exclamation-triangle",
        category="Magazyn",
    )

    # 3. Operacje (osobne spersonalizowane widoki dla PZ i WZ + FIFO)
    appbuilder.add_view(
        PzDocumentModelView,
        "Przyjęcia (PZ)",
        icon="fa-arrow-circle-down",
        category="Operacje",
        category_icon="fa-exchange",
    )
    appbuilder.add_view(
        WzDocumentModelView,
        "Wydania (WZ)",
        icon="fa-arrow-circle-up",
        category="Operacje",
    )
    appbuilder.add_view(
        ZwDocumentModelView,
        "Zwroty z produkcji (ZW)",
        icon="fa-undo",
        category="Operacje",
    )
    appbuilder.add_separator("Operacje")
    appbuilder.add_view(
        PzItemModelView,
        "Pozycje PZ",
        icon="fa-list",
        category="Operacje",
    )
    appbuilder.add_view(
        WzItemModelView,
        "Pozycje WZ",
        icon="fa-list-ol",
        category="Operacje",
    )
    appbuilder.add_view(
        ZwItemModelView,
        "Pozycje ZW",
        icon="fa-reply",
        category="Operacje",
    )
    appbuilder.add_view(
        FifoAllocationModelView,
        "Powiązania FIFO (PZ → WZ)",
        icon="fa-link",
        category="Operacje",
    )
    appbuilder.add_separator("Operacje")
    appbuilder.add_view(
        StockMovementModelView,
        "Historia ruchów (Rejestr)",
        icon="fa-history",
        category="Operacje",
    )

    # 4. Inwestycje i Rezerwacje
    appbuilder.add_view(
        InvestmentModelView,
        "Inwestycje (Projekty)",
        icon="fa-briefcase",
        category="Inwestycje",
        category_icon="fa-sitemap",
    )
    appbuilder.add_view(
        MaterialReservationModelView,
        "Rezerwacje materiałów",
        icon="fa-bookmark",
        category="Inwestycje",
    )
    appbuilder.add_view(
        InvestmentReportView,
        "Wartość materiałów (Raport)",
        href="/investment-report/",
        icon="fa-calculator",
        category="Inwestycje",
    )

    # 5. Remanent
    appbuilder.add_view(
        StocktakeModelView,
        "Arkusze remanentowe",
        icon="fa-clipboard",
        category="Remanent",
        category_icon="fa-check-square-o",
    )
    appbuilder.add_view(
        StocktakeItemModelView,
        "Pozycje remanentu",
        icon="fa-tasks",
        category="Remanent",
    )
    appbuilder.add_view_no_menu(StocktakeReportView)
    appbuilder.add_view_no_menu(BarcodeView)
    appbuilder.add_view_no_menu(DocumentPdfView)

    # 6. Wykresy (FAB Charts)
    appbuilder.add_view(
        StockValueByLocationChartView,
        "Wartość wg lokalizacji",
        icon="fa-bar-chart",
        category="Wykresy",
        category_icon="fa-pie-chart",
    )
    appbuilder.add_view(
        InvestmentValueChartView,
        "Wartość wg inwestycji",
        icon="fa-line-chart",
        category="Wykresy",
    )
    appbuilder.add_view(
        ProductsByCategoryChartView,
        "Produkty wg kategorii",
        icon="fa-pie-chart",
        category="Wykresy",
    )
    appbuilder.add_view(
        MovementsByTypeChartView,
        "Ruchy magazynowe wg typu",
        icon="fa-area-chart",
        category="Wykresy",
    )
