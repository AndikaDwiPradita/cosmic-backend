"""Adopt the Phase 1-3 projects table without recreating production data."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_create_projects"
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("projects", schema="public"):
        op.create_table(
            "projects",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("name", sa.String(40), nullable=False),
            sa.Column("region", sa.String(40), nullable=False, server_default="Asia Pacific"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            schema="public",
        )
    indexes = {item["name"] for item in sa.inspect(bind).get_indexes("projects", schema="public")}
    if "ix_projects_name" not in indexes:
        op.create_index("ix_projects_name", "projects", ["name"], unique=False)

def downgrade():
    # The baseline adopts an existing production table; never drop it on downgrade.
    pass
