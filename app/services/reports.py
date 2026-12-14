from collections import defaultdict
from datetime import date
from decimal import Decimal
from sqlalchemy import desc
from sqlalchemy.orm import Session, joinedload

from app.models import (
    Category,
    Investment,
    Location,
    MaterialReservation,
    Product,
    StockDocument,
    StockDocumentItem,
    StockLevel,
    StockMovement,
    Stocktake,
    StocktakeItem,
)


def get_low_stock_products(session: Session) -> list[dict]:
    """Zwraca listę aktywnych produktów ze stanem poniżej progu minimalnego."""
    products = (
        session.query(Product)
        .options(
            joinedload(Product.stock_levels),
            joinedload(Product.category),
            joinedload(Product.reservations),
        )
        .filter(Product.is_active.is_(True), Product.min_stock_level > 0)
        .order_by(Product.name)
        .all()
    )
    alerts = []
    for p in products:
        total = p.total_stock
        min_lvl = Decimal(p.min_stock_level or 0)
        if total < min_lvl:
            shortage = min_lvl - total
            alerts.append(
                {
                    "product": p,
                    "total_stock": total,
                    "min_stock_level": min_lvl,
                    "shortage": shortage,
                    "restock_cost": (shortage * p.average_unit_price).quantize(
                        Decimal("0.01")
                    ),
                }
            )
    alerts.sort(key=lambda x: (x["total_stock"] > 0, -x["restock_cost"]))
    return alerts


def get_dashboard_metrics(session: Session) -> dict:
    """Oblicza wskaźniki KPI i zestawienia na stronę główną (Dashboard)."""
    levels = (
        session.query(StockLevel)
        .options(
            joinedload(StockLevel.product).joinedload(Product.category),
            joinedload(StockLevel.location),
        )
        .all()
    )

    total_inventory_value = Decimal("0.00")
    location_totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    category_totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))

    for sl in levels:
        val = sl.computed_value
        total_inventory_value += val
        if sl.location:
            location_totals[sl.location.full_code] += val
        if sl.product and sl.product.category:
            category_totals[sl.product.category.name] += val

    total_products = session.query(Product).filter(Product.is_active.is_(True)).count()
    total_locations = (
        session.query(Location).filter(Location.is_active.is_(True)).count()
    )
    low_stock_alerts = get_low_stock_products(session)

    investments = (
        session.query(Investment)
        .options(
            joinedload(Investment.documents),
            joinedload(Investment.reservations).joinedload(MaterialReservation.product),
        )
        .order_by(Investment.code)
        .all()
    )
    active_investments_count = sum(
        1 for inv in investments if inv.status == "IN_PROGRESS"
    )
    total_investments_value = sum(
        (inv.total_material_value for inv in investments), Decimal("0.00")
    )
    total_reserved_value = sum(
        (inv.total_reserved_value for inv in investments), Decimal("0.00")
    )
    active_reservations_count = (
        session.query(MaterialReservation)
        .filter(MaterialReservation.status == "ACTIVE")
        .count()
    )

    investment_breakdown = [
        {
            "id": inv.id,
            "code": inv.code,
            "name": inv.name,
            "status_label": inv.status_label,
            "budget": Decimal(inv.budget or 0),
            "material_value": inv.total_material_value,
            "reserved_value": inv.total_reserved_value,
        }
        for inv in investments
    ]

    recent_movements = (
        session.query(StockMovement)
        .options(
            joinedload(StockMovement.product),
            joinedload(StockMovement.location),
            joinedload(StockMovement.investment),
        )
        .order_by(desc(StockMovement.movement_date), desc(StockMovement.id))
        .limit(12)
        .all()
    )

    open_stocktakes_count = (
        session.query(Stocktake).filter(Stocktake.status == "OPEN").count()
    )

    return {
        "total_inventory_value": total_inventory_value.quantize(Decimal("0.01")),
        "total_products": total_products,
        "total_locations": total_locations,
        "low_stock_alerts": low_stock_alerts,
        "low_stock_count": len(low_stock_alerts),
        "active_investments_count": active_investments_count,
        "total_investments_value": total_investments_value.quantize(Decimal("0.01")),
        "total_reserved_value": total_reserved_value.quantize(Decimal("0.01")),
        "active_reservations_count": active_reservations_count,
        "open_stocktakes_count": open_stocktakes_count,
        "recent_movements": recent_movements,
        "location_breakdown": sorted(
            location_totals.items(), key=lambda x: x[1], reverse=True
        ),
        "category_breakdown": sorted(
            category_totals.items(), key=lambda x: x[1], reverse=True
        ),
        "investment_breakdown": investment_breakdown,
    }


