#!/usr/bin/env bash
set -e

echo "==> Oczekiwanie na bazę danych PostgreSQL..."
python - <<'EOF'
import os
import time
from sqlalchemy import create_engine, text

db_url = os.environ.get("DATABASE_URL")
if db_url:
    for attempt in range(30):
        try:
            engine = create_engine(db_url)
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            print("Połączenie z PostgreSQL nawiązane.")
            break
        except Exception as exc:
            print(f"Próba {attempt + 1}/30 nieudana: {exc}")
            time.sleep(2)
    else:
        raise RuntimeError("Nie udało się połączyć z PostgreSQL.")
EOF

echo "==> Uruchamianie migracji bazy danych (Alembic / Flask-Migrate)..."
FLASK_APP=app.wsgi:app flask db upgrade

echo "==> Inicjalizacja schematu, ról (Admin / TylkoOdczyt) i kont startowych..."
python -m app.init_db

if [ "${SEED_DEMO_DATA:-true}" = "true" ]; then
    echo "==> Ładowanie przykładowych danych magazynowych (jeśli baza jest pusta)..."
    python -m app.seed
fi

echo "==> Uruchamianie aplikacji Magazyn na porcie 2727..."
exec gunicorn --bind 0.0.0.0:2727 --workers 2 --threads 4 --timeout 120 "app.wsgi:app"
