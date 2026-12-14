from datetime import date
from flask import request
from wtforms import SelectField
from wtforms.validators import DataRequired
from flask_appbuilder import BaseView, ModelView, expose, has_access
from flask_appbuilder.fieldwidgets import Select2Widget
from flask_appbuilder.models.sqla.interface import SQLAInterface

from app.models import INVESTMENT_STATUSES, Investment
from app.services.pdf import generate_investment_report_pdf
from app.services.reports import get_investment_material_report
from app.views.documents import WzDocumentModelView, ZwDocumentModelView
from app.views.helpers import (
    get_db_session,
    make_csv_response,
    make_pdf_response,
    make_xlsx_response,
)
from app.views.reservations import MaterialReservationModelView


class InvestmentModelView(ModelView):
    datamodel = SQLAInterface(Investment)
    list_title = "Inwestycje i projekty"
    add_title = "Dodaj inwestycję"
    edit_title = "Edytuj inwestycję"
    show_title = "Szczegóły inwestycji"

    related_views = [WzDocumentModelView, ZwDocumentModelView, MaterialReservationModelView]

    list_columns = [
        "code",
        "name",
        "status_badge",
        "client_name",
        "budget_fmt",
        "total_material_value_fmt",
        "total_reserved_value_fmt",
        "remaining_budget_fmt",
        "budget_usage_pct",
        "report_link",
    ]
    order_columns = ["code", "name", "client_name"]
    search_columns = [
        "code",
        "name",
        "client_name",
        "status",
        "budget",
        "start_date",
        "end_date",
        "description",
    ]
    add_columns = [
        "code",
        "name",
        "client_name",
        "status",
        "budget",
        "start_date",
        "end_date",
        "description",
    ]
    edit_columns = add_columns
    show_columns = [
        "code",
        "name",
        "status_badge",
        "client_name",
        "budget_fmt",
        "total_material_value_fmt",
        "total_reserved_value_fmt",
        "remaining_budget_fmt",
        "budget_usage_pct",
        "start_date",
        "end_date",
        "description",
        "report_link",
        "created_at",
    ]

    add_form_extra_fields = {
        "status": SelectField(
            "Status inwestycji",
            choices=list(INVESTMENT_STATUSES.items()),
            widget=Select2Widget(),
            validators=[DataRequired()],
        )
    }
    edit_form_extra_fields = add_form_extra_fields

    label_columns = {
        "code": "Kod inwestycji",
        "name": "Nazwa inwestycji",
        "client_name": "Inwestor / Zleceniodawca",
        "description": "Opis / Zakres prac",
        "status": "Status",
        "status_badge": "Status",
        "budget": "Budżet materiałowy (PLN)",
        "budget_fmt": "Budżet",
        "total_material_value_fmt": "Wydano (WZ)",
        "total_reserved_value_fmt": "Zarezerwowane",
        "remaining_budget_fmt": "Pozostały budżet",
        "budget_usage_pct": "Wykorzystanie",
        "start_date": "Data rozpoczęcia",
        "end_date": "Planowane zakończenie",
        "report_link": "Raport kosztów",
        "created_at": "Utworzono",
    }
    base_order = ("code", "asc")


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


class InvestmentReportView(BaseView):
    """
    Interaktywny raport wartości materiałów wydanych pod inwestycje (WZ-INW),
    z filtrowaniem po inwestycji, kategorii, zakresie dat i frazie + eksport CSV/XLSX.
    """

    route_base = "/investment-report"

    @expose("/")
    @has_access
    def index(self):
        session = get_db_session()
        investment_id = request.args.get("investment_id", type=int)
        category_id = request.args.get("category_id", type=int)
        date_from_str = request.args.get("date_from", "")
        date_to_str = request.args.get("date_to", "")
        q = request.args.get("q", "").strip()
        export_fmt = request.args.get("export")

        date_from = _parse_iso_date(date_from_str)
        date_to = _parse_iso_date(date_to_str)

        report = get_investment_material_report(
            session,
            investment_id=investment_id,
            category_id=category_id,
            date_from=date_from,
            date_to=date_to,
            search_query=q or None,
        )

        if export_fmt == "pdf":
            suffix = (
                f"_{report['selected_investment'].code}"
                if report["selected_investment"]
                else ""
            )
            payload = generate_investment_report_pdf(report)
            return make_pdf_response(
                f"raport_inwestycje{suffix}.pdf", payload, inline=False
            )

        if export_fmt in ("csv", "xlsx"):
            headers = [
                "Kod inwestycji",
                "Nazwa inwestycji",
                "Nr dokumentu WZ",
                "Data wydania",
                "SKU",
                "Produkt / Materiał",
                "Kategoria",
                "Lokalizacja źródłowa",
                "Ilość",
                "Jednostka",
                "Cena jedn. (PLN)",
                "Wartość netto (PLN)",
            ]
            rows = [
                [
                    item.document.investment.code,
                    item.document.investment.name,
                    item.document.doc_number,
                    item.document.doc_date.isoformat() if item.document.doc_date else "",
                    item.product.sku,
                    item.product.name,
                    item.product.category.name if item.product.category else "",
                    item.effective_source_location.full_code
                    if item.effective_source_location
                    else "",
                    item.quantity,
                    item.product.unit,
                    item.unit_price,
                    item.total_value,
                ]
                for item in report["items"]
            ]
            suffix = (
                f"_{report['selected_investment'].code}"
                if report["selected_investment"]
                else ""
            )
            if export_fmt == "csv":
                return make_csv_response(
                    f"materialy_inwestycja{suffix}.csv", headers, rows
                )
            summary = [
                "RAZEM",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                report["grand_total_value"],
            ]
            return make_xlsx_response(
                f"materialy_inwestycja{suffix}.xlsx",
                "Materiały na inwestycjach",
                headers,
                rows,
                summary_row=summary,
            )

        return self.render_template(
            "investment_report.html",
            report=report,
            selected_investment_id=investment_id,
            selected_category_id=category_id,
            date_from=date_from_str,
            date_to=date_to_str,
            search_query=q,
            appbuilder=self.appbuilder,
        )
