from flask import abort, g, redirect, url_for
from flask_appbuilder import BaseView, IndexView, expose, has_access
from markupsafe import Markup

from app.models import Product
from app.services.exports import generate_barcode_svg
from app.services.reports import get_dashboard_metrics
from app.views.helpers import get_db_session


class DashboardIndexView(IndexView):
    """Strona główna z panelem wskaźników KPI, alertami i ostatnimi ruchami."""

    @expose("/")
    def index(self):
        # Niezalogowanego użytkownika przekierowujemy od razu na ekran logowania
        if not g.user or not g.user.is_authenticated:
            return redirect(url_for("AuthDBView.login"))

        session = get_db_session()
        metrics = get_dashboard_metrics(session)
        return self.render_template(
            "dashboard.html",
            metrics=metrics,
            appbuilder=self.appbuilder,
        )


class BarcodeView(BaseView):
    """Podgląd i wydruk etykiety z kodem kreskowym (SKU / EAN)."""

    route_base = "/barcode"

    @expose("/product/<int:product_id>")
    @has_access
    def product_barcode(self, product_id: int):
        session = get_db_session()
        product = session.get(Product, product_id)
        if product is None:
            abort(404)

        code_to_encode = product.barcode or product.sku
        svg = Markup(generate_barcode_svg(code_to_encode))
        return self.render_template(
            "product_barcode.html",
            product=product,
            encoded_value=code_to_encode,
            barcode_svg=svg,
            appbuilder=self.appbuilder,
        )