def get_investment_material_report(
    session: Session,
    investment_id: int | None = None,
    category_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search_query: str | None = None,
) -> dict:
    """
    Zestawienie materiałów przypisanych do inwestycji:
    1) Faktycznie wydane materiały (zatwierdzone dokumenty WZ przypisane do inwestycji),
    2) Aktywne rezerwacje materiałów pod inwestycje (jeszcze w magazynie).
    """
    query = (
        session.query(StockDocumentItem)
        .join(StockDocument, StockDocumentItem.document_id == StockDocument.id)
        .join(Product, StockDocumentItem.product_id == Product.id)
        .join(Investment, StockDocument.investment_id == Investment.id)
        .options(
            joinedload(StockDocumentItem.document).joinedload(StockDocument.investment),
            joinedload(StockDocumentItem.product).joinedload(Product.category),
            joinedload(StockDocumentItem.source_location),
        )
        .filter(
            StockDocument.doc_type == "WZ",
            StockDocument.status == "CONFIRMED",
            StockDocument.investment_id.isnot(None),
        )
    )

    if investment_id:
        query = query.filter(StockDocument.investment_id == investment_id)
    if category_id:
        query = query.filter(Product.category_id == category_id)
    if date_from:
        query = query.filter(StockDocument.doc_date >= date_from)
    if date_to:
        query = query.filter(StockDocument.doc_date <= date_to)
    if search_query:
        like_term = f"%{search_query.strip()}%"
        query = query.filter(
            (Product.name.ilike(like_term))
            | (Product.sku.ilike(like_term))
            | (StockDocument.doc_number.ilike(like_term))
        )

    items = query.order_by(desc(StockDocument.doc_date), desc(StockDocumentItem.id)).all()

    # Zatwierdzone zwroty ZW dla wybranych filtrów (pomniejszają koszt inwestycji)
    ret_query = (
        session.query(StockDocumentItem)
        .join(StockDocument, StockDocumentItem.document_id == StockDocument.id)
        .join(Product, StockDocumentItem.product_id == Product.id)
        .join(Investment, StockDocument.investment_id == Investment.id)
        .options(
            joinedload(StockDocumentItem.document).joinedload(StockDocument.investment),
            joinedload(StockDocumentItem.product).joinedload(Product.category),
            joinedload(StockDocumentItem.destination_location),
        )
        .filter(
            StockDocument.doc_type == "ZW",
            StockDocument.status == "CONFIRMED",
            StockDocument.investment_id.isnot(None),
        )
    )
    if investment_id:
        ret_query = ret_query.filter(StockDocument.investment_id == investment_id)
    if category_id:
        ret_query = ret_query.filter(Product.category_id == category_id)
    if date_from:
        ret_query = ret_query.filter(StockDocument.doc_date >= date_from)
    if date_to:
        ret_query = ret_query.filter(StockDocument.doc_date <= date_to)
    if search_query:
        like_term = f"%{search_query.strip()}%"
        ret_query = ret_query.filter(
            (Product.name.ilike(like_term))
            | (Product.sku.ilike(like_term))
            | (StockDocument.doc_number.ilike(like_term))
        )
    return_items = ret_query.order_by(desc(StockDocument.doc_date), desc(StockDocumentItem.id)).all()

    # Aktywne rezerwacje dla wybranych filtrów
    res_query = (
        session.query(MaterialReservation)
        .join(Product, MaterialReservation.product_id == Product.id)
        .join(Investment, MaterialReservation.investment_id == Investment.id)
        .options(
            joinedload(MaterialReservation.investment),
            joinedload(MaterialReservation.product).joinedload(Product.category),
            joinedload(MaterialReservation.location),
        )
        .filter(MaterialReservation.status == "ACTIVE")
    )
    if investment_id:
        res_query = res_query.filter(MaterialReservation.investment_id == investment_id)
    if category_id:
        res_query = res_query.filter(Product.category_id == category_id)
    if search_query:
        like_term = f"%{search_query.strip()}%"
        res_query = res_query.filter(
            (Product.name.ilike(like_term)) | (Product.sku.ilike(like_term))
        )
    active_reservations = res_query.order_by(desc(MaterialReservation.reserved_at)).all()
    total_reserved_value = sum(
        (r.estimated_value for r in active_reservations), Decimal("0.00")
    ).quantize(Decimal("0.01"))

    product_agg: dict[int, dict] = {}
    investment_agg: dict[int, dict] = {}
    gross_issued_value = Decimal("0.00")
    total_returned_value = Decimal("0.00")

    for item in items:
        doc = item.document
        inv = doc.investment
        prod = item.product
        qty = Decimal(item.quantity or 0)
        val = Decimal(item.total_value or 0)
        gross_issued_value += val

        if prod.id not in product_agg:
            product_agg[prod.id] = {
                "product": prod,
                "sku": prod.sku,
                "name": prod.name,
                "category": prod.category.name if prod.category else "—",
                "unit": prod.unit,
                "total_quantity": Decimal("0"),
                "total_value": Decimal("0.00"),
                "issues_count": 0,
            }
        product_agg[prod.id]["total_quantity"] += qty
        product_agg[prod.id]["total_value"] += val
        product_agg[prod.id]["issues_count"] += 1

        if inv.id not in investment_agg:
            investment_agg[inv.id] = {
                "investment": inv,
                "code": inv.code,
                "name": inv.name,
                "status_label": inv.status_label,
                "budget": Decimal(inv.budget or 0),
                "total_value": Decimal("0.00"),
                "returned_value": Decimal("0.00"),
                "reserved_value": Decimal("0.00"),
                "items_count": 0,
            }
        investment_agg[inv.id]["total_value"] += val
        investment_agg[inv.id]["items_count"] += 1

    # Odejmij zwroty ZW od kosztów produktów i inwestycji
    for r_item in return_items:
        doc = r_item.document
        inv = doc.investment
        prod = r_item.product
        qty = Decimal(r_item.quantity or 0)
        val = Decimal(r_item.total_value or 0)
        total_returned_value += val

        if prod.id in product_agg:
            product_agg[prod.id]["total_quantity"] = max(
                Decimal("0"), product_agg[prod.id]["total_quantity"] - qty
            )
            product_agg[prod.id]["total_value"] = max(
                Decimal("0.00"), product_agg[prod.id]["total_value"] - val
            )
        if inv.id in investment_agg:
            investment_agg[inv.id]["returned_value"] += val
            investment_agg[inv.id]["total_value"] = max(
                Decimal("0.00"), investment_agg[inv.id]["total_value"] - val
            )

    grand_total_value = max(Decimal("0.00"), gross_issued_value - total_returned_value)

    # Dolicz rezerwacje do podsumowania inwestycji
    for r in active_reservations:
        inv = r.investment
        if inv.id not in investment_agg:
            investment_agg[inv.id] = {
                "investment": inv,
                "code": inv.code,
                "name": inv.name,
                "status_label": inv.status_label,
                "budget": Decimal(inv.budget or 0),
                "total_value": Decimal("0.00"),
                "returned_value": Decimal("0.00"),
                "reserved_value": Decimal("0.00"),
                "items_count": 0,
            }
        investment_agg[inv.id]["reserved_value"] += r.estimated_value

    by_product = sorted(
        product_agg.values(), key=lambda r: r["total_value"], reverse=True
    )
    for row in by_product:
        row["avg_unit_price"] = (
            (row["total_value"] / row["total_quantity"]).quantize(Decimal("0.01"))
            if row["total_quantity"] > 0
            else Decimal("0.00")
        )

    by_investment = sorted(
        investment_agg.values(),
        key=lambda r: (r["total_value"] + r["reserved_value"]),
        reverse=True,
    )
    for row in by_investment:
        row["remaining_budget"] = (
            (row["budget"] - row["total_value"]).quantize(Decimal("0.01"))
            if row["budget"] > 0
            else None
        )

    selected_investment = (
        session.get(Investment, investment_id) if investment_id else None
    )

    return {
        "selected_investment": selected_investment,
        "items": items,
        "return_items": return_items,
        "gross_issued_value": gross_issued_value.quantize(Decimal("0.01")),
        "total_returned_value": total_returned_value.quantize(Decimal("0.01")),
        "active_reservations": active_reservations,
        "total_reserved_value": total_reserved_value,
        "by_product": by_product,
        "by_investment": by_investment,
        "grand_total_value": grand_total_value.quantize(Decimal("0.01")),
        "items_count": len(items),
        "all_investments": session.query(Investment).order_by(Investment.code).all(),
        "all_categories": session.query(Category).order_by(Category.name).all(),
    }


