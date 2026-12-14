"""Skrypt ładujący realistyczne dane startowe (1 magazyn, WZ pod inwestycje, rezerwacje)."""
from datetime import date, timedelta
from decimal import Decimal

from app import create_app
from app.models import (
    Category,
    Investment,
    Location,
    MaterialReservation,
    Product,
    StockDocument,
    StockDocumentItem,
    Stocktake,
)
from app.services.inventory import confirm_document, generate_document_number
from app.services.reservations import validate_reservation
from app.services.stocktake import generate_stocktake_code, populate_stocktake_items


def seed_demo_data(session) -> bool:
    """Wypełnia bazę przykładowymi danymi, jeśli brakuje produktów."""
    if session.query(Product).count() > 0:
        print("Baza zawiera już dane – pomijam ładowanie danych demo.")
        return False

    # 1. Kategorie
    cat_el = Category(
        code="ELEKTRO",
        name="Materiały elektryczne",
        description="Kable, rozdzielnice, zabezpieczenia",
    )
    cat_hyd = Category(
        code="HYDR",
        name="Hydraulika i HVAC",
        description="Rury, złączki, zawory, pompy",
    )
    cat_bud = Category(
        code="BUD",
        name="Materiały budowlane",
        description="Zaprawy, płyty, profile, kleje",
    )
    cat_narz = Category(
        code="NARZ",
        name="Narzędzia i BHP",
        description="Elektronarzędzia, osprzęt, środki BHP",
    )
    session.add_all([cat_el, cat_hyd, cat_bud, cat_narz])
    session.flush()

    # 2. Lokalizacje w jednym magazynie (Strefa / Regał / Półka)
    loc_a1 = Location(
        code="A-01-01",
        zone="Elektryka",
        rack="Regał A1",
        shelf="Półka 1",
        description="Kable i przewody",
    )
    loc_a2 = Location(
        code="A-02-01",
        zone="Elektryka",
        rack="Regał A2",
        shelf="Półka 1",
        description="Rozdzielnice i aparatura modułowa",
    )
    loc_b1 = Location(
        code="B-01-01",
        zone="Hydraulika",
        rack="Regał B1",
        shelf="Półka 1",
        description="Rury PEX i armatura",
    )
    loc_c1 = Location(
        code="C-01-02",
        zone="Budowlane",
        rack="Regał C1",
        shelf="Paleta 2",
        description="Kleje i chemia budowlana",
    )
    loc_d1 = Location(
        code="D-01-01",
        zone="Narzędzia",
        rack="Szafa D1",
        shelf="Półka 1",
        description="Elektronarzędzia i osprzęt",
    )
    session.add_all([loc_a1, loc_a2, loc_b1, loc_c1, loc_d1])
    session.flush()

    # 3. Produkty (bez ręcznej ceny – ceny wynikają wyłącznie z dokumentów PZ)
    p_kabel = Product(
        sku="EL-KAB-3X25",
        barcode="5901234567014",
        name="Przewód YDYp 3x2,5 mm² 450/750V",
        category=cat_el,
        unit="mb",
        min_stock_level=Decimal("300"),
    )
    p_rozd = Product(
        sku="EL-ROZ-36M",
        barcode="5901234567021",
        name="Rozdzielnica podtynkowa 3x12 (36 modułów) IP40",
        category=cat_el,
        unit="szt.",
        min_stock_level=Decimal("5"),
    )
    p_wyz = Product(
        sku="EL-WYL-B16",
        barcode="5901234567038",
        name="Wyłącznik nadprądowy B16 1P 6kA",
        category=cat_el,
        unit="szt.",
        min_stock_level=Decimal("40"),
    )
    p_rura = Product(
        sku="HY-PEX-20",
        barcode="5901234567045",
        name="Rura wielowarstwowa PEX/AL/PEX 20x2,0",
        category=cat_hyd,
        unit="mb",
        min_stock_level=Decimal("200"),
    )
    p_zawor = Product(
        sku="HY-ZAW-34",
        barcode="5901234567052",
        name='Zawór kulowy mosiężny 3/4" z dławikiem',
        category=cat_hyd,
        unit="szt.",
        min_stock_level=Decimal("25"),
    )
    p_klej = Product(
        sku="BD-KLEJ-C2",
        barcode="5901234567069",
        name="Klej elastyczny C2TE S1 25kg",
        category=cat_bud,
        unit="op.",
        min_stock_level=Decimal("30"),
    )
    p_wiertarka = Product(
        sku="NR-SDS-18V",
        barcode="5901234567076",
        name="Młotowiertarka akumulatorowa SDS-Plus 18V",
        category=cat_narz,
        unit="szt.",
        min_stock_level=Decimal("2"),
    )
    session.add_all([p_kabel, p_rozd, p_wyz, p_rura, p_zawor, p_klej, p_wiertarka])
    session.flush()

    # 4. Inwestycje
    today = date.today()
    inv_osiedle = Investment(
        code="INV-2026-01",
        name="Osiedle Zielony Zakątek – Budynek B",
        client_name="Zielony Zakątek Sp. z o.o.",
        status="IN_PROGRESS",
        budget=Decimal("25000.00"),
        start_date=today - timedelta(days=30),
        end_date=today + timedelta(days=120),
        description="Instalacje elektryczne i wod-kan w budynku wielorodzinnym B.",
    )
    inv_hala = Investment(
        code="INV-2026-02",
        name="Modernizacja Hali LogiPark Zachód",
        client_name="LogiPark Zachód Sp. z o.o.",
        status="IN_PROGRESS",
        budget=Decimal("12000.00"),
        start_date=today - timedelta(days=14),
        end_date=today + timedelta(days=60),
        description="Rozbudowa rozdzielnic głównych i przyłączy technologicznych.",
    )
    session.add_all([inv_osiedle, inv_hala])
    session.flush()

    # 5. Dokumenty PZ (format PZ/numer/rok, dostawca inline bez pola kontakt)
    pz1 = StockDocument(
        doc_number=generate_document_number(session, "PZ", today - timedelta(days=20)),
        doc_type="PZ",
        doc_date=today - timedelta(days=20),
        supplier_name="Hurtownia ElektroMax Sp. z o.o.",
        supplier_tax_id="5213001122",
        external_doc_ref="FV/2026/104",
        destination_location=loc_a1,
        notes="Dostawa materiałów elektrycznych",
    )
    session.add(pz1)
    session.flush()
    session.add_all(
        [
            StockDocumentItem(
                document=pz1,
                product=p_kabel,
                quantity=Decimal("1000"),
                unit_price=Decimal("4.85"),
                destination_location=loc_a1,
            ),
            StockDocumentItem(
                document=pz1,
                product=p_rozd,
                quantity=Decimal("12"),
                unit_price=Decimal("245.00"),
                destination_location=loc_a2,
            ),
            StockDocumentItem(
                document=pz1,
                product=p_wyz,
                quantity=Decimal("120"),
                unit_price=Decimal("18.50"),
                destination_location=loc_a2,
            ),
        ]
    )
    session.flush()
    confirm_document(session, pz1)

    pz2 = StockDocument(
        doc_number=generate_document_number(session, "PZ", today - timedelta(days=15)),
        doc_type="PZ",
        doc_date=today - timedelta(days=15),
        supplier_name="Skład Budowlany Nowy Dom (zakup jednorazowy)",
        supplier_tax_id="6782003344",
        external_doc_ref="FV/03/2026/881",
        destination_location=loc_b1,
        notes="Dostawa hydrauliki, klejów oraz narzędzi",
    )
    session.add(pz2)
    session.flush()
    session.add_all(
        [
            StockDocumentItem(
                document=pz2,
                product=p_rura,
                quantity=Decimal("500"),
                unit_price=Decimal("6.40"),
                destination_location=loc_b1,
            ),
            StockDocumentItem(
                document=pz2,
                product=p_zawor,
                quantity=Decimal("40"),
                unit_price=Decimal("34.90"),
                destination_location=loc_b1,
            ),
            StockDocumentItem(
                document=pz2,
                product=p_klej,
                quantity=Decimal("60"),
                unit_price=Decimal("58.00"),
                destination_location=loc_c1,
            ),
            StockDocumentItem(
                document=pz2,
                product=p_wiertarka,
                quantity=Decimal("4"),
                unit_price=Decimal("1190.00"),
                destination_location=loc_d1,
            ),
        ]
    )
    session.flush()
    confirm_document(session, pz2)

    # 6. Druga dostawa PZ (inna cena kabla – demonstracja FIFO na dwóch partiach!)
    pz3 = StockDocument(
        doc_number=generate_document_number(session, "PZ", today - timedelta(days=10)),
        doc_type="PZ",
        doc_date=today - timedelta(days=10),
        supplier_name="ElektroHurt Bis Sp. z o.o.",
        supplier_tax_id="7771112233",
        external_doc_ref="FV/2026/220",
        destination_location=loc_a1,
        notes="Dodatkowa partia przewodu po wyższej cenie zakupu",
    )
    session.add(pz3)
    session.flush()
    session.add(
        StockDocumentItem(
            document=pz3,
            product=p_kabel,
            quantity=Decimal("200"),
            unit_price=Decimal("5.35"),
            destination_location=loc_a1,
        )
    )
    session.flush()
    confirm_document(session, pz3)

    # 7. Standardowe WZ przypisane do inwestycji (format WZ/numer/rok, z przeznaczeniem, wydającym i odbierającym)
    wz_inv1 = StockDocument(
        doc_number=generate_document_number(session, "WZ", today - timedelta(days=7)),
        doc_type="WZ",
        doc_date=today - timedelta(days=7),
        investment=inv_osiedle,
        purpose="Etap I – okablowanie pionów i instalacja wodna Budynek B",
        issued_by="Administrator Magazynu (admin)",
        received_by="Marek Nowak (brygadzista)",
        source_location=loc_a1,
        notes="Wydanie materiałów na budowę zgodnie z harmonogramem",
    )
    session.add(wz_inv1)
    session.flush()
    session.add_all(
        [
            StockDocumentItem(
                document=wz_inv1,
                product=p_kabel,
                quantity=Decimal("650"),
                source_location=loc_a1,
            ),
            StockDocumentItem(
                document=wz_inv1,
                product=p_rozd,
                quantity=Decimal("6"),
                source_location=loc_a2,
            ),
            StockDocumentItem(
                document=wz_inv1,
                product=p_wyz,
                quantity=Decimal("70"),
                source_location=loc_a2,
            ),
            StockDocumentItem(
                document=wz_inv1,
                product=p_rura,
                quantity=Decimal("350"),
                source_location=loc_b1,
            ),
            StockDocumentItem(
                document=wz_inv1,
                product=p_zawor,
                quantity=Decimal("22"),
                source_location=loc_b1,
            ),
        ]
    )
    session.flush()
    confirm_document(session, wz_inv1)

    wz_inv2 = StockDocument(
        doc_number=generate_document_number(session, "WZ", today - timedelta(days=3)),
        doc_type="WZ",
        doc_date=today - timedelta(days=3),
        investment=inv_hala,
        purpose="Montaż rozdzielnic głównych i okablowania w Hali LogiPark",
        issued_by="Administrator Magazynu (admin)",
        received_by="Piotr Wiśniewski (elektromonter)",
        source_location=loc_a2,
        notes="Wydanie rozdzielnic i zabezpieczeń do Hali LogiPark",
    )
    session.add(wz_inv2)
    session.flush()
    session.add_all(
        [
            StockDocumentItem(
                document=wz_inv2,
                product=p_rozd,
                quantity=Decimal("3"),
                source_location=loc_a2,
            ),
            StockDocumentItem(
                document=wz_inv2,
                product=p_wyz,
                quantity=Decimal("25"),
                source_location=loc_a2,
            ),
            StockDocumentItem(
                document=wz_inv2,
                product=p_kabel,
                quantity=Decimal("400"),
                source_location=loc_a1,
            ),
            StockDocumentItem(
                document=wz_inv2,
                product=p_klej,
                quantity=Decimal("35"),
                source_location=loc_c1,
            ),
        ]
    )
    session.flush()
    confirm_document(session, wz_inv2)

    # 8. Standardowe WZ bez inwestycji
    wz_std = StockDocument(
        doc_number=generate_document_number(session, "WZ", today - timedelta(days=2)),
        doc_type="WZ",
        doc_date=today - timedelta(days=2),
        supplier_name="Ekipa serwisowa",
        purpose="Prace serwisowe i konserwacyjne",
        issued_by="Administrator Magazynu (admin)",
        received_by="Tomasz Zieliński",
        source_location=loc_d1,
        notes="Wydanie 3 szt. młotowiertarek do serwisu",
    )
    session.add(wz_std)
    session.flush()
    session.add(
        StockDocumentItem(
            document=wz_std,
            product=p_wiertarka,
            quantity=Decimal("3"),
            source_location=loc_d1,
        )
    )
    session.flush()
    confirm_document(session, wz_std)

    # 8b. Zwrot z produkcji (ZW) – częściowy zwrot przewodu z WZ #1 na pierwotną partię FIFO
    zw1 = StockDocument(
        doc_number=generate_document_number(session, "ZW", today - timedelta(days=1)),
        doc_type="ZW",
        doc_date=today - timedelta(days=1),
        parent_document=wz_inv1,
        investment=inv_osiedle,
        purpose="Zwrot nadwyżki przewodu po zakończeniu Etapu I (Budynek B)",
        issued_by="Administrator Magazynu (admin)",
        received_by="Marek Nowak (brygadzista)",
        destination_location=loc_a1,
        notes="Częściowy zwrot niezużytego przewodu YDYp 3x2,5 z budowy",
    )
    session.add(zw1)
    session.flush()
    session.add(
        StockDocumentItem(
            document=zw1,
            product=p_kabel,
            quantity=Decimal("50"),
            destination_location=loc_a1,
        )
    )
    session.flush()
    confirm_document(session, zw1)

    # 9. Przykładowe aktywne rezerwacje materiałów pod inwestycje (zostają w magazynie!)
    res1 = MaterialReservation(
        investment=inv_osiedle,
        product=p_kabel,
        location=loc_a1,
        quantity=Decimal("80"),
        expires_at=today + timedelta(days=14),
        notes="Zarezerwowane pod Etap II okablowania Budynku B",
    )
    validate_reservation(session, res1)
    session.add(res1)

    res2 = MaterialReservation(
        investment=inv_hala,
        product=p_rura,
        location=loc_b1,
        quantity=Decimal("100"),
        expires_at=today + timedelta(days=10),
        notes="Rezerwacja pod przyłącze technologiczne Hali",
    )
    validate_reservation(session, res2)
    session.add(res2)

    # 10. Otwarty przykładowy remanent (format REM/numer/rok)
    st = Stocktake(
        code=generate_stocktake_code(session, today),
        name="Remanent kwartalny – cały magazyn",
        notes="Przykładowy otwarty arkusz remanentowy z wczytanymi stanami z regałów i półek.",
    )
    session.add(st)
    session.flush()
    populate_stocktake_items(session, st)

    session.commit()
    print("Załadowano przykładowe dane magazynowe (PZ, WZ z FIFO, rezerwacje, inwestycje, remanent).")
    return True


if __name__ == "__main__":
    app = create_app()
    with app.app_context():
        db = app.extensions["warehouse_db"]
        seed_demo_data(db.session)
