from datetime import date, timedelta
from decimal import Decimal
import pytest

from app.models import (
    Category,
    FifoAllocation,
    Investment,
    Location,
    MaterialReservation,
    Product,
    StockDocument,
    StockDocumentItem,
    StockLevel,
    StockMovement,
    Stocktake,
)
from app.seed import seed_demo_data
from app.services.exports import export_to_csv, export_to_xlsx, generate_barcode_svg
from app.services.inventory import (
    InventoryError,
    cancel_document,
    confirm_document,
    generate_document_number,
)
from app.services.reports import (
    get_dashboard_metrics,
    get_investment_material_report,
    get_low_stock_products,
)
from app.services.reservations import (
    ReservationError,
    fulfill_reservation_to_wz,
    release_reservation,
    validate_reservation,
)
from app.services.stocktake import (
    StocktakeError,
    close_stocktake,
    generate_stocktake_code,
    populate_stocktake_items,
)


def _setup_basic_entities(session):
    cat = Category(code="EL", name="Elektryka")
    loc1 = Location(code="A-01-01", zone="Elektryka", rack="Regał A1", shelf="Półka 1")
    loc2 = Location(code="A-02-01", zone="Elektryka", rack="Regał A2", shelf="Półka 1")
    session.add_all([cat, loc1, loc2])
    session.flush()

    prod = Product(
        sku="SKU-001",
        barcode="5901234567890",
        name="Przewód 3x2.5",
        category=cat,
        unit="mb",
        min_stock_level=Decimal("50"),
    )
    inv1 = Investment(
        code="INV-01",
        name="Budowa domu A",
        client_name="Jan Kowalski",
        status="IN_PROGRESS",
        budget=Decimal("2000.00"),
    )
    inv2 = Investment(
        code="INV-02",
        name="Hala magazynowa B",
        client_name="Firma XYZ",
        status="IN_PROGRESS",
        budget=Decimal("3000.00"),
    )
    session.add_all([prod, inv1, inv2])
    session.flush()
    return cat, loc1, loc2, prod, inv1, inv2


