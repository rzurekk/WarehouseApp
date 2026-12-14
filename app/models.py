from datetime import date, datetime
from decimal import Decimal
from markupsafe import Markup
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import relationship
from flask_appbuilder import Model


# ---------------------------------------------------------------------------
# Stałe i słowniki statusów / typów
# ---------------------------------------------------------------------------

DOCUMENT_TYPES = {
    "PZ": "PZ – Przyjęcie zewnętrzne",
    "WZ": "WZ – Wydanie zewnętrzne",
    "ZW": "ZW – Zwrot z produkcji",
}

DOCUMENT_STATUSES = {
    "DRAFT": "Szkic",
    "CONFIRMED": "Zatwierdzony",
    "CANCELLED": "Anulowany",
}

INVESTMENT_STATUSES = {
    "PLANNED": "Planowana",
    "IN_PROGRESS": "W realizacji",
    "ON_HOLD": "Wstrzymana",
    "COMPLETED": "Zakończona",
}

RESERVATION_STATUSES = {
    "ACTIVE": "Aktywna",
    "FULFILLED": "Zrealizowana (wydana na WZ)",
    "CANCELLED": "Zwolniona / Anulowana",
}

MOVEMENT_TYPES = {
    "PZ": "PZ – Przyjęcie",
    "WZ": "WZ – Wydanie",
    "ZW": "ZW – Zwrot z produkcji",
    "STOCKTAKE_ADJ": "REM – Korekta remanentowa",
    "REVERSAL": "STORNO – Anulowanie dokumentu",
}

STOCKTAKE_STATUSES = {
    "OPEN": "Otwarty (w trakcie spisu)",
    "CLOSED": "Zamknięty (rozliczony)",
    "CANCELLED": "Anulowany",
}

UNITS_OF_MEASURE = [
    ("szt.", "szt. (sztuka)"),
    ("mb", "mb (metr bieżący)"),
    ("m2", "m2 (metr kwadratowy)"),
    ("m3", "m3 (metr sześcienny)"),
    ("kg", "kg (kilogram)"),
    ("g", "g (gram)"),
    ("l", "l (litr)"),
    ("op.", "op. (opakowanie)"),
    ("kpl.", "kpl. (komplet)"),
    ("rol.", "rol. (rolka)"),
]


