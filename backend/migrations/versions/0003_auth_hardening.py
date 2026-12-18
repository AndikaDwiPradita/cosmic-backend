"""Add password revocation and database-backed authentication throttling."""
from alembic import op
import sqlalchemy as sa

revision = "0003_auth_hardening"
down_revision = "0002_user_auth"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"),
        schema="public",
    )
    op.create_table(
        "auth_rate_limits",
        sa.Column("key_hash", sa.String(64), primary_key=True, nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="1"),
        schema="public",
    )
    op.create_index(
        "ix_auth_rate_limits_window_started_at",
        "auth_rate_limits",
        ["window_started_at"],
        schema="public",
    )


def downgrade():
    op.drop_index("ix_auth_rate_limits_window_started_at", table_name="auth_rate_limits", schema="public")
    op.drop_table("auth_rate_limits", schema="public")
    op.drop_column("users", "token_version", schema="public")