def test_strict_fifo_across_pz_wz_and_storno(session):
    _, loc1, _, prod, inv1, _ = _setup_basic_entities(session)
    d1 = date.today() - timedelta(days=10)
    d2 = date.today() - timedelta(days=5)

    # PZ bez ceny rzuca błąd
    pz_no_price = StockDocument(
        doc_number=generate_document_number(session, "PZ", d1),
        doc_type="PZ",
        doc_date=d1,
        destination_location=loc1,
    )
    session.add(pz_no_price)
    session.flush()
    session.add(StockDocumentItem(document=pz_no_price, product=prod, quantity=Decimal("10")))
    session.flush()
    with pytest.raises(InventoryError, match="wymaga podania ceny"):
        confirm_document(session, pz_no_price)
    session.delete(pz_no_price)
    session.flush()

    # PZ #1 (starsza, d1): 50 mb po 10.00 PLN = 500.00 PLN
    pz1 = StockDocument(
        doc_number=generate_document_number(session, "PZ", d1),
        doc_type="PZ",
        doc_date=d1,
        destination_location=loc1,
    )
    session.add(pz1)
    session.flush()
    session.add(
        StockDocumentItem(
            document=pz1, product=prod, quantity=Decimal("50"), unit_price=Decimal("10.00")
        )
    )
    session.flush()
    confirm_document(session, pz1)

    # PZ #2 (nowsza, d2): 100 mb po 14.00 PLN = 1400.00 PLN
    pz2 = StockDocument(
        doc_number=generate_document_number(session, "PZ", d2),
        doc_type="PZ",
        doc_date=d2,
        destination_location=loc1,
    )
    session.add(pz2)
    session.flush()
    session.add(
        StockDocumentItem(
            document=pz2, product=prod, quantity=Decimal("100"), unit_price=Decimal("14.00")
        )
    )
    session.flush()
    confirm_document(session, pz2)

    sl1 = session.query(StockLevel).filter_by(product_id=prod.id, location_id=loc1.id).one()
    assert sl1.quantity == Decimal("150")
    assert sl1.stock_value == Decimal("1900.00")

    # WZ pod inwestycję na 70 mb -> ścisłe FIFO:
    # 50 mb z PZ #1 (50 * 10.00 = 500.00) + 20 mb z PZ #2 (20 * 14.00 = 280.00) = 780.00 PLN
    wz = StockDocument(
        doc_number=generate_document_number(session, "WZ"),
        doc_type="WZ",
        doc_date=date.today(),
        investment=inv1,
        purpose="Okablowanie parteru",
        received_by="Jan Pobierający",
        source_location=loc1,
    )
    session.add(wz)
    session.flush()
    session.add(StockDocumentItem(document=wz, product=prod, quantity=Decimal("70")))
    session.flush()
    confirm_document(session, wz, issuer_override="Anna Wydająca (anna)")

    session.refresh(sl1)
    session.refresh(inv1)
    assert wz.issued_by == "Anna Wydająca (anna)"
    assert wz.received_by == "Jan Pobierający"
    assert wz.purpose == "Okablowanie parteru"
    assert wz.total_value == Decimal("780.00")
    assert inv1.total_material_value == Decimal("780.00")
    assert sl1.quantity == Decimal("80")
    assert sl1.stock_value == Decimal("1120.00")

    allocs = (
        session.query(FifoAllocation)
        .filter_by(wz_document_id=wz.id)
        .order_by(FifoAllocation.id.asc())
        .all()
    )
    assert len(allocs) == 2
    assert allocs[0].pz_document_id == pz1.id
    assert allocs[0].quantity == Decimal("50")
    assert allocs[0].total_value == Decimal("500.00")
    assert allocs[1].pz_document_id == pz2.id
    assert allocs[1].quantity == Decimal("20")
    assert allocs[1].total_value == Decimal("280.00")
    assert pz1.doc_number in wz.pz_links_summary
    assert pz2.doc_number in wz.pz_links_summary

    # Nie można anulować PZ #1 dopóki WZ korzysta z jej partii
    with pytest.raises(InventoryError, match="została już wydana"):
        cancel_document(session, pz1)

    # Storno WZ zwraca dokładnie 50 mb na PZ #1 i 20 mb na PZ #2
    cancel_document(session, wz)
    session.refresh(sl1)
    session.refresh(inv1)
    assert sl1.quantity == Decimal("150")
    assert sl1.stock_value == Decimal("1900.00")
    assert inv1.total_material_value == Decimal("0.00")

    # Po storno WZ można anulować PZ #1
    cancel_document(session, pz1)
    session.refresh(sl1)
    assert sl1.quantity == Decimal("100")
    assert sl1.stock_value == Decimal("1400.00")


def test_numbering_format_pz_and_wz(session):
    _, loc1, _, prod, inv1, _ = _setup_basic_entities(session)
    year = date.today().year

    pz_num = generate_document_number(session, "PZ")
    assert pz_num == f"PZ/0001/{year}"
    pz = StockDocument(
        doc_number=pz_num,
        doc_type="PZ",
        doc_date=date.today(),
        supplier_name="Jednorazowy Dostawca Sp. z o.o.",
        supplier_tax_id="1234567890",
        external_doc_ref="FV/2026/01",
        destination_location=loc1,
    )
    session.add(pz)
    session.flush()
    session.add(
        StockDocumentItem(
            document=pz, product=prod, quantity=Decimal("100"), unit_price=Decimal("5.00")
        )
    )
    session.flush()
    confirm_document(session, pz)

    wz_num = generate_document_number(session, "WZ")
    assert wz_num == f"WZ/0001/{year}"
    wz = StockDocument(
        doc_number=wz_num,
        doc_type="WZ",
        doc_date=date.today(),
        investment=inv1,
        purpose="Instalacja",
        received_by="Adam Kowalczyk",
        source_location=loc1,
    )
    session.add(wz)
    session.flush()
    session.add(StockDocumentItem(document=wz, product=prod, quantity=Decimal("30")))
    session.flush()
    confirm_document(session, wz)

    sl1 = session.query(StockLevel).filter_by(product_id=prod.id, location_id=loc1.id).one()
    session.refresh(inv1)
    assert sl1.quantity == Decimal("70")
    assert sl1.stock_value == Decimal("350.00")
    assert inv1.total_material_value == Decimal("150.00")
    assert generate_document_number(session, "WZ") == f"WZ/0002/{year}"


