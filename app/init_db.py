"""Inicjalizacja schematu bazy danych, ról (Admin + TylkoOdczyt) i kont startowych."""
import os
from flask_appbuilder import Model
from sqlalchemy import inspect, text
from app import create_app


READONLY_ROLE_NAME = "TylkoOdczyt"

READONLY_ALLOWED_PERMISSIONS = {
    "can_list",
    "can_show",
    "can_download",
    "can_chart",
    "can_index",
    "can_detail",
    "can_document_pdf",
    "can_product_barcode",
    "export_xlsx",
    "export_csv",
    "export_pdf",
    "can_export_xlsx",
    "can_export_csv",
    "can_export_pdf",
    "menu_access",
}

SECURITY_VIEW_NAMES = {
    "Security",
    "List Users",
    "List Roles",
    "User's Statistics",
    "Base Permissions",
    "Views/Menus",
    "Permission on Views/Menus",
    "UserDBModelView",
    "RoleModelView",
    "PermissionModelView",
    "ViewMenuModelView",
    "PermissionViewModelView",
    "UserStatsChartView",
    "ResetPasswordView",
    "SecurityApi",
    "RoleApi",
    "UserApi",
    "PermissionApi",
    "ViewMenuApi",
    "PermissionViewApi",
}


def sync_readonly_role(ab) -> None:
    """
    Tworzy lub aktualizuje rolę 'TylkoOdczyt' (np. księgowość, zarząd, audyt):
    - pełny podgląd list, szczegółów, wykresów, raportów, kodów kreskowych i eksportów PDF/XLSX/CSV,
    - brak jakichkolwiek uprawnień dodawania, edycji, usuwania, zatwierdzania czy zarządzania użytkownikami.
    """
    role = ab.sm.find_role(READONLY_ROLE_NAME)
    if role is None:
        role = ab.sm.add_role(READONLY_ROLE_NAME)

    # Pobierz wszystkie uprawnienia z bazy i przydziel wyłącznie dozwolone do odczytu
    from flask_appbuilder.security.sqla.models import PermissionView

    session = ab.session
    desired_pvs = []
    for pv in session.query(PermissionView).all():
        perm_name = pv.permission.name if pv.permission else ""
        vm_name = pv.view_menu.name if pv.view_menu else ""

        if vm_name in SECURITY_VIEW_NAMES:
            # Pozwól wyłącznie na podgląd własnego profilu użytkownika
            if vm_name == "UserDBModelView" and perm_name == "can_userinfo":
                desired_pvs.append(pv)
            continue

        if vm_name in ("UserInfoEditView", "ResetMyPasswordView"):
            if perm_name in ("can_this_form_get", "can_this_form_post"):
                desired_pvs.append(pv)
            continue

        if perm_name in READONLY_ALLOWED_PERMISSIONS:
            desired_pvs.append(pv)

    role.permissions = desired_pvs
    session.commit()
    return role


