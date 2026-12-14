from decimal import Decimal, InvalidOperation
from flask import abort, flash, redirect, request, url_for
from wtforms import StringField
from wtforms.validators import Optional
from flask_appbuilder import BaseView, ModelView, expose, has_access
from flask_appbuilder.actions import action
from flask_appbuilder.fieldwidgets import BS3TextFieldWidget
from flask_appbuilder.models.sqla.interface import SQLAInterface

from app.models import Stocktake, StocktakeItem, fmt_pln
from app.services.pdf import generate_stocktake_pdf
from app.services.reports import get_stocktake_summary
from app.services.stocktake import (
    StocktakeError,
    close_stocktake,
    fill_uncounted_with_system,
    generate_stocktake_code,
    populate_stocktake_items,
)
from app.views.helpers import (
    get_db_session,
    make_csv_response,
    make_pdf_response,
    make_xlsx_response,
)


class StocktakeItemModelView(ModelView):
    datamodel = SQLAInterface(StocktakeItem)
    list_title = "Pozycje arkusza remanentowego"
    add_title = "Dodaj pozycję do remanentu"
    edit_title = "Wpisz stan z natury"
    show_title = "Szczegóły pozycji remanentu"

    list_columns = [
        "stocktake",
        "location",
        "product",
        "system_quantity_fmt",
        "counted_quantity_fmt",
        "difference_fmt",
        "difference_value_fmt",
        "discrepancy_badge",
    ]
    order_columns = ["id"]
    search_columns = [
        "stocktake",
        "location",
        "product",
        "system_quantity",
        "counted_quantity",
        "notes",
    ]
    add_columns = [
        "stocktake",
        "location",
        "product",
        "system_quantity",
        "counted_quantity",
        "unit_price",
        "notes",
    ]
    edit_columns = [
        "stocktake",
        "location",
        "product",
        "system_quantity",
        "counted_quantity",
        "unit_price",
        "notes",
    ]
    show_columns = list_columns + ["notes"]

    label_columns = {
        "stocktake": "Remanent",
        "location": "Lokalizacja",
        "product": "Produkt",
        "system_quantity": "Stan księgowy",
        "system_quantity_fmt": "Stan księgowy",
        "counted_quantity": "Stan z natury (spisany)",
        "counted_quantity_fmt": "Stan z natury",
        "difference_fmt": "Różnica ilości",
        "difference_value_fmt": "Wartość różnicy",
        "discrepancy_badge": "Wynik",
        "unit_price": "Cena jedn. (PLN)",
        "notes": "Uwagi",
    }
    base_order = ("id", "asc")

    def _ensure_open(self, item: StocktakeItem):
        if item.stocktake and item.stocktake.status != "OPEN":
            raise StocktakeError(
                f"Remanent {item.stocktake.code} jest już zamknięty i nie można zmieniać jego pozycji."
            )

    def pre_add(self, item: StocktakeItem):
        self._ensure_open(item)
        if not item.unit_price and item.product is not None:
            item.unit_price = item.product.average_unit_price

    def pre_update(self, item: StocktakeItem):
        self._ensure_open(item)

    def pre_delete(self, item: StocktakeItem):
        self._ensure_open(item)