def test_material_reservation_workflow(session):
    _, loc1, _, prod, inv1, inv2 = _setup_basic_entities(session)

    pz = StockDocument(
        doc_number=generate_document_number(session, "PZ"),
        doc_type="PZ",
        doc_date=date.today(),
        destination_location=loc1,
    )
    session.add(pz)
    session.flush()
    session.add(
        StockDocumentItem(
            document=pz, product=prod, quantity=Decimal("100"), unit_price=Decimal("5.00")
        )
    )
    session.flush()
    confirm_document(session, pz)

    res = MaterialReservation(
        investment=inv1,
        product=prod,
        location=loc1,
        quantity=Decimal("70"),
        notes="Na kolejny tydzień",
    )
    validate_reservation(session, res)
    session.add(res)
    session.flush()

    sl1 = session.query(StockLevel).filter_by(product_id=prod.id, location_id=loc1.id).one()
    session.refresh(prod)
    session.refresh(inv1)
    assert sl1.quantity == Decimal("100")
    assert sl1.reserved_quantity == Decimal("70")
    assert sl1.available_quantity == Decimal("30")
    assert inv1.total_reserved_value == Decimal("350.00")

    res_too_much = MaterialReservation(
        investment=inv2,
        product=prod,
        location=loc1,
        quantity=Decimal("40"),
    )
    with pytest.raises(ReservationError, match="Niewystarczający wolny stan"):
        validate_reservation(session, res_too_much)

    wz_other = StockDocument(
        doc_number=generate_document_number(session, "WZ"),
        doc_type="WZ",
        doc_date=date.today(),
        investment=inv2,
        source_location=loc1,
    )
    session.add(wz_other)
    session.flush()
    session.add(StockDocumentItem(document=wz_other, product=prod, quantity=Decimal("40")))
    session.flush()
    with pytest.raises(InventoryError, match="zablokowane rezerwacjami"):
        confirm_document(session, wz_other)

    wz_from_res = fulfill_reservation_to_wz(session, res)
    session.refresh(sl1)
    session.refresh(res)
    session.refresh(inv1)

    assert wz_from_res.doc_type == "WZ"
    assert wz_from_res.status == "CONFIRMED"
    assert res.status == "FULFILLED"
    assert sl1.quantity == Decimal("30")
    assert sl1.stock_value == Decimal("150.00")
    assert inv1.total_material_value == Decimal("350.00")

    res2 = MaterialReservation(
        investment=inv2,
        product=prod,
        location=loc1,
        quantity=Decimal("20"),
    )
    validate_reservation(session, res2)
    session.add(res2)
    session.flush()
    release_reservation(session, res2)
    assert res2.status == "CANCELLED"


def test_low_stock_alerts(session):
    _, loc1, _, prod, _, _ = _setup_basic_entities(session)
    pz = StockDocument(
        doc_number=generate_document_number(session, "PZ"),
        doc_type="PZ",
        doc_date=date.today(),
        destination_location=loc1,
    )
    session.add(pz)
    session.flush()
    session.add(
        StockDocumentItem(
            document=pz, product=prod, quantity=Decimal("20"), unit_price=Decimal("5.00")
        )
    )
    session.flush()
    confirm_document(session, pz)

    alerts = get_low_stock_products(session)
    assert len(alerts) == 1
    assert alerts[0]["shortage"] == Decimal("30")
    assert alerts[0]["restock_cost"] == Decimal("150.00")


