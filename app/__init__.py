import logging
from flask import Flask
from flask_appbuilder import AppBuilder, Model
from flask_appbuilder.utils.legacy import get_sqla_class
from flask_migrate import Migrate

from app.models import fmt_pln, fmt_qty

logging.basicConfig(format="%(asctime)s:%(levelname)s:%(name)s:%(message)s")
logging.getLogger().setLevel(logging.INFO)

SQLA = get_sqla_class()


def create_app(config_override: dict | None = None) -> Flask:
    """Fabryka aplikacji Flask + Flask-AppBuilder + Flask-Migrate (Alembic)."""
    app = Flask(__name__)
    app.config.from_object("config")

    if config_override:
        app.config.update(config_override)

    # Udostępnienie filtrów formatujących w szablonach Jinja2
    app.jinja_env.filters["pln"] = fmt_pln
    app.jinja_env.filters["qty"] = fmt_qty

    from app.views.dashboard import DashboardIndexView

    local_db = SQLA(app)
    migrate = Migrate(app, local_db)

    # Zaimportuj modele przed inicjalizacją AppBuilder i rejestracją widoków
    from app import models  # noqa: F401
    from app.views import register_views

    with app.app_context():
        local_db.create_all()
        Model.metadata.create_all(bind=local_db.engine)
        local_ab = AppBuilder(
            app,
            local_db.session,
            indexview=DashboardIndexView,
            base_template="custom_baselayout.html",
        )
        app.extensions["warehouse_db"] = local_db
        app.extensions["warehouse_ab"] = local_ab
        app.extensions["warehouse_migrate"] = migrate
        register_views(local_ab, local_db)

        def has_perm(permission_name: str, view_name: str) -> bool:
            return bool(local_ab.sm.has_access(permission_name, view_name))

        app.jinja_env.globals["has_perm"] = has_perm

    return app