def get_stocktake_summary(session: Session, stocktake_id: int) -> dict | None:
    """Przygotowuje szczegółowy protokół różnic remanentowych."""
    stocktake = (
        session.query(Stocktake)
        .options(
            joinedload(Stocktake.location),
            joinedload(Stocktake.items).joinedload(StocktakeItem.product),
            joinedload(Stocktake.items).joinedload(StocktakeItem.location),
        )
        .filter(Stocktake.id == stocktake_id)
        .first()
    )
    if stocktake is None:
        return None

    matched_count = 0
    uncounted_count = 0
    surplus_count = 0
    shortage_count = 0
    surplus_value = Decimal("0.00")
    shortage_value = Decimal("0.00")
    system_total_value = Decimal("0.00")
    counted_total_value = Decimal("0.00")

    for item in stocktake.items:
        price = Decimal(item.unit_price or 0)
        sys_qty = Decimal(item.system_quantity or 0)
        system_total_value += (sys_qty * price).quantize(Decimal("0.01"))

        if item.counted_quantity is None:
            uncounted_count += 1
            continue

        cnt_qty = Decimal(item.counted_quantity)
        counted_total_value += (cnt_qty * price).quantize(Decimal("0.01"))
        diff = cnt_qty - sys_qty
        diff_val = (diff * price).quantize(Decimal("0.01"))

        if diff == 0:
            matched_count += 1
        elif diff > 0:
            surplus_count += 1
            surplus_value += diff_val
        else:
            shortage_count += 1
            shortage_value += abs(diff_val)

    return {
        "stocktake": stocktake,
        "items": stocktake.items,
        "matched_count": matched_count,
        "uncounted_count": uncounted_count,
        "surplus_count": surplus_count,
        "shortage_count": shortage_count,
        "surplus_value": surplus_value.quantize(Decimal("0.01")),
        "shortage_value": shortage_value.quantize(Decimal("0.01")),
        "net_difference_value": (surplus_value - shortage_value).quantize(
            Decimal("0.01")
        ),
        "system_total_value": system_total_value.quantize(Decimal("0.01")),
        "counted_total_value": counted_total_value.quantize(Decimal("0.01")),
    }
