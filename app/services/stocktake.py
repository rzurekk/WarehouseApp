from datetime import date, datetime
from decimal import Decimal
from sqlalchemy.orm import Session

from app.models import (
    Location,
    StockLevel,
    StockLot,
    StockMovement,
    Stocktake,
    StocktakeItem,
)
from app.services.inventory import (
    consume_fifo_lots,
    get_or_create_stock_level,
    sync_stock_level_from_lots,
)


class StocktakeError(ValueError):
    """Błąd podczas przeprowadzania remanentu (inwentaryzacji)."""


def generate_stocktake_code(session: Session, dt: date | None = None) -> str:
    """Generuje atomowo kolejny kod remanentu w formacie REM/numer/rok, np. REM/0001/2026."""
    from app.services.inventory import next_sequence_number

    ref_date = dt or date.today()
    year = ref_date.year
    year_str = str(year)
    existing = (
        session.query(Stocktake.code)
        .filter(Stocktake.code.like(f"REM/%/{year_str}"))
        .all()
    )
    max_seq = 0
    for (code,) in existing:
        parts = code.split("/")
        if len(parts) == 3 and parts[0] == "REM" and parts[2] == year_str and parts[1].isdigit():
            max_seq = max(max_seq, int(parts[1]))
    return next_sequence_number(session, "REM", year, existing_max=max_seq)


def populate_stocktake_items(session: Session, stocktake: Stocktake) -> int:
    """
    Wczytuje bieżące stany magazynowe do arkusza remanentowego
    (dla całego magazynu, wybranej strefy lub konkretnej lokalizacji).
    Nie nadpisuje już istniejących pozycji.
    """
    if stocktake.status != "OPEN":
        raise StocktakeError(
            f"Remanent {stocktake.code} ma status '{stocktake.status_label}'. "
            "Arkusz można wczytać wyłącznie dla otwartego remanentu."
        )

    query = session.query(StockLevel).join(Location, StockLevel.location_id == Location.id)
    if stocktake.location_id is not None:
        query = query.filter(StockLevel.location_id == stocktake.location_id)
    elif stocktake.zone_filter and stocktake.zone_filter.strip():
        query = query.filter(Location.zone.ilike(stocktake.zone_filter.strip()))

    stock_levels = query.order_by(Location.code, StockLevel.product_id).all()

    existing_keys = {(item.product_id, item.location_id) for item in stocktake.items}
    added = 0
    for sl in stock_levels:
        key = (sl.product_id, sl.location_id)
        if key in existing_keys:
            continue
        item = StocktakeItem(
            stocktake=stocktake,
            product_id=sl.product_id,
            location_id=sl.location_id,
            system_quantity=Decimal(sl.quantity or 0),
            counted_quantity=None,
            unit_price=sl.average_unit_price,
        )
        session.add(item)
        added += 1

    session.flush()
    return added


def fill_uncounted_with_system(session: Session, stocktake: Stocktake) -> int:
    """Uzupełnia niepoliczone jeszcze pozycje wartością równą stanowi księgowemu."""
    if stocktake.status != "OPEN":
        raise StocktakeError(
            f"Remanent {stocktake.code} jest już zamknięty lub anulowany."
        )
    updated = 0
    for item in stocktake.items:
        if item.counted_quantity is None:
            item.counted_quantity = Decimal(item.system_quantity or 0)
            updated += 1
    session.flush()
    return updated


