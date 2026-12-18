"""Add project-scoped object storage metadata."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005_object_storage"
down_revision = "0004_project_api_keys"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "storage_buckets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(63), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("project_id", "name", name="uq_storage_bucket_project_name"),
        schema="public",
    )
    op.create_index("ix_storage_buckets_project_id", "storage_buckets", ["project_id"], schema="public")
    op.create_table(
        "storage_objects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("bucket_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.storage_buckets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("object_key", sa.String(1024), nullable=False),
        sa.Column("content_type", sa.String(255), nullable=False, server_default="application/octet-stream"),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("etag", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("bucket_id", "object_key", name="uq_storage_object_bucket_key"),
        schema="public",
    )
    op.create_index("ix_storage_objects_project_id", "storage_objects", ["project_id"], schema="public")
    op.create_index("ix_storage_objects_bucket_id", "storage_objects", ["bucket_id"], schema="public")


def downgrade():
    op.drop_table("storage_objects", schema="public")
    op.drop_table("storage_buckets", schema="public")
