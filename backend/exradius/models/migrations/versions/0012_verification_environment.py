"""Pin the environment being verified.

Revision ID: 0012
Revises: 0011
"""

from alembic import op
import sqlalchemy as sa

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("project_verifications") as batch:
        batch.add_column(sa.Column("config", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("run_object", sa.String(63), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("project_verifications") as batch:
        batch.drop_column("run_object")
        batch.drop_column("config")
