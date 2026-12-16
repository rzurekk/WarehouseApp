from datetime import date
from decimal import Decimal
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import (
    Location,
    MaterialReservation,
    Product,
    StockDocument,
    StockDocumentItem,
    StockLevel,
    fmt_qty,
)


class ReservationError(ValueError):
    """Błąd podczas tworzenia, zwalniania lub realizacji rezerwacji materiału."""


def get_reserved_quantity(
    session: Session,
    product_id: int,
    location_id: int,
    exclude_reservation_id: int | None = None,
    exclude_investment_id: int | None = None,
) -> Decimal:
    """Zwraca sumę aktywnych rezerwacji dla produktu w danej lokalizacji."""
    query = session.query(func.coalesce(func.sum(MaterialReservation.quantity), 0)).filter(
        MaterialReservation.product_id == product_id,
        MaterialReservation.location_id == location_id,
        MaterialReservation.status == "ACTIVE",
    )
    if exclude_reservation_id is not None:
        query = query.filter(MaterialReservation.id != exclude_reservation_id)
    if exclude_investment_id is not None:
        query = query.filter(MaterialReservation.investment_id != exclude_investment_id)

    total = query.scalar()
    return Decimal(total or 0)


def validate_reservation(session: Session, reservation: MaterialReservation) -> None:
    """Sprawdza, czy można zarezerwować żądaną ilość z wolnego stanu w lokalizacji."""
    qty = Decimal(reservation.quantity or 0)
    if qty <= 0:
        raise ReservationError("Zarezerwowana ilość musi być większa od zera.")

    if not reservation.investment_id and reservation.investment is None:
        raise ReservationError("Rezerwacja musi być przypisana do inwestycji.")

    product_id = reservation.product_id or (
        reservation.product.id if reservation.product else None
    )
    location_id = reservation.location_id or (
        reservation.location.id if reservation.location else None
    )
    if not product_id or not location_id:
        raise ReservationError("Wybierz produkt oraz lokalizację (regał / półkę).")

    with session.no_autoflush:
        level = (
            session.query(StockLevel)
            .filter_by(product_id=product_id, location_id=location_id)
            .with_for_update(of=StockLevel)
            .first()
        )
        physical = Decimal(level.quantity) if level else Decimal("0")
        already_reserved = get_reserved_quantity(
            session,
            product_id=product_id,
            location_id=location_id,
            exclude_reservation_id=reservation.id,
        )
        free_qty = max(Decimal("0"), physical - already_reserved)

        if qty > free_qty:
            product = session.get(Product, product_id)
            location = session.get(Location, location_id)
            unit = product.unit if product else ""
            raise ReservationError(
                f"Niewystarczający wolny stan produktu '{product}' w lokalizacji '{location}' "
                f"(stan fizyczny: {fmt_qty(physical)} {unit}, już zarezerwowane: {fmt_qty(already_reserved)} {unit}, "
                f"wolne do rezerwacji: {fmt_qty(free_qty)} {unit}, żądane: {fmt_qty(qty)} {unit})."
            )


def release_reservation(
    session: Session, reservation: MaterialReservation
) -> MaterialReservation:
    """Zwalnia aktywną rezerwację (przywraca ilość do stanu wolnego)."""
    if reservation.status != "ACTIVE":
        raise ReservationError(
            f"Rezerwacja ma status '{reservation.status_label}' – zwolnić można tylko aktywną rezerwację."
        )
    reservation.status = "CANCELLED"
    session.flush()
    return reservation


def fulfill_reservation_to_wz(
    session: Session, reservation: MaterialReservation
) -> StockDocument:
    """
    Realizuje rezerwację: tworzy i zatwierdza standardowy dokument WZ
    przypisany do inwestycji z rezerwacji i oznacza rezerwację jako Zrealizowaną.
    """
    from app.services.inventory import (
        confirm_document,
        generate_document_number,
        get_current_user_display,
    )

    if reservation.status != "ACTIVE":
        raise ReservationError(
            f"Rezerwacja ma status '{reservation.status_label}' – zrealizować można tylko aktywną rezerwację."
        )

    doc = StockDocument(
        doc_number=generate_document_number(session, "WZ", date.today()),
        doc_type="WZ",
        doc_date=date.today(),
        investment_id=reservation.investment_id,
        purpose=f"Realizacja rezerwacji dla inwestycji {reservation.investment.code}"
        if reservation.investment
        else "Realizacja rezerwacji",
        issued_by=get_current_user_display() or "System",
        source_location_id=reservation.location_id,
        notes=f"Wydanie z rezerwacji #{reservation.id}"
        + (f" ({reservation.notes})" if reservation.notes else ""),
    )
    session.add(doc)
    session.flush()

    item = StockDocumentItem(
        document=doc,
        product_id=reservation.product_id,
        quantity=reservation.quantity,
        unit_price=None,  # WZ wylicza cenę automatycznie wg śr. ważonej z lokalizacji
        source_location_id=reservation.location_id,
        notes=reservation.notes,
    )
    session.add(item)
    session.flush()

    # Oznaczamy konkretną rezerwację jako zrealizowaną i zatwierdzamy standardową WZ
    reservation.status = "FULFILLED"
    reservation.fulfilled_document_id = doc.id
    session.flush()

    confirm_document(session, doc, consume_reservations=False)
    return doc