class StocktakeModelView(ModelView):
    datamodel = SQLAInterface(Stocktake)
    list_title = "Remanenty (Inwentaryzacje)"
    add_title = "Nowy remanent"
    edit_title = "Edytuj remanent"
    show_title = "Szczegóły remanentu"

    related_views = [StocktakeItemModelView]

    list_columns = [
        "code",
        "name",
        "scope_label",
        "status_badge",
        "items_count",
        "counted_count",
        "discrepancy_count",
        "total_difference_value_fmt",
        "summary_link",
    ]
    order_columns = ["code", "name"]
    search_columns = ["code", "name", "zone_filter", "location", "status", "started_at", "closed_at", "notes"]
    add_columns = ["code", "name", "zone_filter", "location", "notes"]
    edit_columns = ["code", "name", "zone_filter", "location", "notes"]
    show_columns = [
        "code",
        "name",
        "scope_label",
        "status_badge",
        "started_at",
        "closed_at",
        "items_count",
        "counted_count",
        "discrepancy_count",
        "total_difference_value_fmt",
        "notes",
        "summary_link",
    ]

    add_form_extra_fields = {
        "code": StringField(
            "Kod remanentu (zostaw puste dla autogeneracji)",
            widget=BS3TextFieldWidget(),
            validators=[Optional()],
        )
    }
    edit_form_extra_fields = add_form_extra_fields

    label_columns = {
        "code": "Kod remanentu",
        "name": "Nazwa / Opis remanentu",
        "zone_filter": "Strefa (opcjonalnie; puste = cały magazyn)",
        "location": "Konkretna lokalizacja (opcjonalnie; puste = cały magazyn)",
        "scope_label": "Zakres",
        "status": "Status",
        "status_badge": "Status",
        "started_at": "Data otwarcia",
        "closed_at": "Data zamknięcia",
        "items_count": "Pozycji",
        "counted_count": "Spisano",
        "discrepancy_count": "Różnice",
        "total_difference_value_fmt": "Bilans różnic",
        "notes": "Uwagi",
        "summary_link": "Spis / Protokół",
    }
    base_order = ("started_at", "desc")

    def pre_add(self, item: Stocktake):
        session = get_db_session()
        if not item.code or not item.code.strip():
            item.code = generate_stocktake_code(session)
        item.status = "OPEN"

    def pre_update(self, item: Stocktake):
        if item.status != "OPEN":
            raise StocktakeError(
                f"Remanent {item.code} jest już zamknięty i nie może być edytowany."
            )

    @action(
        "populate_sheet",
        "1. Wczytaj aktualne stany do arkusza",
        "Wczytać bieżące stany magazynowe do wybranych arkuszy remanentowych?",
        "fa-download",
        single=True,
    )
    def populate_sheet_action(self, items):
        if not isinstance(items, list):
            items = [items]
        session = get_db_session()
        for st in items:
            try:
                added = populate_stocktake_items(session, st)
                session.commit()
                flash(
                    f"Remanent {st.code}: wczytano {added} nowych pozycji do arkusza.",
                    "success",
                )
            except StocktakeError as exc:
                session.rollback()
                flash(str(exc), "danger")
        self.update_redirect()
        return redirect(self.get_redirect())

    @action(
        "fill_uncounted",
        "2. Uzupełnij niepoliczone wg stanu księgowego",
        "Ustawić stan z natury równy stanowi księgowemu dla wszystkich niepoliczonych pozycji?",
        "fa-magic",
        single=True,
    )
    def fill_uncounted_action(self, items):
        if not isinstance(items, list):
            items = [items]
        session = get_db_session()
        for st in items:
            try:
                cnt = fill_uncounted_with_system(session, st)
                session.commit()
                flash(
                    f"Remanent {st.code}: uzupełniono {cnt} niepoliczonych pozycji.",
                    "info",
                )
            except StocktakeError as exc:
                session.rollback()
                flash(str(exc), "danger")
        self.update_redirect()
        return redirect(self.get_redirect())

    @action(
        "close_stocktake",
        "3. Zatwierdź i zamknij remanent (zastosuj korekty)",
        "Zatwierdzić remanent i skorygować stany magazynowe zgodnie ze spisem z natury?",
        "fa-check-square-o",
        single=True,
    )
    def close_stocktake_action(self, items):
        if not isinstance(items, list):
            items = [items]
        session = get_db_session()
        for st in items:
            try:
                summary = close_stocktake(session, st, treat_uncounted_as_system=False)
                session.commit()
                flash(
                    f"Remanent {st.code} został zamknięty. Skorygowano {summary['adjusted_items']} pozycji "
                    f"(nadwyżki: {fmt_pln(summary['surplus_value'])}, "
                    f"niedobory: {fmt_pln(summary['shortage_value'])}, "
                    f"bilans: {fmt_pln(summary['net_difference_value'])}).",
                    "success",
                )
            except StocktakeError as exc:
                session.rollback()
                flash(str(exc), "danger")
        self.update_redirect()
        return redirect(self.get_redirect())


