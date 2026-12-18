"""Add project edge functions."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0006_edge_functions"
down_revision = "0005_object_storage"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "edge_functions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("slug", sa.String(63), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("project_id", "slug", name="uq_edge_function_project_slug"),
        schema="public",
    )
    op.create_index("ix_edge_functions_project_id", "edge_functions", ["project_id"], schema="public")
    op.create_table(
        "function_secrets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("function_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.edge_functions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("encrypted_value", sa.Text(), nullable=False),
        sa.UniqueConstraint("function_id", "name", name="uq_function_secret_name"),
        schema="public",
    )
    op.create_index("ix_function_secrets_function_id", "function_secrets", ["function_id"], schema="public")
    op.create_table(
        "function_invocations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("function_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.edge_functions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        schema="public",
    )
    op.create_index("ix_function_invocations_function_id", "function_invocations", ["function_id"], schema="public")


def downgrade():
    op.drop_table("function_invocations", schema="public")
    op.drop_table("function_secrets", schema="public")
    op.drop_table("edge_functions", schema="public")
