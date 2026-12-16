from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from flask import g, has_request_context
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import (
    DocumentSequence,
    FifoAllocation,
    Location,
    MaterialReservation,
    Product,
    StockDocument,
    StockDocumentItem,
    StockLevel,
    StockLot,
    StockMovement,
    fmt_qty,
)
from app.services.reservations import get_reserved_quantity


class InventoryError(ValueError):
    """Błąd logiki magazynowej (walidacja dokumentu, stanu lub partii FIFO)."""


DOC_PREFIXES = {
    "PZ": "PZ",
    "WZ": "WZ",
    "ZW": "ZW",
}


def get_current_user_display() -> str | None:
    """Zwraca imię, nazwisko i login aktualnie zalogowanego użytkownika (jeśli istnieje kontekst HTTP)."""
    if not has_request_context():
        return None
    user = getattr(g, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    first = (getattr(user, "first_name", "") or "").strip()
    last = (getattr(user, "last_name", "") or "").strip()
    username = (getattr(user, "username", "") or "").strip()
    full_name = f"{first} {last}".strip()
    if full_name and username:
        return f"{full_name} ({username})"
    return full_name or username or None


def next_sequence_number(
    session: Session,
    prefix: str,
    year: int,
    existing_max: int = 0,
) -> str:
    """
    Atomowo przydziela kolejny numer w formacie PREFIX/0001/ROK
    z blokadą wiersza (SELECT ... FOR UPDATE) w tabeli document_sequences.
    """
    seq = (
        session.query(DocumentSequence)
        .filter_by(prefix=prefix, year=year)
        .with_for_update(of=DocumentSequence)
        .first()
    )
    if seq is None:
        seq = DocumentSequence(prefix=prefix, year=year, last_number=existing_max)
        session.add(seq)
        session.flush()
    if existing_max > seq.last_number:
        seq.last_number = existing_max
    seq.last_number += 1
    session.flush()
    return f"{prefix}/{seq.last_number:04d}/{year}"


def generate_document_number(
    session: Session, doc_type: str, doc_date: date | None = None
) -> str:
    """Generuje atomowo kolejny numer dokumentu w formacie TYP/numer/rok (np. PZ/0001/2026, ZW/0001/2026)."""
    dt = doc_date or date.today()
    prefix = DOC_PREFIXES.get(doc_type, doc_type)
    year = dt.year
    year_str = str(year)

    existing_numbers = (
        session.query(StockDocument.doc_number)
        .filter(StockDocument.doc_number.like(f"{prefix}/%/{year_str}"))
        .all()
    )
    max_seq = 0
    for (num,) in existing_numbers:
        parts = num.split("/")
        if (
            len(parts) == 3
            and parts[0] == prefix
            and parts[2] == year_str
            and parts[1].isdigit()
        ):
            max_seq = max(max_seq, int(parts[1]))

    return next_sequence_number(session, prefix, year, existing_max=max_seq)


def get_or_create_stock_level(
    session: Session, product_id: int, location_id: int, lock: bool = False
) -> StockLevel:
    """Zwraca istniejący rekord stanu magazynowego dla lokalizacji (opcjonalnie z blokadą FOR UPDATE)."""
    query = session.query(StockLevel).filter_by(
        product_id=product_id, location_id=location_id
    )
    if lock:
        query = query.with_for_update(of=StockLevel)
    level = query.first()
    if level is None:
        location = session.get(Location, location_id)
        if location is None:
            raise InventoryError(f"Nie znaleziono lokalizacji o ID={location_id}.")
        product = session.get(Product, product_id)
        if product is None:
            raise InventoryError(f"Nie znaleziono produktu o ID={product_id}.")
        level = StockLevel(
            product=product,
            location=location,
            quantity=Decimal("0.000"),
            stock_value=Decimal("0.00"),
        )
        session.add(level)
        session.flush()
    return level


def sync_stock_level_from_lots(
    session: Session, product_id: int, location_id: int, now: datetime | None = None
) -> StockLevel:
    """Przelicza stan fizyczny i wartość księgową lokalizacji jako dokładną sumę partii FIFO."""
    level = get_or_create_stock_level(session, product_id, location_id, lock=True)
    active_lots = (
        session.query(StockLot)
        .filter(
            StockLot.product_id == product_id,
            StockLot.location_id == location_id,
            StockLot.remaining_quantity > 0,
        )
        .all()
    )
    total_qty = sum((Decimal(lot.remaining_quantity) for lot in active_lots), Decimal("0"))
    total_val = sum((lot.remaining_value for lot in active_lots), Decimal("0.00"))

    level.quantity = total_qty.quantize(Decimal("0.001"))
    level.stock_value = total_val.quantize(Decimal("0.01"))
    level.updated_at = now or datetime.utcnow()
    return level


def consume_fifo_lots(
    session: Session, product_id: int, location_id: int, qty: Decimal
) -> list[tuple[StockLot, Decimal, Decimal]]:
    """
    Pobiera żądaną ilość z najstarszych partii FIFO (ORDER BY received_date ASC, id ASC)
    z blokadą transakcyjną SELECT ... FOR UPDATE chroniącą przed równoczesnymi wydaniami.
    """
    lots = (
        session.query(StockLot)
        .filter(
            StockLot.product_id == product_id,
            StockLot.location_id == location_id,
            StockLot.remaining_quantity > 0,
        )
        .order_by(StockLot.received_date.asc(), StockLot.id.asc())
        .with_for_update(of=StockLot)
        .all()
    )

    remaining_to_take = Decimal(qty)
    taken: list[tuple[StockLot, Decimal, Decimal]] = []

    for lot in lots:
        if remaining_to_take <= 0:
            break
        lot_rem = Decimal(lot.remaining_quantity)
        take = min(lot_rem, remaining_to_take)
        lot.remaining_quantity = (lot_rem - take).quantize(Decimal("0.001"))
        val = (take * Decimal(lot.unit_price)).quantize(Decimal("0.01"))
        taken.append((lot, take, val))
        remaining_to_take -= take

    if remaining_to_take > 0:
        product = session.get(Product, product_id)
        location = session.get(Location, location_id)
        raise InventoryError(
            f"Brak wystarczających partii FIFO dla produktu '{product}' w lokalizacji '{location}' "
            f"(brakuje: {fmt_qty(remaining_to_take)} {product.unit if product else ''})."
        )

    return taken


def _resolve_item_locations(
    document: StockDocument, item: StockDocumentItem
) -> tuple[Location | None, Location | None]:
    src = item.source_location or document.source_location
    dst = item.destination_location or document.destination_location
    return src, dst


def _consume_investment_reservations(
    session: Session,
    document: StockDocument,
    product_id: int,
    location_id: int,
    qty_issued: Decimal,
) -> None:
    """Rozlicza aktywne rezerwacje tej samej inwestycji po zatwierdzeniu WZ."""
    if not document.investment_id or qty_issued <= 0:
        return

    reservations = (
        session.query(MaterialReservation)
        .filter_by(
            investment_id=document.investment_id,
            product_id=product_id,
            location_id=location_id,
            status="ACTIVE",
        )
        .order_by(MaterialReservation.reserved_at.asc(), MaterialReservation.id.asc())
        .with_for_update(of=MaterialReservation)
        .all()
    )

    remaining = Decimal(qty_issued)
    for res in reservations:
        if remaining <= 0:
            break
        res_qty = Decimal(res.quantity)
        if res_qty <= remaining:
            res.status = "FULFILLED"
            res.fulfilled_document_id = document.id
            remaining -= res_qty
        else:
            res.quantity = res_qty - remaining
            remaining = Decimal("0")


def _get_already_returned_for_wz(
    session: Session, wz_doc_id: int, product_id: int
) -> Decimal:
    """Zwraca sumę ilości danego produktu już zwróconych zatwierdzonymi dokumentami ZW dla danej WZ."""
    total = (
        session.query(func.coalesce(func.sum(StockDocumentItem.quantity), 0))
        .join(StockDocument, StockDocumentItem.document_id == StockDocument.id)
        .filter(
            StockDocument.doc_type == "ZW",
            StockDocument.status == "CONFIRMED",
            StockDocument.parent_document_id == wz_doc_id,
            StockDocumentItem.product_id == product_id,
        )
        .scalar()
    )
    return Decimal(total or 0)


def _get_already_returned_by_lot(
    session: Session, wz_doc_id: int, product_id: int
) -> dict[int, Decimal]:
    """Zwraca mapę {stock_lot_id: już zwrócona ilość} dla wcześniejszych ZW do tej samej WZ."""
    rows = (
        session.query(
            FifoAllocation.stock_lot_id,
            func.coalesce(func.sum(FifoAllocation.quantity), 0),
        )
        .join(StockDocument, FifoAllocation.wz_document_id == StockDocument.id)
        .filter(
            StockDocument.doc_type == "ZW",
            StockDocument.status == "CONFIRMED",
            StockDocument.parent_document_id == wz_doc_id,
            FifoAllocation.product_id == product_id,
        )
        .group_by(FifoAllocation.stock_lot_id)
        .all()
    )
    return {lot_id: Decimal(qty or 0) for lot_id, qty in rows}


def confirm_document(
    session: Session,
    document: StockDocument,
    consume_reservations: bool = True,
    issuer_override: str | None = None,
) -> StockDocument:
    """
    Zatwierdza dokument magazynowy (PZ, WZ lub ZW) w ścisłej metodzie FIFO z blokadami FOR UPDATE:
    - PZ: wymaga ceny jedn. netto i tworzy nową partię FIFO (StockLot) powiązaną z tą PZ,
    - WZ: zdejmuje ilość z najstarszych partii PZ (FIFO), zapisuje ścisłe powiązania FifoAllocation,
    - ZW: zwraca materiał z produkcji z powrotem na oryginalne partie FIFO z wybranej WZ
          i automatycznie pomniejsza koszt przypisanej inwestycji.
    """
    if document.status != "DRAFT":
        raise InventoryError(
            f"Dokument {document.doc_number} ma status '{document.status_label}' – "
            "zatwierdzić można wyłącznie dokument w statusie Szkic."
        )

    if not document.items:
        raise InventoryError(
            f"Dokument {document.doc_number} nie zawiera żadnych pozycji. "
            "Dodaj przynajmniej jeden produkt przed zatwierdzeniem."
        )

    if document.doc_type not in DOC_PREFIXES:
        raise InventoryError(f"Nieobsługiwany typ dokumentu: {document.doc_type}")

    parent_wz: StockDocument | None = None
    if document.doc_type == "ZW":
        parent_wz = document.parent_document or (
            session.get(StockDocument, document.parent_document_id)
            if document.parent_document_id
            else None
        )
        if parent_wz is None or parent_wz.doc_type != "WZ" or parent_wz.status != "CONFIRMED":
            raise InventoryError(
                f"Dokument zwrotu {document.doc_number} musi być powiązany "
                "z zatwierdzonym dokumentem źródłowym WZ."
            )
        if document.investment_id is None and parent_wz.investment_id is not None:
            document.investment_id = parent_wz.investment_id

    # 1. Walidacja wszystkich pozycji i agregacja rozchodów / zwrotów
    required_outgoing: dict[tuple[int, int], Decimal] = defaultdict(lambda: Decimal("0"))
    required_returns: dict[int, Decimal] = defaultdict(lambda: Decimal("0"))
    resolved_items: list[
        tuple[StockDocumentItem, Location | None, Location | None, Decimal]
    ] = []

    for item in document.items:
        qty = Decimal(item.quantity or 0)
        if qty <= 0:
            raise InventoryError(
                f"Ilość dla produktu '{item.product}' musi być większa od zera."
            )

        src, dst = _resolve_item_locations(document, item)

        if document.doc_type == "PZ":
            if dst is None:
                raise InventoryError(
                    f"Dokument PZ wymaga lokalizacji docelowej (regału/półki) dla pozycji '{item.product}'."
                )
            if item.unit_price is None:
                raise InventoryError(
                    f"Dokument PZ wymaga podania ceny jednostkowej netto dla pozycji '{item.product}'."
                )
            if Decimal(item.unit_price) < 0:
                raise InventoryError(
                    f"Cena jednostkowa netto dla produktu '{item.product}' nie może być ujemna."
                )
        elif document.doc_type == "WZ":
            if src is None:
                raise InventoryError(
                    f"Dokument WZ wymaga lokalizacji źródłowej dla pozycji '{item.product}'."
                )
            required_outgoing[(item.product_id, src.id)] += qty
        elif document.doc_type == "ZW":
            if dst is None and parent_wz is not None:
                dst = parent_wz.source_location
            required_returns[item.product_id] += qty

        resolved_items.append((item, src, dst, qty))

    # Walidacja limitów zwrotu ZW względem wydanych ilości na źródłowej WZ
    if document.doc_type == "ZW" and parent_wz is not None:
        issued_by_product: dict[int, Decimal] = defaultdict(lambda: Decimal("0"))
        for wz_item in parent_wz.items:
            issued_by_product[wz_item.product_id] += Decimal(wz_item.quantity or 0)

        for product_id, ret_qty in required_returns.items():
            issued = issued_by_product.get(product_id, Decimal("0"))
            already_ret = _get_already_returned_for_wz(session, parent_wz.id, product_id)
            max_ret = max(Decimal("0"), issued - already_ret)
            if ret_qty > max_ret:
                product = session.get(Product, product_id)
                unit = product.unit if product else ""
                raise InventoryError(
                    f"Nie można zwrócić {fmt_qty(ret_qty)} {unit} produktu '{product}' dla {parent_wz.doc_number} "
                    f"(wydano na WZ: {fmt_qty(issued)} {unit}, już zwrócono: {fmt_qty(already_ret)} {unit}, "
                    f"maksymalny możliwy zwrot: {fmt_qty(max_ret)} {unit})."
                )

    # 2. Sprawdzenie dostępności wolnych stanów z blokadą FOR UPDATE (dla WZ)
    for (product_id, location_id), req_qty in required_outgoing.items():
        level = (
            session.query(StockLevel)
            .filter_by(product_id=product_id, location_id=location_id)
            .with_for_update(of=StockLevel)
            .first()
        )
        physical = Decimal(level.quantity) if level else Decimal("0")

        exclude_inv = document.investment_id if document.doc_type == "WZ" else None
        blocked_reserved = get_reserved_quantity(
            session,
            product_id=product_id,
            location_id=location_id,
            exclude_investment_id=exclude_inv,
        )
        available = max(Decimal("0"), physical - blocked_reserved)

        if available < req_qty:
            product = session.get(Product, product_id)
            location = session.get(Location, location_id)
            if blocked_reserved > 0:
                raise InventoryError(
                    f"Niewystarczający wolny stan magazynowy dla produktu '{product}' "
                    f"w lokalizacji '{location}' (stan fizyczny: {fmt_qty(physical)} {product.unit}, "
                    f"zablokowane rezerwacjami: {fmt_qty(blocked_reserved)} {product.unit}, "
                    f"dostępne: {fmt_qty(available)} {product.unit}, wymagane: {fmt_qty(req_qty)} {product.unit})."
                )
            raise InventoryError(
                f"Niewystarczający stan magazynowy dla produktu '{product}' "
                f"w lokalizacji '{location}' (dostępne: {fmt_qty(physical)} {product.unit}, "
                f"wymagane: {fmt_qty(req_qty)} {product.unit})."
            )

    # 3. Automatyczne przypisanie użytkownika (osoba wydająca / przyjmująca na magazyn)
    if issuer_override:
        document.issued_by = issuer_override
    elif not document.issued_by:
        current_user = get_current_user_display()
        if current_user:
            document.issued_by = current_user
        elif document.doc_type in ("WZ", "ZW"):
            document.issued_by = "System"

    # 4. Wykonanie operacji FIFO i aktualizacja stanów
    now = datetime.utcnow()
    doc_total = Decimal("0.00")

    for item, src, dst, qty in resolved_items:
        if src is not None and item.source_location_id is None:
            item.source_location_id = src.id
        if dst is not None and item.destination_location_id is None:
            item.destination_location_id = dst.id

        if document.doc_type == "PZ":
            unit_price = Decimal(item.unit_price).quantize(Decimal("0.01"))
            item_value = (qty * unit_price).quantize(Decimal("0.01"))
            item.unit_price = unit_price
            item.total_value = item_value
            doc_total += item_value

            lot = StockLot(
                product=item.product,
                location=dst,
                pz_document=document,
                pz_item=item,
                received_date=document.doc_date or date.today(),
                unit_price=unit_price,
                initial_quantity=qty,
                remaining_quantity=qty,
                created_at=now,
            )
            session.add(lot)
            session.flush()

            level = sync_stock_level_from_lots(session, item.product_id, dst.id, now)

            if item.product is not None:
                item.product.last_purchase_price = unit_price

            note_parts = [
                p
                for p in (
                    document.supplier_name,
                    document.external_doc_ref,
                    item.notes or document.notes,
                )
                if p
            ]
            session.add(
                StockMovement(
                    movement_date=now,
                    movement_type="PZ",
                    product_id=item.product_id,
                    location_id=dst.id,
                    document_id=document.id,
                    quantity_change=qty,
                    quantity_after=level.quantity,
                    unit_price=unit_price,
                    total_value=item_value,
                    reference=document.doc_number,
                    notes=" | ".join(note_parts)[:255] if note_parts else None,
                )
            )

        elif document.doc_type == "WZ":
            taken_lots = consume_fifo_lots(session, item.product_id, src.id, qty)
            issue_value = sum((val for _, _, val in taken_lots), Decimal("0.00")).quantize(
                Decimal("0.01")
            )
            eff_unit_price = (
                (issue_value / qty).quantize(Decimal("0.01"))
                if qty > 0
                else Decimal("0.00")
            )

            item.unit_price = eff_unit_price
            item.total_value = issue_value
            doc_total += issue_value

            pz_refs: list[str] = []
            for lot, taken_qty, taken_val in taken_lots:
                alloc = FifoAllocation(
                    wz_document=document,
                    wz_item=item,
                    pz_document_id=lot.pz_document_id,
                    stock_lot=lot,
                    product_id=item.product_id,
                    location_id=src.id,
                    quantity=taken_qty,
                    unit_price=lot.unit_price,
                    total_value=taken_val,
                    created_at=now,
                )
                session.add(alloc)
                if lot.pz_reference not in pz_refs:
                    pz_refs.append(lot.pz_reference)
            session.flush()

            level = sync_stock_level_from_lots(session, item.product_id, src.id, now)

            note_parts = [f"FIFO: {', '.join(pz_refs)}"]
            if document.purpose:
                note_parts.append(document.purpose)
            if item.notes or document.notes:
                note_parts.append(item.notes or document.notes)

            session.add(
                StockMovement(
                    movement_date=now,
                    movement_type="WZ",
                    product_id=item.product_id,
                    location_id=src.id,
                    document_id=document.id,
                    investment_id=document.investment_id,
                    quantity_change=-qty,
                    quantity_after=level.quantity,
                    unit_price=eff_unit_price,
                    total_value=issue_value,
                    reference=document.doc_number,
                    notes=" | ".join(note_parts)[:255],
                )
            )
            if consume_reservations and document.investment_id:
                _consume_investment_reservations(
                    session, document, item.product_id, src.id, qty
                )

        elif document.doc_type == "ZW" and parent_wz is not None:
            # Zwracamy materiał dokładnie na oryginalne partie FIFO z wybranej WZ
            wz_allocs = (
                session.query(FifoAllocation)
                .filter_by(wz_document_id=parent_wz.id, product_id=item.product_id)
                .order_by(FifoAllocation.id.desc())
                .all()
            )
            already_by_lot = _get_already_returned_by_lot(
                session, parent_wz.id, item.product_id
            )

            remaining_ret = qty
            return_value = Decimal("0.00")
            pz_refs = []
            affected_loc_ids: set[int] = set()

            for wz_alloc in wz_allocs:
                if remaining_ret <= 0:
                    break
                used_before = already_by_lot.get(wz_alloc.stock_lot_id, Decimal("0"))
                returnable = max(Decimal("0"), Decimal(wz_alloc.quantity) - used_before)
                if returnable <= 0:
                    continue

                take = min(returnable, remaining_ret)
                take_val = (take * Decimal(wz_alloc.unit_price)).quantize(Decimal("0.01"))
                return_value += take_val

                orig_lot = (
                    session.query(StockLot)
                    .filter_by(id=wz_alloc.stock_lot_id)
                    .with_for_update(of=StockLot)
                    .one()
                )
                target_loc = dst or orig_lot.location

                if target_loc.id == orig_lot.location_id:
                    orig_lot.remaining_quantity = (
                        Decimal(orig_lot.remaining_quantity) + take
                    ).quantize(Decimal("0.001"))
                    returned_lot = orig_lot
                else:
                    returned_lot = StockLot(
                        product_id=item.product_id,
                        location_id=target_loc.id,
                        pz_document_id=orig_lot.pz_document_id,
                        pz_item_id=orig_lot.pz_item_id,
                        received_date=orig_lot.received_date,
                        unit_price=orig_lot.unit_price,
                        initial_quantity=take,
                        remaining_quantity=take,
                        created_at=now,
                    )
                    session.add(returned_lot)
                    session.flush()

                if item.destination_location_id is None:
                    item.destination_location_id = target_loc.id
                affected_loc_ids.add(target_loc.id)

                zw_alloc = FifoAllocation(
                    wz_document=document,
                    wz_item=item,
                    pz_document_id=orig_lot.pz_document_id,
                    stock_lot=orig_lot,
                    target_lot=returned_lot,
                    product_id=item.product_id,
                    location_id=target_loc.id,
                    quantity=take,
                    unit_price=orig_lot.unit_price,
                    total_value=take_val,
                    created_at=now,
                )
                session.add(zw_alloc)
                already_by_lot[wz_alloc.stock_lot_id] = used_before + take
                if orig_lot.pz_reference not in pz_refs:
                    pz_refs.append(orig_lot.pz_reference)
                remaining_ret -= take

            if remaining_ret > 0:
                raise InventoryError(
                    f"Nie udało się przypisać pełnej ilości zwrotu dla '{item.product}' "
                    f"do partii FIFO z {parent_wz.doc_number}."
                )

            session.flush()
            eff_unit_price = (
                (return_value / qty).quantize(Decimal("0.01"))
                if qty > 0
                else Decimal("0.00")
            )
            item.unit_price = eff_unit_price
            item.total_value = return_value.quantize(Decimal("0.01"))
            doc_total += item.total_value

            final_loc_id = item.destination_location_id or next(iter(affected_loc_ids))
            synced_lvl = None
            for lid in affected_loc_ids:
                lvl = sync_stock_level_from_lots(session, item.product_id, lid, now)
                if lid == final_loc_id:
                    synced_lvl = lvl

            note_parts = [f"Zwrot z {parent_wz.doc_number}", f"FIFO: {', '.join(pz_refs)}"]
            if document.purpose:
                note_parts.append(document.purpose)

            session.add(
                StockMovement(
                    movement_date=now,
                    movement_type="ZW",
                    product_id=item.product_id,
                    location_id=final_loc_id,
                    document_id=document.id,
                    investment_id=document.investment_id,
                    quantity_change=qty,
                    quantity_after=synced_lvl.quantity if synced_lvl else Decimal("0"),
                    unit_price=eff_unit_price,
                    total_value=item.total_value,
                    reference=document.doc_number,
                    notes=" | ".join(note_parts)[:255],
                )
            )

    document.total_value = doc_total.quantize(Decimal("0.01"))
    document.status = "CONFIRMED"
    document.confirmed_at = now
    session.flush()
    return document


def cancel_document(session: Session, document: StockDocument) -> StockDocument:
    """
    Anuluje dokument magazynowy (PZ, WZ lub ZW) z pełnym poszanowaniem warstw FIFO i blokad FOR UPDATE.
    """
    if document.status == "CANCELLED":
        raise InventoryError(f"Dokument {document.doc_number} jest już anulowany.")

    if document.status == "DRAFT":
        document.status = "CANCELLED"
        session.flush()
        return document

    now = datetime.utcnow()

    if document.doc_type == "PZ":
        pz_lots = (
            session.query(StockLot)
            .filter(StockLot.pz_document_id == document.id)
            .with_for_update(of=StockLot)
            .all()
        )
        for lot in pz_lots:
            if Decimal(lot.remaining_quantity) < Decimal(lot.initial_quantity):
                raise InventoryError(
                    f"Nie można anulować dokumentu {document.doc_number}: "
                    f"część towaru '{lot.product}' z tej dostawy została już wydana na WZ. "
                    "Najpierw anuluj powiązane dokumenty WZ."
                )

        deltas: dict[tuple[int, int], Decimal] = defaultdict(lambda: Decimal("0"))
        for lot in pz_lots:
            deltas[(lot.product_id, lot.location_id)] += Decimal(lot.remaining_quantity)
        for (pid, lid), qty_to_remove in deltas.items():
            level = (
                session.query(StockLevel)
                .filter_by(product_id=pid, location_id=lid)
                .with_for_update(of=StockLevel)
                .first()
            )
            current = Decimal(level.quantity) if level else Decimal("0")
            reserved = get_reserved_quantity(session, pid, lid)
            if current - qty_to_remove < reserved:
                product = session.get(Product, pid)
                location = session.get(Location, lid)
                raise InventoryError(
                    f"Nie można anulować dokumentu {document.doc_number}: "
                    f"cofnięcie naruszyłoby aktywne rezerwacje dla '{product}' w '{location}'."
                )

        for lot in pz_lots:
            lot.remaining_quantity = Decimal("0.000")
        session.flush()

        for item in document.items:
            _, dst = _resolve_item_locations(document, item)
            if dst is None:
                continue
            lvl = sync_stock_level_from_lots(session, item.product_id, dst.id, now)
            session.add(
                StockMovement(
                    movement_date=now,
                    movement_type="REVERSAL",
                    product_id=item.product_id,
                    location_id=dst.id,
                    document_id=document.id,
                    quantity_change=-Decimal(item.quantity),
                    quantity_after=lvl.quantity,
                    unit_price=Decimal(item.unit_price or 0),
                    total_value=Decimal(item.total_value or 0),
                    reference=f"STORNO {document.doc_number}",
                    notes="Anulowanie dokumentu PZ (wycofanie partii FIFO)",
                )
            )

    elif document.doc_type == "WZ":
        # Blokuj anulowanie WZ, jeśli istnieją do niej zatwierdzone zwroty ZW
        confirmed_zws = (
            session.query(StockDocument)
            .filter(
                StockDocument.doc_type == "ZW",
                StockDocument.status == "CONFIRMED",
                StockDocument.parent_document_id == document.id,
            )
            .count()
        )
        if confirmed_zws > 0:
            raise InventoryError(
                f"Nie można anulować dokumentu {document.doc_number}, ponieważ istnieją do niego "
                "zatwierdzone zwroty z produkcji (ZW). Najpierw anuluj powiązane dokumenty ZW."
            )

        allocations = list(document.fifo_allocations)
        affected_pairs: set[tuple[int, int]] = set()
        for alloc in allocations:
            lot = (
                session.query(StockLot)
                .filter_by(id=alloc.stock_lot_id)
                .with_for_update(of=StockLot)
                .one()
            )
            lot.remaining_quantity = (
                Decimal(lot.remaining_quantity) + Decimal(alloc.quantity)
            ).quantize(Decimal("0.001"))
            affected_pairs.add((alloc.product_id, alloc.location_id))
            session.delete(alloc)
        session.flush()

        synced_levels: dict[tuple[int, int], StockLevel] = {}
        for pid, lid in affected_pairs:
            synced_levels[(pid, lid)] = sync_stock_level_from_lots(session, pid, lid, now)

        for item in document.items:
            src, _ = _resolve_item_locations(document, item)
            if src is None:
                continue
            lvl = synced_levels.get((item.product_id, src.id)) or sync_stock_level_from_lots(
                session, item.product_id, src.id, now
            )
            session.add(
                StockMovement(
                    movement_date=now,
                    movement_type="REVERSAL",
                    product_id=item.product_id,
                    location_id=src.id,
                    document_id=document.id,
                    investment_id=document.investment_id,
                    quantity_change=Decimal(item.quantity),
                    quantity_after=lvl.quantity,
                    unit_price=Decimal(item.unit_price or 0),
                    total_value=Decimal(item.total_value or 0),
                    reference=f"STORNO {document.doc_number}",
                    notes="Anulowanie dokumentu WZ (zwrot na partie FIFO)",
                )
            )

    elif document.doc_type == "ZW":
        allocations = list(document.fifo_allocations)
        for alloc in allocations:
            t_lot = (
                session.query(StockLot)
                .filter_by(id=alloc.target_lot_id or alloc.stock_lot_id)
                .with_for_update(of=StockLot)
                .one()
            )
            if Decimal(t_lot.remaining_quantity) < Decimal(alloc.quantity):
                raise InventoryError(
                    f"Nie można anulować zwrotu {document.doc_number}: "
                    f"część zwróconego towaru '{alloc.product}' została już ponownie wydana."
                )

        # Sprawdź rezerwacje
        deltas_zw: dict[tuple[int, int], Decimal] = defaultdict(lambda: Decimal("0"))
        for alloc in allocations:
            deltas_zw[(alloc.product_id, alloc.location_id)] += Decimal(alloc.quantity)
        for (pid, lid), qty_rem in deltas_zw.items():
            lvl = (
                session.query(StockLevel)
                .filter_by(product_id=pid, location_id=lid)
                .with_for_update(of=StockLevel)
                .first()
            )
            current = Decimal(lvl.quantity) if lvl else Decimal("0")
            reserved = get_reserved_quantity(session, pid, lid)
            if current - qty_rem < reserved:
                raise InventoryError(
                    f"Nie można anulować zwrotu {document.doc_number}: "
                    "cofnięcie naruszyłoby aktywne rezerwacje."
                )

        affected_pairs = set()
        for alloc in allocations:
            t_lot = session.get(StockLot, alloc.target_lot_id or alloc.stock_lot_id)
            t_lot.remaining_quantity = (
                Decimal(t_lot.remaining_quantity) - Decimal(alloc.quantity)
            ).quantize(Decimal("0.001"))
            affected_pairs.add((alloc.product_id, alloc.location_id))
            session.delete(alloc)
        session.flush()

        for pid, lid in affected_pairs:
            sync_stock_level_from_lots(session, pid, lid, now)

        for item in document.items:
            _, dst = _resolve_item_locations(document, item)
            if dst is None:
                continue
            lvl = get_or_create_stock_level(session, item.product_id, dst.id)
            session.add(
                StockMovement(
                    movement_date=now,
                    movement_type="REVERSAL",
                    product_id=item.product_id,
                    location_id=dst.id,
                    document_id=document.id,
                    investment_id=document.investment_id,
                    quantity_change=-Decimal(item.quantity),
                    quantity_after=lvl.quantity,
                    unit_price=Decimal(item.unit_price or 0),
                    total_value=Decimal(item.total_value or 0),
                    reference=f"STORNO {document.doc_number}",
                    notes="Anulowanie zwrotu ZW (zdjęcie z partii FIFO)",
                )
            )

    document.status = "CANCELLED"
    session.flush()
    return document