def test_stocktake_remanent_fifo_workflow(session):
    _, loc1, _, prod, _, _ = _setup_basic_entities(session)
    year = date.today().year

    pz1 = StockDocument(
        doc_number=generate_document_number(session, "PZ"),
        doc_type="PZ",
        doc_date=date.today() - timedelta(days=5),
        destination_location=loc1,
    )
    session.add(pz1)
    session.flush()
    session.add(
        StockDocumentItem(
            document=pz1, product=prod, quantity=Decimal("5"), unit_price=Decimal("4.00")
        )
    )
    session.flush()
    confirm_document(session, pz1)

    pz2 = StockDocument(
        doc_number=generate_document_number(session, "PZ"),
        doc_type="PZ",
        doc_date=date.today() - timedelta(days=1),
        destination_location=loc1,
    )
    session.add(pz2)
    session.flush()
    session.add(
        StockDocumentItem(
            document=pz2, product=prod, quantity=Decimal("10"), unit_price=Decimal("10.00")
        )
    )
    session.flush()
    confirm_document(session, pz2)

    st_code = generate_stocktake_code(session)
    assert st_code == f"REM/0001/{year}"
    st = Stocktake(
        code=st_code,
        name="Remanent FIFO",
        zone_filter="Elektryka",
    )
    session.add(st)
    session.flush()

    added = populate_stocktake_items(session, st)
    assert added == 1

    with pytest.raises(StocktakeError, match="niepoliczonych"):
        close_stocktake(session, st, treat_uncounted_as_system=False)

    st.items[0].counted_quantity = Decimal("8")
    summary = close_stocktake(session, st)
    assert st.status == "CLOSED"
    assert summary["adjusted_items"] == 1
    assert summary["shortage_count"] == 1
    assert summary["shortage_value"] == Decimal("40.00")
    assert summary["net_difference_value"] == Decimal("-40.00")

    sl = session.query(StockLevel).filter_by(product_id=prod.id, location_id=loc1.id).one()
    assert sl.quantity == Decimal("8")
    assert sl.stock_value == Decimal("80.00")


def test_exports_and_barcode():
    csv_bytes = export_to_csv(["SKU", "Nazwa"], [["EL-1", "Żarówka LED"]])
    assert csv_bytes.startswith(b"\xef\xbb\xbf")
    assert "Żarówka LED".encode("utf-8") in csv_bytes

    xlsx_bytes = export_to_xlsx(
        "Test",
        ["SKU", "Wartość"],
        [["EL-1", Decimal("123.45")]],
        summary_row=["RAZEM", Decimal("123.45")],
    )
    assert xlsx_bytes[:2] == b"PK"

    svg = generate_barcode_svg("5901234567014")
    assert "<svg" in svg
    assert "</svg>" in svg


