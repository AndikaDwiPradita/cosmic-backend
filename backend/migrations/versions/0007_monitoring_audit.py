"""Phase 9 monitoring and audit trail."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0007_monitoring_audit"
down_revision = "0006_edge_functions"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "audit_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("api_key_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.project_api_keys.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor_type", sa.String(16), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("resource", sa.String(120), nullable=False),
        sa.Column("path", sa.String(500), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("ip_hash", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        schema="public",
    )
    op.create_index("ix_audit_logs_project_id", "audit_logs", ["project_id"], schema="public")
    op.create_index("ix_audit_logs_user_id", "audit_logs", ["user_id"], schema="public")
    op.create_index("ix_audit_logs_api_key_id", "audit_logs", ["api_key_id"], schema="public")
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"], schema="public")


def downgrade():
    op.drop_table("audit_logs", schema="public")
