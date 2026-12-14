import os
from flask_appbuilder.security.manager import AUTH_DB

basedir = os.path.abspath(os.path.dirname(__file__))

# Klucz sesji i CSRF
SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-key-zmien-w-produkcji")
CSRF_ENABLED = True

# Połączenie z bazą PostgreSQL (możliwość nadpisania zmienną DATABASE_URL, np. w testach)
SQLALCHEMY_DATABASE_URI = os.environ.get(
    "DATABASE_URL",
    "postgresql+psycopg2://warehouse:warehouse_secret@localhost:5432/warehouse_db",
)
SQLALCHEMY_TRACK_MODIFICATIONS = False
SQLALCHEMY_ENGINE_OPTIONS = {
    "pool_pre_ping": True,
}

# Konfiguracja Flask-AppBuilder
APP_NAME = "Magazyn"
APP_THEME = "flatly.css"

# Uwierzytelnianie oparte na bazie danych
AUTH_TYPE = AUTH_DB
AUTH_ROLE_ADMIN = "Admin"
AUTH_ROLE_PUBLIC = "Public"
AUTH_USER_REGISTRATION = False

# Lokalizacja (domyślnie język polski)
BABEL_DEFAULT_LOCALE = "pl"
BABEL_DEFAULT_FOLDER = "translations"
LANGUAGES = {
    "pl": {"flag": "pl", "name": "Polski"},
    "en": {"flag": "gb", "name": "English"},
}

# Upload (gdyby w przyszłości były załączniki)
UPLOAD_FOLDER = os.path.join(basedir, "app/static/uploads/")
IMG_UPLOAD_FOLDER = os.path.join(basedir, "app/static/uploads/")
IMG_UPLOAD_URL = "/static/uploads/"