def test_http_views_and_personalized_pz_wz(auth_client, session):
    assert seed_demo_data(session) is True

    metrics = get_dashboard_metrics(session)
    assert metrics["total_products"] == 7
    assert metrics["total_locations"] == 5
    assert metrics["total_investments_value"] > 0
    assert metrics["active_reservations_count"] == 2

    endpoints = [
        "/",
        "/productmodelview/list/",
        "/productmodelview/add",
        "/categorymodelview/list/",
        "/locationmodelview/list/",
        "/stocklevelmodelview/list/",
        "/stocklotmodelview/list/",
        "/pz/list/",
        "/pz/add",
        "/pz-items/list/",
        "/pz-items/add",
        "/wz/list/",
        "/wz/add",
        "/wz-items/list/",
        "/wz-items/add",
        "/zw/list/",
        "/zw/add",
        "/zw-items/list/",
        "/zw-items/add",
        "/fifoallocationmodelview/list/",
        "/stockmovementmodelview/list/",
        "/investmentmodelview/list/",
        "/materialreservationmodelview/list/",
        "/materialreservationmodelview/add",
        "/investment-report/",
        "/investment-report/?export=csv",
        "/investment-report/?export=xlsx",
        "/low-stock-alerts/",
        "/low-stock-alerts/?export=xlsx",
        "/stocktakemodelview/list/",
        "/stockvaluebylocationchartview/chart/",
        "/investmentvaluechartview/chart/",
        "/productsbycategorychartview/chart/",
        "/movementsbytypechartview/chart/",
    ]
    for url in endpoints:
        resp = auth_client.get(url)
        assert resp.status_code == 200, f"Endpoint {url} zwrócił {resp.status_code}"

    # Spersonalizowany formularz PZ: ma dostawcę/NIP/FV, NIE ma przeznaczenia ani pobierającego
    pz_add = auth_client.get("/pz/add")
    assert b'name="supplier_name"' in pz_add.data
    assert b'name="external_doc_ref"' in pz_add.data
    assert b'name="purpose"' not in pz_add.data
    assert b'name="received_by"' not in pz_add.data

    # Spersonalizowany formularz WZ: ma inwestycję, przeznaczenie i pobierającego; NIE ma dostawcy ani ręcznego wydającego
    wz_add = auth_client.get("/wz/add")
    assert b'name="purpose"' in wz_add.data
    assert b'name="received_by"' in wz_add.data
    assert b'name="supplier_name"' not in wz_add.data
    assert b'name="issued_by"' not in wz_add.data

    # Spersonalizowany formularz ZW: ma źródłową WZ, powód zwrotu i zwracającego; NIE ma dostawcy ani ręcznego przyjmującego
    zw_add = auth_client.get("/zw/add")
    assert b'name="parent_document"' in zw_add.data
    assert b'name="purpose"' in zw_add.data
    assert b'name="received_by"' in zw_add.data
    assert b'name="supplier_name"' not in zw_add.data
    assert b'name="issued_by"' not in zw_add.data

    # Spersonalizowane pozycje: PZ ma cenę netto, WZ i ZW NIE mają ręcznej ceny
    pz_item_add = auth_client.get("/pz-items/add")
    assert b'name="unit_price"' in pz_item_add.data
    wz_item_add = auth_client.get("/wz-items/add")
    assert b'name="unit_price"' not in wz_item_add.data
    zw_item_add = auth_client.get("/zw-items/add")
    assert b'name="unit_price"' not in zw_item_add.data

    # Utworzenie WZ przez formularz automatycznie ustawia doc_type="WZ" i issued_by="Test Admin (admin)"
    resp_create_wz = auth_client.post(
        "/wz/add",
        data={
            "doc_date": date.today().isoformat(),
            "purpose": "Testowe wydanie serwisowe",
            "received_by": "Krzysztof Kowalski",
        },
        follow_redirects=True,
    )
    assert resp_create_wz.status_code == 200
    created_wz = (
        session.query(StockDocument)
        .filter_by(purpose="Testowe wydanie serwisowe")
        .one()
    )
    assert created_wz.doc_type == "WZ"
    assert created_wz.received_by == "Krzysztof Kowalski"
    assert created_wz.issued_by == "Test Admin (admin)"

    # Wydruki PDF dla PZ i WZ
    docs = session.query(StockDocument).filter(StockDocument.status == "CONFIRMED").all()
    assert len(docs) >= 4
    for doc in docs:
        resp_pdf = auth_client.get(f"/pdf/document/{doc.id}")
        assert resp_pdf.status_code == 200
        assert resp_pdf.mimetype == "application/pdf"
        assert resp_pdf.data.startswith(b"%PDF-")


def test_login_page_polish_labels(app):
    client = app.test_client()
    resp = client.get("/", follow_redirects=True)
    assert resp.status_code == 200
    assert "Zaloguj się".encode("utf-8") in resp.data
    assert "Zarejestruj się".encode("utf-8") not in resp.data


def test_all_modelview_order_columns_are_sortable(app, auth_client, session):
    """Weryfikuje, że żadna kolumna sortowalna (order_columns) w żadnym ModelView nie jest @property."""
    from flask_appbuilder import ModelView

    seed_demo_data(session)
    ab = app.extensions["warehouse_ab"]
    for view in ab.baseviews:
        if not isinstance(view, ModelView):
            continue
        if not view.__class__.__module__.startswith("app."):
            continue
        model_cls = view.datamodel.obj
        for col in view.order_columns:
            attr = getattr(model_cls, col, None)
            assert not isinstance(attr, property), (
                f"{view.__class__.__name__}.order_columns zawiera @property '{col}'"
            )
            url = f"{view.route_base}/list/?_oc_{view.__class__.__name__}={col}&_od_{view.__class__.__name__}=asc"
            resp = auth_client.get(url)
            assert resp.status_code == 200, f"Sortowanie {url} zwróciło {resp.status_code}"


