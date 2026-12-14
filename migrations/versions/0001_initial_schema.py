"""Baseline schema for Magazyn (FIFO, PZ, WZ, ZW, Reservations, Stocktake, Sequences).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-14 22:00:00
"""
from alembic import op
from flask_appbuilder import Model

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    # Tworzy wszystkie brakujące tabele z metadanych modeli (idempotentne)
    bind = op.get_bind()
    Model.metadata.create_all(bind=bind, checkfirst=True)


def downgrade():
    pass