def fmt_qty(value) -> str:
    """Formatuje ilość bez zbędnych zer po przecinku."""
    if value is None:
        return "—"
    dec = Decimal(str(value)).normalize()
    text = format(dec, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def fmt_pln(value) -> str:
    """Formatuje kwotę w PLN po polsku."""
    if value is None:
        return "0,00 zł"
    dec = Decimal(str(value)).quantize(Decimal("0.01"))
    formatted = f"{dec:,.2f}".replace(",", " ").replace(".", ",")
    return f"{formatted} zł"


# ---------------------------------------------------------------------------
# Katalog produktów i lokalizacje (1 magazyn: strefy / regały / półki)
# ---------------------------------------------------------------------------


class Category(Model):
    __tablename__ = "categories"

    id = Column(Integer, primary_key=True)
    code = Column(String(20), unique=True, nullable=False, index=True)
    name = Column(String(100), unique=True, nullable=False)
    description = Column(Text, nullable=True)

    products = relationship("Product", back_populates="category")

    def __repr__(self) -> str:
        return f"{self.code} – {self.name}"

    def __lt__(self, other) -> bool:
        return repr(self) < repr(other)


class Location(Model):
    """Lokalizacja w magazynie (np. regał, półka, strefa)."""

    __tablename__ = "locations"

    id = Column(Integer, primary_key=True)
    code = Column(String(50), unique=True, nullable=False, index=True)
    zone = Column(String(60), nullable=True, index=True)
    rack = Column(String(40), nullable=True, index=True)
    shelf = Column(String(40), nullable=True)
    description = Column(String(255), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)

    stock_levels = relationship(
        "StockLevel", back_populates="location", lazy="selectin"
    )
    reservations = relationship("MaterialReservation", back_populates="location")
    lots = relationship("StockLot", back_populates="location")

    @property
    def full_code(self) -> str:
        parts = [p for p in (self.rack, self.shelf) if p]
        if parts:
            return f"{self.code} ({' / '.join(parts)})"
        return self.code

    @property
    def total_stock_value(self) -> Decimal:
        total = sum(
            (Decimal(sl.stock_value or 0) for sl in self.stock_levels),
            Decimal("0.00"),
        )
        return total.quantize(Decimal("0.01"))

    @property
    def total_stock_value_fmt(self) -> str:
        return fmt_pln(self.total_stock_value)

    @property
    def products_count(self) -> int:
        return sum(1 for sl in self.stock_levels if Decimal(sl.quantity or 0) > 0)

    def __repr__(self) -> str:
        return self.full_code

    def __lt__(self, other) -> bool:
        return repr(self) < repr(other)


class Product(Model):
    """
    Produkt katalogowy – bez ręcznie wpisywanej ceny.
    Wartość i średnia cena netto wynikają wyłącznie z zatwierdzonych dokumentów (PZ / WZ / MM / remanent).
    """

    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("min_stock_level >= 0", name="ck_product_min_stock_non_neg"),
    )

    id = Column(Integer, primary_key=True)
    sku = Column(String(64), unique=True, nullable=False, index=True)
    barcode = Column(String(64), unique=True, nullable=True, index=True)
    name = Column(String(200), nullable=False, index=True)
    description = Column(Text, nullable=True)
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=False)
    unit = Column(String(20), nullable=False, default="szt.")
    min_stock_level = Column(Numeric(12, 3), nullable=False, default=Decimal("0.000"))
    # Ostatnia cena zakupu netto zapisywana automatycznie z dokumentu PZ (tylko odczyt)
    last_purchase_price = Column(Numeric(12, 2), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    category = relationship("Category", back_populates="products", lazy="joined")
    stock_levels = relationship(
        "StockLevel", back_populates="product", lazy="selectin"
    )
    document_items = relationship("StockDocumentItem", back_populates="product")
    movements = relationship("StockMovement", back_populates="product")
    reservations = relationship(
        "MaterialReservation", back_populates="product", lazy="selectin"
    )
    lots = relationship("StockLot", back_populates="product")

    @property
    def total_stock(self) -> Decimal:
        return sum(
            (Decimal(sl.quantity or 0) for sl in self.stock_levels), Decimal("0")
        )

    @property
    def total_reserved(self) -> Decimal:
        return sum(
            (
                Decimal(r.quantity or 0)
                for r in self.reservations
                if r.status == "ACTIVE"
            ),
            Decimal("0"),
        )

    @property
    def total_available(self) -> Decimal:
        return max(Decimal("0"), self.total_stock - self.total_reserved)

    @property
    def total_value(self) -> Decimal:
        total = sum(
            (Decimal(sl.stock_value or 0) for sl in self.stock_levels),
            Decimal("0.00"),
        )
        return total.quantize(Decimal("0.01"))

    @property
    def average_unit_price(self) -> Decimal:
        """Średnia ważona cena jednostkowa netto na podstawie bieżącej wartości i ilości z dokumentów."""
        qty = self.total_stock
        if qty > 0:
            return (self.total_value / qty).quantize(Decimal("0.01"))
        if self.last_purchase_price is not None:
            return Decimal(self.last_purchase_price).quantize(Decimal("0.01"))
        return Decimal("0.00")

    @property
    def average_unit_price_fmt(self) -> str:
        if self.total_stock <= 0 and self.last_purchase_price is None:
            return "—"
        return fmt_pln(self.average_unit_price)

    @property
    def last_purchase_price_fmt(self) -> str:
        if self.last_purchase_price is None:
            return "—"
        return fmt_pln(self.last_purchase_price)

    @property
    def total_stock_fmt(self) -> str:
        return f"{fmt_qty(self.total_stock)} {self.unit}"

    @property
    def total_reserved_fmt(self) -> str:
        res = self.total_reserved
        if res > 0:
            return Markup(
                f'<span class="text-warning"><strong>{fmt_qty(res)} {self.unit}</strong></span>'
            )
        return f"0 {self.unit}"

    @property
    def total_available_fmt(self) -> str:
        return f"{fmt_qty(self.total_available)} {self.unit}"

    @property
    def total_value_fmt(self) -> str:
        return fmt_pln(self.total_value)

    @property
    def min_stock_fmt(self) -> str:
        return f"{fmt_qty(self.min_stock_level)} {self.unit}"

    @property
    def is_low_stock(self) -> bool:
        min_lvl = Decimal(self.min_stock_level or 0)
        return min_lvl > 0 and self.total_stock < min_lvl

    @property
    def stock_status_badge(self) -> Markup:
        stock = self.total_stock
        min_lvl = Decimal(self.min_stock_level or 0)
        if stock <= 0:
            return Markup('<span class="label label-danger">BRAK STANU</span>')
        if min_lvl > 0 and stock < min_lvl:
            return Markup('<span class="label label-warning">NISKI STAN</span>')
        return Markup('<span class="label label-success">OK</span>')

    @property
    def barcode_link(self) -> Markup:
        code = self.barcode or self.sku
        return Markup(
            f'<a href="/barcode/product/{self.id}" class="btn btn-xs btn-default" '
            f'title="Podgląd i wydruk kodu kreskowego">'
            f'<i class="fa fa-barcode"></i> {code}</a>'
        )

    def __repr__(self) -> str:
        return f"[{self.sku}] {self.name}"

    def __lt__(self, other) -> bool:
        return repr(self) < repr(other)


# ---------------------------------------------------------------------------
# Stany magazynowe per lokalizacja (wartość księgowa wyłącznie z dokumentów)
# ---------------------------------------------------------------------------


class StockLevel(Model):
    __tablename__ = "stock_levels"
    __table_args__ = (
        UniqueConstraint("product_id", "location_id", name="uq_stock_product_location"),
        CheckConstraint("quantity >= 0", name="ck_stock_level_quantity_non_neg"),
        CheckConstraint("stock_value >= 0", name="ck_stock_level_value_non_neg"),
    )

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    location_id = Column(Integer, ForeignKey("locations.id"), nullable=False, index=True)
    quantity = Column(Numeric(12, 3), nullable=False, default=Decimal("0.000"))
    stock_value = Column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    updated_at = Column(
        DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    product = relationship("Product", back_populates="stock_levels", lazy="joined")
    location = relationship("Location", back_populates="stock_levels", lazy="joined")

    @property
    def product_sku(self) -> str:
        return self.product.sku if self.product else ""

    @property
    def location_rack_shelf(self) -> str:
        if not self.location:
            return ""
        parts = [
            p for p in (self.location.zone, self.location.rack, self.location.shelf) if p
        ]
        return " / ".join(parts)

    @property
    def reserved_quantity(self) -> Decimal:
        if not self.product:
            return Decimal("0")
        return sum(
            (
                Decimal(r.quantity or 0)
                for r in self.product.reservations
                if r.status == "ACTIVE" and r.location_id == self.location_id
            ),
            Decimal("0"),
        )

    @property
    def available_quantity(self) -> Decimal:
        return max(Decimal("0"), Decimal(self.quantity or 0) - self.reserved_quantity)

    @property
    def average_unit_price(self) -> Decimal:
        """Średnia ważona cena jednostkowa netto na tej lokalizacji (wartość / ilość)."""
        qty = Decimal(self.quantity or 0)
        if qty > 0:
            return (Decimal(self.stock_value or 0) / qty).quantize(Decimal("0.01"))
        if self.product and self.product.last_purchase_price is not None:
            return Decimal(self.product.last_purchase_price).quantize(Decimal("0.01"))
        return Decimal("0.00")

    @property
    def average_unit_price_fmt(self) -> str:
        if Decimal(self.quantity or 0) <= 0:
            return "—"
        return fmt_pln(self.average_unit_price)

    @property
    def quantity_fmt(self) -> str:
        unit = self.product.unit if self.product else ""
        return f"{fmt_qty(self.quantity)} {unit}".strip()

    @property
    def reserved_quantity_fmt(self) -> str:
        unit = self.product.unit if self.product else ""
        res = self.reserved_quantity
        if res > 0:
            return Markup(
                f'<span class="text-warning"><strong>{fmt_qty(res)} {unit}</strong></span>'
            )
        return f"0 {unit}".strip()

    @property
    def available_quantity_fmt(self) -> str:
        unit = self.product.unit if self.product else ""
        return f"{fmt_qty(self.available_quantity)} {unit}".strip()

    @property
    def computed_value(self) -> Decimal:
        return Decimal(self.stock_value or 0).quantize(Decimal("0.01"))

    @property
    def stock_value_fmt(self) -> str:
        return fmt_pln(self.computed_value)

    def __repr__(self) -> str:
        return f"{self.product} @ {self.location}: {fmt_qty(self.quantity)}"


# ---------------------------------------------------------------------------
# Inwestycje (Projekty z wydaniami WZ oraz rezerwacjami materiałów)
# ---------------------------------------------------------------------------


class Investment(Model):
    __tablename__ = "investments"

    id = Column(Integer, primary_key=True)
    code = Column(String(50), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False, index=True)
    client_name = Column(String(200), nullable=True)
    description = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="IN_PROGRESS", index=True)
    budget = Column(Numeric(14, 2), nullable=True, default=Decimal("0.00"))
    start_date = Column(Date, nullable=True, default=date.today)
    end_date = Column(Date, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    documents = relationship(
        "StockDocument", back_populates="investment", lazy="selectin"
    )
    movements = relationship("StockMovement", back_populates="investment")
    reservations = relationship(
        "MaterialReservation", back_populates="investment", lazy="selectin"
    )

    @property
    def status_label(self) -> str:
        return INVESTMENT_STATUSES.get(self.status, self.status)

    @property
    def status_badge(self) -> Markup:
        styles = {
            "PLANNED": "info",
            "IN_PROGRESS": "primary",
            "ON_HOLD": "warning",
            "COMPLETED": "success",
        }
        css = styles.get(self.status, "default")
        return Markup(f'<span class="label label-{css}">{self.status_label}</span>')

    @property
    def confirmed_documents(self):
        return [
            d
            for d in self.documents
            if d.doc_type == "WZ" and d.status == "CONFIRMED"
        ]

    @property
    def confirmed_returns(self):
        return [
            d
            for d in self.documents
            if d.doc_type == "ZW" and d.status == "CONFIRMED"
        ]

    @property
    def active_reservations(self):
        return [r for r in self.reservations if r.status == "ACTIVE"]

    @property
    def total_issued_value(self) -> Decimal:
        total = sum(
            (Decimal(d.total_value or 0) for d in self.confirmed_documents),
            Decimal("0.00"),
        )
        return total.quantize(Decimal("0.01"))

    @property
    def total_returned_value(self) -> Decimal:
        total = sum(
            (Decimal(d.total_value or 0) for d in self.confirmed_returns),
            Decimal("0.00"),
        )
        return total.quantize(Decimal("0.01"))

    @property
    def total_material_value(self) -> Decimal:
        """Koszt netto materiałów na inwestycji: wydania WZ minus zwroty ZW."""
        return max(
            Decimal("0.00"),
            (self.total_issued_value - self.total_returned_value).quantize(
                Decimal("0.01")
            ),
        )

    @property
    def total_reserved_value(self) -> Decimal:
        total = sum(
            (r.estimated_value for r in self.active_reservations),
            Decimal("0.00"),
        )
        return total.quantize(Decimal("0.01"))

    @property
    def total_material_value_fmt(self) -> str:
        return fmt_pln(self.total_material_value)

    @property
    def total_reserved_value_fmt(self) -> str:
        val = self.total_reserved_value
        if val > 0:
            return Markup(f'<span class="text-warning"><strong>{fmt_pln(val)}</strong></span>')
        return fmt_pln(val)

    @property
    def budget_fmt(self) -> str:
        return fmt_pln(self.budget or Decimal("0.00"))

    @property
    def remaining_budget(self) -> Decimal:
        if not self.budget:
            return Decimal("0.00")
        return (Decimal(self.budget) - self.total_material_value).quantize(
            Decimal("0.01")
        )

    @property
    def remaining_budget_fmt(self) -> str:
        if not self.budget:
            return "Brak budżetu"
        val = self.remaining_budget
        color = "text-danger" if val < 0 else "text-success"
        return Markup(f'<span class="{color}"><strong>{fmt_pln(val)}</strong></span>')

    @property
    def budget_usage_pct(self) -> str:
        if not self.budget or Decimal(self.budget) <= 0:
            return "—"
        pct = (self.total_material_value / Decimal(self.budget)) * Decimal("100")
        return f"{pct:.1f}%"

    @property
    def report_link(self) -> Markup:
        return Markup(
            f'<a href="/investment-report/?investment_id={self.id}" '
            f'class="btn btn-xs btn-primary">'
            f'<i class="fa fa-calculator"></i> Zestawienie materiałów</a>'
        )

    def __repr__(self) -> str:
        return f"{self.code} – {self.name}"

    def __lt__(self, other) -> bool:
        return repr(self) < repr(other)


# ---------------------------------------------------------------------------
# Rezerwacje materiałów pod inwestycje (wycena wg śr. ważonej w lokalizacji)
# ---------------------------------------------------------------------------


class MaterialReservation(Model):
    __tablename__ = "material_reservations"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_reservation_quantity_positive"),
    )

    id = Column(Integer, primary_key=True)
    investment_id = Column(
        Integer, ForeignKey("investments.id"), nullable=False, index=True
    )
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    location_id = Column(
        Integer, ForeignKey("locations.id"), nullable=False, index=True
    )
    quantity = Column(Numeric(12, 3), nullable=False)
    status = Column(String(20), nullable=False, default="ACTIVE", index=True)
    reserved_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    expires_at = Column(Date, nullable=True)
    fulfilled_document_id = Column(
        Integer, ForeignKey("stock_documents.id"), nullable=True
    )
    notes = Column(String(255), nullable=True)

    investment = relationship(
        "Investment", back_populates="reservations", lazy="joined"
    )
    product = relationship("Product", back_populates="reservations", lazy="joined")
    location = relationship("Location", back_populates="reservations", lazy="joined")
    fulfilled_document = relationship("StockDocument")

    @property
    def status_label(self) -> str:
        return RESERVATION_STATUSES.get(self.status, self.status)

    @property
    def status_badge(self) -> Markup:
        styles = {
            "ACTIVE": "warning",
            "FULFILLED": "success",
            "CANCELLED": "default",
        }
        css = styles.get(self.status, "default")
        return Markup(f'<span class="label label-{css}">{self.status_label}</span>')

    @property
    def quantity_fmt(self) -> str:
        unit = self.product.unit if self.product else ""
        return f"{fmt_qty(self.quantity)} {unit}".strip()

    @property
    def estimated_unit_price(self) -> Decimal:
        """Cena jednostkowa z bieżącej średniej ważonej w lokalizacji (lub globalnej z dokumentów)."""
        if self.product:
            for sl in self.product.stock_levels:
                if sl.location_id == self.location_id and Decimal(sl.quantity or 0) > 0:
                    return sl.average_unit_price
            return self.product.average_unit_price
        return Decimal("0.00")

    @property
    def estimated_value(self) -> Decimal:
        return (Decimal(self.quantity or 0) * self.estimated_unit_price).quantize(
            Decimal("0.01")
        )

    @property
    def estimated_value_fmt(self) -> str:
        return fmt_pln(self.estimated_value)

    def __repr__(self) -> str:
        return f"REZ: {self.product} ({fmt_qty(self.quantity)}) → {self.investment}"


# ---------------------------------------------------------------------------
# Dokumenty magazynowe (PZ, WZ, MM)
# ---------------------------------------------------------------------------


class StockDocument(Model):
    __tablename__ = "stock_documents"

    id = Column(Integer, primary_key=True)
    doc_number = Column(String(50), unique=True, nullable=False, index=True)
    doc_type = Column(String(20), nullable=False, index=True)
    status = Column(String(20), nullable=False, default="DRAFT", index=True)
    doc_date = Column(Date, nullable=False, default=date.today, index=True)

    supplier_name = Column(String(200), nullable=True, index=True)
    supplier_tax_id = Column(String(30), nullable=True)
    external_doc_ref = Column(String(100), nullable=True)

    # Powiązanie ZW ze źródłowym dokumentem WZ
    parent_document_id = Column(
        Integer, ForeignKey("stock_documents.id"), nullable=True, index=True
    )
    investment_id = Column(
        Integer, ForeignKey("investments.id"), nullable=True, index=True
    )
    # Pola dokumentu wydania (WZ): przeznaczenie, automatyczny wydający oraz osoba przyjmująca
    purpose = Column(String(255), nullable=True)
    issued_by = Column(String(150), nullable=True)
    received_by = Column(String(150), nullable=True)

    source_location_id = Column(Integer, ForeignKey("locations.id"), nullable=True)
    destination_location_id = Column(Integer, ForeignKey("locations.id"), nullable=True)
    total_value = Column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    notes = Column(Text, nullable=True)
    confirmed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    parent_document = relationship(
        "StockDocument",
        remote_side=[id],
        foreign_keys=[parent_document_id],
        backref="return_documents",
        lazy="joined",
        join_depth=1,
    )
    investment = relationship("Investment", back_populates="documents", lazy="joined")
    source_location = relationship(
        "Location", foreign_keys=[source_location_id], lazy="joined"
    )
    destination_location = relationship(
        "Location", foreign_keys=[destination_location_id], lazy="joined"
    )
    items = relationship(
        "StockDocumentItem",
        back_populates="document",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    movements = relationship("StockMovement", back_populates="document")
    created_lots = relationship(
        "StockLot", foreign_keys="StockLot.pz_document_id", back_populates="pz_document"
    )
    fifo_allocations = relationship(
        "FifoAllocation",
        foreign_keys="FifoAllocation.wz_document_id",
        back_populates="wz_document",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    @property
    def doc_type_label(self) -> str:
        return DOCUMENT_TYPES.get(self.doc_type, self.doc_type)

    @property
    def doc_type_badge(self) -> Markup:
        styles = {
            "PZ": "success",
            "WZ": "danger",
            "ZW": "info",
        }
        css = styles.get(self.doc_type, "default")
        extra = (
            " (Inwestycja)"
            if self.doc_type in ("WZ", "ZW") and self.investment_id
            else ""
        )
        return Markup(
            f'<span class="label label-{css}">{self.doc_type_label}{extra}</span>'
        )

    @property
    def status_label(self) -> str:
        return DOCUMENT_STATUSES.get(self.status, self.status)

    @property
    def status_badge(self) -> Markup:
        styles = {
            "DRAFT": "warning",
            "CONFIRMED": "success",
            "CANCELLED": "default",
        }
        css = styles.get(self.status, "default")
        return Markup(f'<span class="label label-{css}">{self.status_label}</span>')

    @property
    def supplier_summary(self) -> str:
        if not self.supplier_name:
            return "—"
        if self.supplier_tax_id:
            return f"{self.supplier_name} (NIP: {self.supplier_tax_id})"
        return self.supplier_name

    @property
    def computed_total_value(self) -> Decimal:
        total = sum(
            (Decimal(item.total_value or 0) for item in self.items), Decimal("0.00")
        )
        return total.quantize(Decimal("0.01"))

    @property
    def total_value_fmt(self) -> str:
        val = (
            self.total_value
            if self.status == "CONFIRMED"
            else self.computed_total_value
        )
        return fmt_pln(val)

    @property
    def items_count(self) -> int:
        return len(self.items)

    @property
    def pz_links_summary(self) -> str:
        """Lista unikalnych dokumentów PZ powiązanych z tym wydaniem/przesunięciem (FIFO)."""
        if not self.fifo_allocations:
            return "—"
        seen: list[str] = []
        for alloc in self.fifo_allocations:
            ref = alloc.pz_reference
            if ref not in seen:
                seen.append(ref)
        return ", ".join(seen)

    @property
    def pdf_link(self) -> Markup:
        return Markup(
            f'<a href="/pdf/document/{self.id}" target="_blank" '
            f'class="btn btn-xs btn-danger" title="Podgląd / wydruk dokumentu PDF">'
            f'<i class="fa fa-file-pdf-o"></i> PDF</a>'
        )

    def __repr__(self) -> str:
        return f"{self.doc_number} ({self.status_label})"


class StockDocumentItem(Model):
    __tablename__ = "stock_document_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_doc_item_quantity_positive"),
    )

    id = Column(Integer, primary_key=True)
    document_id = Column(
        Integer,
        ForeignKey("stock_documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    quantity = Column(Numeric(12, 3), nullable=False)
    unit_price = Column(Numeric(12, 2), nullable=True)
    total_value = Column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    source_location_id = Column(Integer, ForeignKey("locations.id"), nullable=True)
    destination_location_id = Column(Integer, ForeignKey("locations.id"), nullable=True)
    notes = Column(String(255), nullable=True)

    document = relationship("StockDocument", back_populates="items")
    product = relationship("Product", back_populates="document_items")
    source_location = relationship("Location", foreign_keys=[source_location_id])
    destination_location = relationship(
        "Location", foreign_keys=[destination_location_id]
    )
    fifo_allocations = relationship(
        "FifoAllocation",
        foreign_keys="FifoAllocation.wz_item_id",
        back_populates="wz_item",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    @property
    def pz_sources_summary(self) -> str:
        """Zwraca czytelne zestawienie źródeł PZ (FIFO) zużytych przez tę pozycję WZ/MM."""
        if not self.fifo_allocations:
            return "—"
        parts = []
        for alloc in self.fifo_allocations:
            pz_ref = (
                alloc.pz_document.doc_number
                if alloc.pz_document
                else "Korekta remanentowa"
            )
            parts.append(
                f"{pz_ref}: {fmt_qty(alloc.quantity)} × {fmt_pln(alloc.unit_price)}"
            )
        return "; ".join(parts)

    @property
    def effective_source_location(self):
        return self.source_location or (
            self.document.source_location if self.document else None
        )

    @property
    def effective_destination_location(self):
        return self.destination_location or (
            self.document.destination_location if self.document else None
        )

    @property
    def quantity_fmt(self) -> str:
        unit = self.product.unit if self.product else ""
        return f"{fmt_qty(self.quantity)} {unit}".strip()

    @property
    def unit_price_fmt(self) -> str:
        if self.unit_price is None:
            return "Wyliczy przy zatwierdzeniu"
        return fmt_pln(self.unit_price)

    @property
    def total_value_fmt(self) -> str:
        if self.unit_price is None and self.document and self.document.status == "DRAFT":
            return "Wyliczy przy zatwierdzeniu"
        return fmt_pln(self.total_value or Decimal("0.00"))

    def __repr__(self) -> str:
        return f"{self.product} × {fmt_qty(self.quantity)}"


# ---------------------------------------------------------------------------
# Partie magazynowe FIFO (powiązane z PZ) i alokacje rozchodów (PZ → WZ / MM)
# ---------------------------------------------------------------------------


class StockLot(Model):
    """Warstwa / partia magazynowa FIFO pochodząca z dokumentu PZ (lub nadwyżki remanentowej)."""

    __tablename__ = "stock_lots"
    __table_args__ = (
        CheckConstraint("initial_quantity > 0", name="ck_lot_initial_qty_pos"),
        CheckConstraint("remaining_quantity >= 0", name="ck_lot_remaining_qty_non_neg"),
        CheckConstraint("unit_price >= 0", name="ck_lot_unit_price_non_neg"),
    )

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    location_id = Column(
        Integer, ForeignKey("locations.id"), nullable=False, index=True
    )
    pz_document_id = Column(
        Integer, ForeignKey("stock_documents.id"), nullable=True, index=True
    )
    pz_item_id = Column(
        Integer, ForeignKey("stock_document_items.id"), nullable=True
    )
    received_date = Column(Date, nullable=False, default=date.today, index=True)
    unit_price = Column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    initial_quantity = Column(Numeric(12, 3), nullable=False)
    remaining_quantity = Column(Numeric(12, 3), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    product = relationship("Product", back_populates="lots", lazy="joined")
    location = relationship("Location", back_populates="lots", lazy="joined")
    pz_document = relationship(
        "StockDocument",
        foreign_keys=[pz_document_id],
        back_populates="created_lots",
        lazy="joined",
    )
    pz_item = relationship("StockDocumentItem", foreign_keys=[pz_item_id])

    @property
    def pz_reference(self) -> str:
        return self.pz_document.doc_number if self.pz_document else "Korekta remanentowa"

    @property
    def remaining_value(self) -> Decimal:
        return (
            Decimal(self.remaining_quantity or 0) * Decimal(self.unit_price or 0)
        ).quantize(Decimal("0.01"))

    @property
    def remaining_value_fmt(self) -> str:
        return fmt_pln(self.remaining_value)

    @property
    def initial_quantity_fmt(self) -> str:
        unit = self.product.unit if self.product else ""
        return f"{fmt_qty(self.initial_quantity)} {unit}".strip()

    @property
    def remaining_quantity_fmt(self) -> str:
        unit = self.product.unit if self.product else ""
        return f"{fmt_qty(self.remaining_quantity)} {unit}".strip()

    @property
    def unit_price_fmt(self) -> str:
        return fmt_pln(self.unit_price)

    @property
    def status_badge(self) -> Markup:
        rem = Decimal(self.remaining_quantity or 0)
        if rem <= 0:
            return Markup('<span class="label label-default">WYCZERPANA</span>')
        if rem < Decimal(self.initial_quantity or 0):
            return Markup('<span class="label label-info">CZĘŚCIOWO WYDANA</span>')
        return Markup('<span class="label label-success">DOSTĘPNA</span>')

    def __repr__(self) -> str:
        return f"{self.pz_reference} | {self.product} ({fmt_qty(self.remaining_quantity)} @ {fmt_pln(self.unit_price)})"


class FifoAllocation(Model):
    """Ścisłe powiązanie pozycji rozchodowej (WZ / MM) z konkretną partią i dokumentem PZ (FIFO)."""

    __tablename__ = "fifo_allocations"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_fifo_alloc_qty_pos"),
    )

    id = Column(Integer, primary_key=True)
    wz_document_id = Column(
        Integer,
        ForeignKey("stock_documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    wz_item_id = Column(
        Integer,
        ForeignKey("stock_document_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    pz_document_id = Column(
        Integer, ForeignKey("stock_documents.id"), nullable=True, index=True
    )
    stock_lot_id = Column(
        Integer, ForeignKey("stock_lots.id"), nullable=False, index=True
    )
    target_lot_id = Column(
        Integer, ForeignKey("stock_lots.id"), nullable=True
    )
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    location_id = Column(
        Integer, ForeignKey("locations.id"), nullable=False, index=True
    )
    quantity = Column(Numeric(12, 3), nullable=False)
    unit_price = Column(Numeric(12, 2), nullable=False)
    total_value = Column(Numeric(14, 2), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    wz_document = relationship(
        "StockDocument",
        foreign_keys=[wz_document_id],
        back_populates="fifo_allocations",
    )
    wz_item = relationship(
        "StockDocumentItem",
        foreign_keys=[wz_item_id],
        back_populates="fifo_allocations",
    )
    pz_document = relationship("StockDocument", foreign_keys=[pz_document_id], lazy="joined")
    stock_lot = relationship("StockLot", foreign_keys=[stock_lot_id])
    target_lot = relationship("StockLot", foreign_keys=[target_lot_id])
    product = relationship("Product", lazy="joined")
    location = relationship("Location", lazy="joined")

    @property
    def pz_reference(self) -> str:
        return self.pz_document.doc_number if self.pz_document else "Korekta remanentowa"

    @property
    def quantity_fmt(self) -> str:
        unit = self.product.unit if self.product else ""
        return f"{fmt_qty(self.quantity)} {unit}".strip()

    @property
    def unit_price_fmt(self) -> str:
        return fmt_pln(self.unit_price)

    @property
    def total_value_fmt(self) -> str:
        return fmt_pln(self.total_value)

    def __repr__(self) -> str:
        return f"{self.pz_reference} → {self.wz_document}: {fmt_qty(self.quantity)} @ {fmt_pln(self.unit_price)}"


# ---------------------------------------------------------------------------
# Rejestr ruchów magazynowych (audyt / historia)
# ---------------------------------------------------------------------------


class StockMovement(Model):
    __tablename__ = "stock_movements"

    id = Column(Integer, primary_key=True)
    movement_date = Column(
        DateTime, nullable=False, default=datetime.utcnow, index=True
    )
    movement_type = Column(String(30), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    location_id = Column(
        Integer, ForeignKey("locations.id"), nullable=False, index=True
    )
    document_id = Column(
        Integer, ForeignKey("stock_documents.id"), nullable=True, index=True
    )
    investment_id = Column(
        Integer, ForeignKey("investments.id"), nullable=True, index=True
    )
    stocktake_id = Column(
        Integer, ForeignKey("stocktakes.id"), nullable=True, index=True
    )
    quantity_change = Column(Numeric(12, 3), nullable=False)
    quantity_after = Column(Numeric(12, 3), nullable=False)
    unit_price = Column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    total_value = Column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    reference = Column(String(100), nullable=True, index=True)
    notes = Column(String(255), nullable=True)

    product = relationship("Product", back_populates="movements", lazy="joined")
    location = relationship("Location", lazy="joined")
    document = relationship(
        "StockDocument", back_populates="movements", lazy="joined"
    )
    investment = relationship("Investment", back_populates="movements", lazy="joined")
    stocktake = relationship("Stocktake", back_populates="movements")

    @property
    def movement_type_label(self) -> str:
        base = MOVEMENT_TYPES.get(self.movement_type, self.movement_type)
        if self.movement_type == "WZ" and self.investment_id:
            return f"{base} (Inwestycja)"
        return base

    @property
    def quantity_change_badge(self) -> Markup:
        qty = Decimal(self.quantity_change or 0)
        unit = self.product.unit if self.product else ""
        if qty > 0:
            return Markup(
                f'<span class="text-success"><strong>+{fmt_qty(qty)} {unit}</strong></span>'
            )
        if qty < 0:
            return Markup(
                f'<span class="text-danger"><strong>{fmt_qty(qty)} {unit}</strong></span>'
            )
        return Markup(f"0 {unit}")

    @property
    def total_value_fmt(self) -> str:
        return fmt_pln(self.total_value)

    def __repr__(self) -> str:
        return f"{self.movement_type} {self.product} ({fmt_qty(self.quantity_change)})"


# ---------------------------------------------------------------------------
# Remanent / Inwentaryzacja
# ---------------------------------------------------------------------------


class Stocktake(Model):
    __tablename__ = "stocktakes"

    id = Column(Integer, primary_key=True)
    code = Column(String(50), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    zone_filter = Column(String(60), nullable=True)
    location_id = Column(Integer, ForeignKey("locations.id"), nullable=True)
    status = Column(String(20), nullable=False, default="OPEN", index=True)
    started_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    closed_at = Column(DateTime, nullable=True)
    notes = Column(Text, nullable=True)

    location = relationship("Location")
    items = relationship(
        "StocktakeItem", back_populates="stocktake", cascade="all, delete-orphan"
    )
    movements = relationship("StockMovement", back_populates="stocktake")

    @property
    def status_label(self) -> str:
        return STOCKTAKE_STATUSES.get(self.status, self.status)

    @property
    def status_badge(self) -> Markup:
        styles = {"OPEN": "warning", "CLOSED": "success", "CANCELLED": "default"}
        css = styles.get(self.status, "default")
        return Markup(f'<span class="label label-{css}">{self.status_label}</span>')

    @property
    def scope_label(self) -> str:
        if self.location:
            return f"Lokalizacja: {self.location.full_code}"
        if self.zone_filter:
            return f"Strefa: {self.zone_filter}"
        return "Cały magazyn (wszystkie lokalizacje)"

    @property
    def items_count(self) -> int:
        return len(self.items)

    @property
    def counted_count(self) -> int:
        return sum(1 for item in self.items if item.counted_quantity is not None)

    @property
    def discrepancy_count(self) -> int:
        return sum(
            1
            for item in self.items
            if item.counted_quantity is not None
            and Decimal(item.counted_quantity) != Decimal(item.system_quantity)
        )

    @property
    def total_difference_value(self) -> Decimal:
        total = sum(
            (
                item.difference_value
                for item in self.items
                if item.difference_value is not None
            ),
            Decimal("0.00"),
        )
        return total.quantize(Decimal("0.01"))

    @property
    def total_difference_value_fmt(self) -> str:
        val = self.total_difference_value
        if val > 0:
            return Markup(
                f'<span class="text-info"><strong>+{fmt_pln(val)}</strong></span>'
            )
        if val < 0:
            return Markup(
                f'<span class="text-danger"><strong>{fmt_pln(val)}</strong></span>'
            )
        return fmt_pln(val)

    @property
    def summary_link(self) -> Markup:
        return Markup(
            f'<a href="/stocktake-report/{self.id}" class="btn btn-xs btn-primary">'
            f'<i class="fa fa-clipboard"></i> Protokół różnic</a>'
        )

    def __repr__(self) -> str:
        return f"{self.code} – {self.name}"


class StocktakeItem(Model):
    __tablename__ = "stocktake_items"
    __table_args__ = (
        UniqueConstraint(
            "stocktake_id",
            "product_id",
            "location_id",
            name="uq_stocktake_product_location",
        ),
        CheckConstraint(
            "counted_quantity IS NULL OR counted_quantity >= 0",
            name="ck_stocktake_counted_non_neg",
        ),
    )

    id = Column(Integer, primary_key=True)
    stocktake_id = Column(
        Integer,
        ForeignKey("stocktakes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    location_id = Column(
        Integer, ForeignKey("locations.id"), nullable=False, index=True
    )
    system_quantity = Column(Numeric(12, 3), nullable=False, default=Decimal("0.000"))
    counted_quantity = Column(Numeric(12, 3), nullable=True)
    unit_price = Column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    notes = Column(String(255), nullable=True)

    stocktake = relationship("Stocktake", back_populates="items")
    product = relationship("Product")
    location = relationship("Location")

    @property
    def difference(self):
        if self.counted_quantity is None:
            return None
        return Decimal(self.counted_quantity) - Decimal(self.system_quantity or 0)

    @property
    def difference_fmt(self) -> str:
        diff = self.difference
        if diff is None:
            return "—"
        unit = self.product.unit if self.product else ""
        prefix = "+" if diff > 0 else ""
        return f"{prefix}{fmt_qty(diff)} {unit}".strip()

    @property
    def difference_value(self):
        diff = self.difference
        if diff is None:
            return None
        return (diff * Decimal(self.unit_price or 0)).quantize(Decimal("0.01"))

    @property
    def difference_value_fmt(self) -> str:
        val = self.difference_value
        if val is None:
            return "—"
        prefix = "+" if val > 0 else ""
        return f"{prefix}{fmt_pln(val)}"

    @property
    def system_quantity_fmt(self) -> str:
        unit = self.product.unit if self.product else ""
        return f"{fmt_qty(self.system_quantity)} {unit}".strip()

    @property
    def counted_quantity_fmt(self) -> str:
        if self.counted_quantity is None:
            return "Nie spisano"
        unit = self.product.unit if self.product else ""
        return f"{fmt_qty(self.counted_quantity)} {unit}".strip()

    @property
    def discrepancy_badge(self) -> Markup:
        diff = self.difference
        if diff is None:
            return Markup('<span class="label label-default">DO SPISANIA</span>')
        if diff == 0:
            return Markup('<span class="label label-success">ZGODNY</span>')
        if diff > 0:
            return Markup('<span class="label label-info">NADWYŻKA</span>')
        return Markup('<span class="label label-danger">NIEDOBÓR</span>')

    def __repr__(self) -> str:
        return f"{self.product} @ {self.location}"


# ---------------------------------------------------------------------------
# Sekwencje numeracji dokumentów (odporne na współbieżność – SELECT FOR UPDATE)
# ---------------------------------------------------------------------------


class DocumentSequence(Model):
    __tablename__ = "document_sequences"
    __table_args__ = (
        UniqueConstraint("prefix", "year", name="uq_doc_seq_prefix_year"),
    )

    id = Column(Integer, primary_key=True)
    prefix = Column(String(20), nullable=False)
    year = Column(Integer, nullable=False)
    last_number = Column(Integer, nullable=False, default=0)

    def __repr__(self) -> str:
        return f"{self.prefix}/{self.last_number:04d}/{self.year}"


# ---------------------------------------------------------------------------
# Event listenery SQLAlchemy
# ---------------------------------------------------------------------------


@event.listens_for(StockDocumentItem, "before_insert")
@event.listens_for(StockDocumentItem, "before_update")
def _sync_document_item_total(mapper, connection, target: StockDocumentItem):
    """Przelicza wartość pozycji dla PZ; dla WZ/ZW zachowuje dokładną wartość wyliczoną z partii FIFO."""
    doc_type = target.document.doc_type if target.document is not None else None
    if (
        doc_type in ("WZ", "ZW")
        and target.total_value is not None
        and Decimal(target.total_value) > 0
    ):
        return
    qty = Decimal(target.quantity or 0)
    if target.unit_price is not None:
        price = Decimal(target.unit_price)
        target.total_value = (qty * price).quantize(Decimal("0.01"))
    elif target.total_value is None:
        target.total_value = Decimal("0.00")