def test_zw_production_return_fifo_and_investment_adjustment(session):
    """Test pełnego cyklu dokumentu ZW: zwrot na partie FIFO, korekta kosztu inwestycji, limity, storno."""
    _, loc1, _, prod, inv1, _ = _setup_basic_entities(session)
    year = date.today().year
    d1 = date.today() - timedelta(days=10)
    d2 = date.today() - timedelta(days=5)

    # 2 partie PZ po różnych cenach
    pz1 = StockDocument(
        doc_number=generate_document_number(session, "PZ", d1),
        doc_type="PZ",
        doc_date=d1,
        destination_location=loc1,
    )
    session.add(pz1)
    session.flush()
    session.add(
        StockDocumentItem(
            document=pz1, product=prod, quantity=Decimal("50"), unit_price=Decimal("10.00")
        )
    )
    session.flush()
    confirm_document(session, pz1)

    pz2 = StockDocument(
        doc_number=generate_document_number(session, "PZ", d2),
        doc_type="PZ",
        doc_date=d2,
        destination_location=loc1,
    )
    session.add(pz2)
    session.flush()
    session.add(
        StockDocumentItem(
            document=pz2, product=prod, quantity=Decimal("100"), unit_price=Decimal("14.00")
        )
    )
    session.flush()
    confirm_document(session, pz2)

    # WZ na 70 mb: 50 @ 10.00 + 20 @ 14.00 = 780.00 PLN
    wz = StockDocument(
        doc_number=generate_document_number(session, "WZ"),
        doc_type="WZ",
        doc_date=date.today(),
        investment=inv1,
        purpose="Etap I",
        received_by="Brygadzista",
        source_location=loc1,
    )
    session.add(wz)
    session.flush()
    session.add(StockDocumentItem(document=wz, product=prod, quantity=Decimal("70")))
    session.flush()
    confirm_document(session, wz, issuer_override="Magazynier")

    # ZW częściowy na 30 mb (powinien odziedziczyć inwestycję z WZ i przywrócić 20 @ 14.00 + 10 @ 10.00 = 380.00 PLN)
    zw_num = generate_document_number(session, "ZW")
    assert zw_num == f"ZW/0001/{year}"
    zw = StockDocument(
        doc_number=zw_num,
        doc_type="ZW",
        doc_date=date.today(),
        parent_document=wz,
        purpose="Zwrot nadwyżki z produkcji",
        received_by="Brygadzista",
        destination_location=loc1,
    )
    session.add(zw)
    session.flush()
    session.add(StockDocumentItem(document=zw, product=prod, quantity=Decimal("30")))
    session.flush()
    confirm_document(session, zw, issuer_override="Magazynier")

    sl1 = session.query(StockLevel).filter_by(product_id=prod.id, location_id=loc1.id).one()
    session.refresh(inv1)
    assert zw.investment_id == inv1.id
    assert zw.total_value == Decimal("380.00")
    assert sl1.quantity == Decimal("110")
    assert sl1.stock_value == Decimal("1500.00")
    assert inv1.total_issued_value == Decimal("780.00")
    assert inv1.total_returned_value == Decimal("380.00")
    assert inv1.total_material_value == Decimal("400.00")

    # Raport inwestycji uwzględnia zwrot ZW w kosztach netto i ilości netto (70 - 30 = 40)
    rep = get_investment_material_report(session, inv1.id)
    assert rep["gross_issued_value"] == Decimal("780.00")
    assert rep["total_returned_value"] == Decimal("380.00")
    assert rep["grand_total_value"] == Decimal("400.00")
    assert len(rep["by_product"]) == 1
    assert rep["by_product"][0]["total_quantity"] == Decimal("40")

    # Próba zwrotu ponad pozostałe 40 mb musi zostać zablokowana
    zw_too_much = StockDocument(
        doc_number=generate_document_number(session, "ZW"),
        doc_type="ZW",
        doc_date=date.today(),
        parent_document=wz,
        destination_location=loc1,
    )
    session.add(zw_too_much)
    session.flush()
    session.add(
        StockDocumentItem(document=zw_too_much, product=prod, quantity=Decimal("45"))
    )
    session.flush()
    with pytest.raises(InventoryError, match="maksymalny możliwy zwrot"):
        confirm_document(session, zw_too_much)
    session.delete(zw_too_much)
    session.flush()

    # Nie można anulować WZ dopóki istnieje zatwierdzony ZW do tej WZ
    with pytest.raises(InventoryError, match="zwroty z produkcji"):
        cancel_document(session, wz)

    # Storno ZW cofa zwrot ze stanów i przywraca pełny koszt inwestycji
    cancel_document(session, zw)
    session.refresh(sl1)
    session.refresh(inv1)
    assert sl1.quantity == Decimal("80")
    assert sl1.stock_value == Decimal("1120.00")
    assert inv1.total_material_value == Decimal("780.00")

    # Po storno ZW można już anulować WZ
    cancel_document(session, wz)
    session.refresh(sl1)
    assert sl1.quantity == Decimal("150")
    assert sl1.stock_value == Decimal("1900.00")