def close_stocktake(
    session: Session,
    stocktake: Stocktake,
    treat_uncounted_as_system: bool = False,
) -> dict:
    """
    Zamyka i rozlicza remanent:
    - koryguje StockLevel do wartości spisanej z natury (counted_quantity),
    - zapisuje korekty remanentowe w StockMovement (STOCKTAKE_ADJ),
    - zwraca podsumowanie nadwyżek i niedoborów.
    """
    if stocktake.status != "OPEN":
        raise StocktakeError(
            f"Remanent {stocktake.code} ma status '{stocktake.status_label}' – "
            "rozliczyć można wyłącznie otwarty remanent."
        )

    if not stocktake.items:
        raise StocktakeError(
            f"Remanent {stocktake.code} nie zawiera żadnych pozycji. "
            "Użyj akcji 'Wczytaj stany do arkusza' lub dodaj pozycje ręcznie."
        )

    uncounted = [item for item in stocktake.items if item.counted_quantity is None]
    if uncounted and not treat_uncounted_as_system:
        raise StocktakeError(
            f"Remanent {stocktake.code} zawiera {len(uncounted)} niepoliczonych pozycji. "
            "Wprowadź stan z natury dla wszystkich pozycji lub użyj akcji "
            "'Uzupełnij niepoliczone wg stanu księgowego'."
        )

    now = datetime.utcnow()
    adjusted_items = 0
    surplus_count = 0
    shortage_count = 0
    surplus_value = Decimal("0.00")
    shortage_value = Decimal("0.00")

    for item in stocktake.items:
        if item.counted_quantity is None:
            item.counted_quantity = Decimal(item.system_quantity or 0)

        counted = Decimal(item.counted_quantity)
        if counted < 0:
            raise StocktakeError(
                f"Stan z natury nie może być ujemny (produkt: '{item.product}')."
            )

        if stocktake.location_id is not None and item.location_id != stocktake.location_id:
            raise StocktakeError(
                f"Pozycja '{item.product}' nie należy do lokalizacji objętej remanentem."
            )

        level = get_or_create_stock_level(session, item.product_id, item.location_id)
        current_qty = Decimal(level.quantity or 0)
        diff = counted - current_qty

        if diff != 0:
            if diff < 0:
                # Niedobór remanentowy zdejmujemy zgodnie z kolejnością FIFO
                taken = consume_fifo_lots(session, item.product_id, item.location_id, -diff)
                abs_diff_val = sum((val for _, _, val in taken), Decimal("0.00")).quantize(
                    Decimal("0.01")
                )
                price = (
                    (abs_diff_val / (-diff)).quantize(Decimal("0.01"))
                    if diff != 0
                    else Decimal("0.00")
                )
                diff_val = -abs_diff_val
                item.unit_price = price
            else:
                # Nadwyżka remanentowa tworzy nową partię FIFO
                price = Decimal(
                    item.unit_price
                    if item.unit_price is not None
                    else level.average_unit_price
                ).quantize(Decimal("0.01"))
                diff_val = (diff * price).quantize(Decimal("0.01"))
                surplus_lot = StockLot(
                    product_id=item.product_id,
                    location_id=item.location_id,
                    pz_document_id=None,
                    received_date=date.today(),
                    unit_price=price,
                    initial_quantity=diff,
                    remaining_quantity=diff,
                    created_at=now,
                )
                session.add(surplus_lot)
                session.flush()

            level = sync_stock_level_from_lots(session, item.product_id, item.location_id, now)

            session.add(
                StockMovement(
                    movement_date=now,
                    movement_type="STOCKTAKE_ADJ",
                    product_id=item.product_id,
                    location_id=item.location_id,
                    stocktake_id=stocktake.id,
                    quantity_change=diff,
                    quantity_after=level.quantity,
                    unit_price=price,
                    total_value=abs(diff_val),
                    reference=stocktake.code,
                    notes=item.notes or f"Korekta remanentowa FIFO ({stocktake.name})",
                )
            )

            adjusted_items += 1
            if diff > 0:
                surplus_count += 1
                surplus_value += diff_val
            else:
                shortage_count += 1
                shortage_value += abs(diff_val)

    stocktake.status = "CLOSED"
    stocktake.closed_at = now
    session.flush()

    return {
        "adjusted_items": adjusted_items,
        "surplus_count": surplus_count,
        "shortage_count": shortage_count,
        "surplus_value": surplus_value.quantize(Decimal("0.01")),
        "shortage_value": shortage_value.quantize(Decimal("0.01")),
        "net_difference_value": (surplus_value - shortage_value).quantize(
            Decimal("0.01")
        ),
    }