def _ensure_schema_compatibility(db) -> None:
    """
    Bezpieczna, idempotentna synchronizacja kolumn dla istniejącej bazy PostgreSQL
    (uzupełnienie obok migracji Alembic).
    """
    engine = db.engine
    if engine.dialect.name != "postgresql":
        return

    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())

    alter_statements: list[str] = []

    def add_col_if_missing(table: str, col: str, ddl: str):
        if table in existing_tables:
            cols = {c["name"] for c in inspector.get_columns(table)}
            if col not in cols:
                alter_statements.append(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

    def drop_not_null_if_present(table: str, col: str):
        if table in existing_tables:
            for c in inspector.get_columns(table):
                if c["name"] == col and not c.get("nullable", True):
                    alter_statements.append(
                        f"ALTER TABLE {table} ALTER COLUMN {col} DROP NOT NULL"
                    )

    add_col_if_missing("locations", "zone", "VARCHAR(60)")
    add_col_if_missing("products", "last_purchase_price", "NUMERIC(12, 2)")
    add_col_if_missing("investments", "client_name", "VARCHAR(200)")
    add_col_if_missing("stock_documents", "supplier_name", "VARCHAR(200)")
    add_col_if_missing("stock_documents", "supplier_tax_id", "VARCHAR(30)")
    add_col_if_missing("stock_documents", "external_doc_ref", "VARCHAR(100)")
    add_col_if_missing("stock_documents", "purpose", "VARCHAR(255)")
    add_col_if_missing("stock_documents", "issued_by", "VARCHAR(150)")
    add_col_if_missing("stock_documents", "received_by", "VARCHAR(150)")
    add_col_if_missing(
        "stock_documents",
        "parent_document_id",
        "INTEGER REFERENCES stock_documents(id)",
    )
    add_col_if_missing("stocktakes", "zone_filter", "VARCHAR(60)")
    add_col_if_missing(
        "stocktakes", "location_id", "INTEGER REFERENCES locations(id)"
    )

    drop_not_null_if_present("products", "unit_price")
    drop_not_null_if_present("locations", "warehouse_id")
    drop_not_null_if_present("stock_levels", "warehouse_id")
    drop_not_null_if_present("stock_movements", "warehouse_id")

    if "stock_documents" in existing_tables:
        alter_statements.append(
            "UPDATE stock_documents SET doc_type = 'WZ' WHERE doc_type = 'WZ_INV'"
        )
    if "stock_movements" in existing_tables:
        alter_statements.append(
            "UPDATE stock_movements SET movement_type = 'WZ' WHERE movement_type = 'WZ_INV'"
        )

    if alter_statements:
        with engine.begin() as conn:
            for stmt in alter_statements:
                print(f"Aktualizacja schematu: {stmt}")
                conn.execute(text(stmt))


def _backfill_initial_fifo_lots(db) -> None:
    """Tworzy początkowe partie FIFO jeśli baza miała już stany sprzed wdrożenia FIFO."""
    from datetime import date
    from decimal import Decimal
    from app.models import StockLevel, StockLot

    if db.session.query(StockLot).count() > 0:
        return

    levels = db.session.query(StockLevel).filter(StockLevel.quantity > 0).all()
    if not levels:
        return

    for sl in levels:
        qty = Decimal(sl.quantity or 0)
        val = Decimal(sl.stock_value or 0)
        price = (val / qty).quantize(Decimal("0.01")) if qty > 0 else Decimal("0.00")
        db.session.add(
            StockLot(
                product_id=sl.product_id,
                location_id=sl.location_id,
                pz_document_id=None,
                received_date=date.today(),
                unit_price=price,
                initial_quantity=qty,
                remaining_quantity=qty,
            )
        )
    db.session.commit()
    print(f"Utworzono {len(levels)} początkowych partii FIFO dla istniejących stanów.")


def init_database():
    app = create_app()
    with app.app_context():
        db = app.extensions["warehouse_db"]
        ab = app.extensions["warehouse_ab"]

        db.create_all()
        Model.metadata.create_all(bind=db.engine)
        _ensure_schema_compatibility(db)
        _backfill_initial_fifo_lots(db)
        ab.security_cleanup()

        # Synchronizacja roli TylkoOdczyt
        readonly_role = sync_readonly_role(ab)
        print(f"Zsynchronizowano rolę '{READONLY_ROLE_NAME}' ({len(readonly_role.permissions)} uprawnień).")

        # Konto administratora
        username = os.environ.get("ADMIN_USERNAME", "admin")
        password = os.environ.get("ADMIN_PASSWORD", "admin")
        email = os.environ.get("ADMIN_EMAIL", "admin@magazyn.local")
        first_name = os.environ.get("ADMIN_FIRSTNAME", "Administrator")
        last_name = os.environ.get("ADMIN_LASTNAME", "Magazynu")

        if ab.sm.find_user(username=username) is None:
            admin_role = ab.sm.find_role(ab.sm.auth_role_admin)
            ab.sm.add_user(
                username=username,
                first_name=first_name,
                last_name=last_name,
                email=email,
                role=admin_role,
                password=password,
            )
            print(f"Utworzono konto administratora: {username}")
        else:
            print(f"Konto administratora '{username}' już istnieje.")

        # Opcjonalne konto testowe z rolą TylkoOdczyt (jeśli ustawiono READONLY_USERNAME)
        ro_user = os.environ.get("READONLY_USERNAME", "podglad").strip()
        ro_pass = os.environ.get("READONLY_PASSWORD", "podglad")
        if ro_user and ab.sm.find_user(username=ro_user) is None:
            ab.sm.add_user(
                username=ro_user,
                first_name="Użytkownik",
                last_name="Podgląd",
                email=os.environ.get("READONLY_EMAIL", "podglad@magazyn.local"),
                role=readonly_role,
                password=ro_pass,
            )
            print(f"Utworzono konto tylko do odczytu: {ro_user}")


if __name__ == "__main__":
    init_database()