def test_readonly_role_permissions(app, session):
    """Weryfikuje, że rola TylkoOdczyt pozwala na podgląd/raporty/PDF i blokuje zapisy oraz Security."""
    from app.init_db import sync_readonly_role

    seed_demo_data(session)
    ab = app.extensions["warehouse_ab"]
    ro_role = sync_readonly_role(ab)
    ab.sm.add_user(
        username="podglad",
        first_name="Jan",
        last_name="Podgląd",
        email="podglad@test.local",
        role=ro_role,
        password="podglad",
    )

    ro_client = app.test_client()
    login_resp = ro_client.post(
        "/login/",
        data={"username": "podglad", "password": "podglad"},
        follow_redirects=True,
    )
    assert login_resp.status_code == 200

    # Podgląd, raporty, wykresy, PDF są dostępne
    doc = session.query(StockDocument).filter(StockDocument.status == "CONFIRMED").first()
    st = session.query(Stocktake).first()
    allowed_urls = [
        "/",
        "/productmodelview/list/",
        "/pz/list/",
        "/wz/list/",
        "/zw/list/",
        "/investment-report/",
        "/low-stock-alerts/",
        "/stockvaluebylocationchartview/chart/",
        f"/pdf/document/{doc.id}",
        f"/stocktake-report/{st.id}",
    ]
    for url in allowed_urls:
        r = ro_client.get(url)
        assert r.status_code == 200, f"TylkoOdczyt nie uzyskał 200 dla {url} (otrzymał {r.status_code})"

    # Formularze dodawania i panel Security są zablokowane (brak 200 z formularzem)
    blocked_urls = [
        "/pz/add",
        "/wz/add",
        "/zw/add",
        "/productmodelview/add",
        "/users/list/",
    ]
    for url in blocked_urls:
        r = ro_client.get(url, follow_redirects=False)
        assert r.status_code in (302, 403), f"TylkoOdczyt uzyskał nieoczekiwany kod {r.status_code} dla {url}"

    # Zapis ilości w arkuszu remanentu (POST) musi zwrócić 403
    r_post = ro_client.post(f"/stocktake-report/{st.id}", data={"action": "save"})
    assert r_post.status_code == 403

    # Zablokowane przyciski na Dashboardzie (PZ, WZ, ZW) są przyciemnione z kłódką i nie przekierowują
    dash_html = ro_client.get("/").data.decode("utf-8")
    assert 'data-locked-label="Nowe wydanie (WZ)"' in dash_html
    assert 'data-locked-label="Nowe przyjęcie (PZ)"' in dash_html
    assert 'data-locked-label="Zwrot z produkcji (ZW)"' in dash_html
    assert "mp-locked-item" in dash_html
    assert "fa-lock" in dash_html
    assert 'href="/wz/add"' not in dash_html
    # Zakładka Security w menu górnym jest widoczna jako zablokowana (kłódka + brak linku)
    assert "mp-locked-nav-item" in dash_html

    # W otwartym remanencie przyciski edycji też są przyciemnione z kłódką
    st_html = ro_client.get(f"/stocktake-report/{st.id}").data.decode("utf-8")
    assert 'data-locked-label="Zatwierdzenie i zamknięcie remanentu"' in st_html

    # Wyloguj podglad przed sprawdzeniem widoku niezalogowanego i innych kont (wspólny app_context testu)
    ro_client.get("/logout/", follow_redirects=True)

    # Na stronie logowania (niezalogowany użytkownik) zablokowane menu nie jest wyświetlane
    anon_html = app.test_client().get("/login/").data.decode("utf-8")
    assert "mp-locked-nav-item" not in anon_html

    # Administrator nie widzi żadnych zablokowanych zakładek na Dashboardzie
    admin_client = app.test_client()
    admin_client.post("/login/", data={"username": "admin", "password": "admin"}, follow_redirects=True)
    admin_dash = admin_client.get("/").data.decode("utf-8")
    assert "mp-locked-item" not in admin_dash
    admin_client.get("/logout/", follow_redirects=True)

    # Rola częściowa (bez dostępu do podzakładki 'Wydania (WZ)' w menu 'Operacje') widzi ją z kłódką
    partial_role = ab.sm.add_role("BezWZ")
    partial_role.permissions = [
        pv for pv in ro_role.permissions
        if not (pv.view_menu and pv.view_menu.name == "Wydania (WZ)")
    ]
    ab.session.commit()
    ab.sm.add_user(
        username="bezwz",
        first_name="Bez",
        last_name="WZ",
        email="bezwz@test.local",
        role=partial_role,
        password="bezwz",
    )
    bezwz_client = app.test_client()
    bezwz_client.post("/login/", data={"username": "bezwz", "password": "bezwz"}, follow_redirects=True)
    bezwz_html = bezwz_client.get("/").data.decode("utf-8")
    assert "mp-locked-dropdown-item" in bezwz_html
    assert 'data-locked-label="Wydania (WZ)"' in bezwz_html