class StocktakeReportView(BaseView):
    """
    Interaktywny arkusz spisowy i protokół różnic remanentowych:
    - szybkie wpisywanie stanów z natury w jednej tabeli,
    - filtrowanie (tylko różnice / wyszukiwarka),
    - przyciski wczytania stanów, uzupełnienia, zatwierdzenia i eksportu CSV/XLSX.
    """

    route_base = "/stocktake-report"

    @expose("/<int:stocktake_id>", methods=["GET", "POST"])
    @has_access
    def detail(self, stocktake_id: int):
        session = get_db_session()
        stocktake = session.get(Stocktake, stocktake_id)
        if stocktake is None:
            abort(404)

        can_edit_stocktake = self.appbuilder.sm.has_access("can_edit", "StocktakeModelView")

        if request.method == "POST":
            if not can_edit_stocktake:
                abort(403)
            action_name = request.form.get("action", "save_counts")
            try:
                if action_name == "populate":
                    added = populate_stocktake_items(session, stocktake)
                    session.commit()
                    flash(f"Wczytano {added} nowych pozycji do arkusza.", "success")
                elif action_name == "fill_uncounted":
                    cnt = fill_uncounted_with_system(session, stocktake)
                    session.commit()
                    flash(f"Uzupełniono {cnt} niepoliczonych pozycji wg stanu księgowego.", "info")
                elif action_name == "save_counts":
                    if stocktake.status != "OPEN":
                        raise StocktakeError("Remanent jest zamknięty – brak możliwości edycji.")
                    saved = 0
                    for item in stocktake.items:
                        raw_val = request.form.get(f"counted_{item.id}")
                        raw_note = request.form.get(f"note_{item.id}")
                        if raw_note is not None:
                            item.notes = raw_note.strip() or None
                        if raw_val is None:
                            continue
                        raw_val = raw_val.strip().replace(",", ".")
                        if raw_val == "":
                            item.counted_quantity = None
                        else:
                            try:
                                dec = Decimal(raw_val)
                            except InvalidOperation:
                                raise StocktakeError(
                                    f"Niepoprawna liczba '{raw_val}' dla produktu {item.product}."
                                )
                            if dec < 0:
                                raise StocktakeError(
                                    f"Ilość dla produktu {item.product} nie może być ujemna."
                                )
                            item.counted_quantity = dec
                            saved += 1
                    session.commit()
                    flash(f"Zapisano stany z natury ({saved} pozycji).", "success")
                elif action_name == "close":
                    summary = close_stocktake(
                        session, stocktake, treat_uncounted_as_system=False
                    )
                    session.commit()
                    flash(
                        f"Remanent {stocktake.code} zamknięty i rozliczony. "
                        f"Korekty: {summary['adjusted_items']}, bilans: {fmt_pln(summary['net_difference_value'])}.",
                        "success",
                    )
            except StocktakeError as exc:
                session.rollback()
                flash(str(exc), "danger")

            return redirect(url_for("StocktakeReportView.detail", stocktake_id=stocktake_id))

        summary = get_stocktake_summary(session, stocktake_id)
        q = (request.args.get("q") or "").strip().lower()
        only_diff = request.args.get("only_diff") == "1"
        export_fmt = request.args.get("export")

        items = summary["items"]
        if q:
            items = [
                it
                for it in items
                if q in it.product.name.lower()
                or q in it.product.sku.lower()
                or q in it.location.full_code.lower()
            ]
        if only_diff:
            items = [it for it in items if it.difference is not None and it.difference != 0]

        if export_fmt == "pdf":
            safe_code = stocktake.code.replace("/", "_")
            filtered_summary = dict(summary)
            filtered_summary["items"] = items
            payload = generate_stocktake_pdf(filtered_summary)
            return make_pdf_response(
                f"remanent_{safe_code}.pdf", payload, inline=False
            )

        if export_fmt in ("csv", "xlsx"):
            headers = [
                "Lokalizacja",
                "SKU",
                "Produkt",
                "Jednostka",
                "Stan księgowy",
                "Stan z natury",
                "Różnica ilości",
                "Cena jedn. (PLN)",
                "Wartość różnicy (PLN)",
                "Uwagi",
            ]
            rows = [
                [
                    it.location.full_code,
                    it.product.sku,
                    it.product.name,
                    it.product.unit,
                    it.system_quantity,
                    it.counted_quantity if it.counted_quantity is not None else "",
                    it.difference if it.difference is not None else "",
                    it.unit_price,
                    it.difference_value if it.difference_value is not None else "",
                    it.notes or "",
                ]
                for it in items
            ]
            safe_code = stocktake.code.replace("/", "_")
            if export_fmt == "csv":
                return make_csv_response(f"remanent_{safe_code}.csv", headers, rows)
            summary_row = [
                "RAZEM BILANS",
                "",
                "",
                "",
                "",
                "",
                "",
                "",
                summary["net_difference_value"],
                "",
            ]
            return make_xlsx_response(
                f"remanent_{safe_code}.xlsx",
                "Protokół remanentowy",
                headers,
                rows,
                summary_row=summary_row,
            )

        return self.render_template(
            "stocktake_summary.html",
            summary=summary,
            items=items,
            can_edit_stocktake=can_edit_stocktake,
            search_query=request.args.get("q", ""),
            only_diff=only_diff,
            appbuilder=self.appbuilder,
        )
