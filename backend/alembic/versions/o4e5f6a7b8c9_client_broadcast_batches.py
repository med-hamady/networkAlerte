"""message aux clients : envoi par vagues (N messages, puis une pause)

Un envoi peut désormais partir par VAGUES : `batch_size` messages, puis une
pause de `batch_pause_seconds`, et ainsi de suite jusqu'à épuisement de la
file. Pensé pour écrire aux centaines de clients bloqués sans que le numéro de
l'entreprise (qui porte aussi les alertes) n'écrive à tout le parc d'un coup.

- `batch_progress` = messages traités dans la vague en cours ;
- `next_batch_at`  = la vague suivante ne part pas avant cette heure (NULL =
  pas de pause en cours).

Les deux premières colonnes NULL = envoi d'un seul tenant (comportement
d'avant) : les envois existants ne changent pas.

Revision ID: o4e5f6a7b8c9
Revises: n3d4e5f6a7b8
Create Date: 2026-12-12
"""

import sqlalchemy as sa

from alembic import op

revision = "o4e5f6a7b8c9"
down_revision = "n3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("client_broadcasts", sa.Column("batch_size", sa.Integer(), nullable=True))
    op.add_column("client_broadcasts", sa.Column("batch_pause_seconds", sa.Integer(), nullable=True))
    op.add_column(
        "client_broadcasts",
        sa.Column("batch_progress", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "client_broadcasts",
        sa.Column("next_batch_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("client_broadcasts", "next_batch_at")
    op.drop_column("client_broadcasts", "batch_progress")
    op.drop_column("client_broadcasts", "batch_pause_seconds")
    op.drop_column("client_broadcasts", "batch_size")
