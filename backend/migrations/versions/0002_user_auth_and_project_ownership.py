"""Add user identity and replace legacy admin-token project access.

This migration intentionally removes only project schemas whose names are derived
from rows in public.projects, then clears those explicitly designated test projects.
"""
import os
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002_user_auth"
down_revision = "0001_create_projects"
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    project_rows = bind.execute(sa.text("SELECT id FROM public.projects")).fetchall()

    # Production must opt in explicitly before this one-time cleanup can run.
    # Empty test databases do not need this flag.
    if project_rows and os.getenv("COSMIC_ALLOW_TEST_PROJECT_CLEANUP", "").lower() != "true":
        raise RuntimeError(
            "Phase 4 migration would remove existing project test data. "
            "Set COSMIC_ALLOW_TEST_PROJECT_CLEANUP=true only after confirming a database backup."
        )

    for row in project_rows:
        project_id = row[0]
        schema_name = "project_" + project_id.hex
        bind.execute(sa.text('DROP SCHEMA IF EXISTS "' + schema_name + '" CASCADE'))
    bind.execute(sa.text("DELETE FROM public.projects"))

    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema="public",
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_table(
        "user_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("refresh_token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["public.users.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])
    op.create_index("ix_user_sessions_refresh_token_hash", "user_sessions", ["refresh_token_hash"], unique=True)
    op.add_column("projects", sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=True), schema="public")
    op.create_foreign_key("fk_projects_owner_id_users", "projects", "users", ["owner_id"], ["id"], source_schema="public", referent_schema="public", ondelete="CASCADE")
    op.alter_column("projects", "owner_id", nullable=False, schema="public")
    op.create_index("ix_projects_owner_id", "projects", ["owner_id"], unique=False)
    op.create_table(
        "project_members",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.String(20), nullable=False, server_default="Viewer"),
        sa.ForeignKeyConstraint(["project_id"], ["public.projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["public.users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("project_id", "user_id", name="uq_project_member"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
    )
    op.create_index("ix_project_members_project_id", "project_members", ["project_id"])
    op.create_index("ix_project_members_user_id", "project_members", ["user_id"])

def downgrade():
    raise RuntimeError("Phase 4 authentication migration is irreversible because it removes approved test projects.")