def test_no_n_plus_one_on_product_list(app, auth_client, session):
    """Weryfikuje brak problemu N+1 przy renderowaniu listy produktów z wieloma stanami i rezerwacjami."""
    from sqlalchemy import event

    cat = Category(code="BULK", name="Kategoria testowa")
    loc = Location(code="Z-01-01", zone="Strefa Z", rack="Regał Z1", shelf="Półka 1")
    inv = Investment(code="INV-N1", name="Inwestycja N+1", status="IN_PROGRESS")
    session.add_all([cat, loc, inv])
    session.flush()

    for i in range(25):
        p = Product(
            sku=f"SKU-BULK-{i:03d}",
            name=f"Produkt testowy {i}",
            category=cat,
            unit="szt.",
            min_stock_level=Decimal("5"),
        )
        session.add(p)
        session.flush()
        session.add(
            StockLevel(
                product_id=p.id,
                location_id=loc.id,
                quantity=Decimal("10"),
                stock_value=Decimal("100.00"),
            )
        )
        session.add(
            MaterialReservation(
                investment_id=inv.id,
                product_id=p.id,
                location_id=loc.id,
                quantity=Decimal("2"),
                status="ACTIVE",
            )
        )
    session.commit()

    db = app.extensions["warehouse_db"]
    domain_queries: list[str] = []

    def _count_domain_queries(conn, cursor, statement, parameters, context, executemany):
        # Pomijamy stałe zapytania uprawnień menu Flask-AppBuilder (tabele ab_*)
        if "ab_" not in statement:
            domain_queries.append(statement)

    event.listen(db.engine, "before_cursor_execute", _count_domain_queries)
    try:
        resp = auth_client.get("/productmodelview/list/")
    finally:
        event.remove(db.engine, "before_cursor_execute", _count_domain_queries)

    assert resp.status_code == 200
    # Dzięki lazy="selectin"/"joined" liczba zapytań domenowych jest stała O(1) niezależnie od N=25 produktów
    assert len(domain_queries) <= 12, (
        f"Wykryto zbyt wiele zapytań domenowych SQL ({len(domain_queries)}) – możliwy problem N+1!"
    )
