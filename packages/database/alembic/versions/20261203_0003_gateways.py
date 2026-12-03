"""Add tenant-owned gateways with globally unique slugs."""

from alembic import op
import sqlalchemy as sa

revision = "20261203_0003"
down_revision = "20261201_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gateways",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("slug", sa.String(63), nullable=False),
        sa.Column("status", sa.Enum("active", "disabled", "archived", name="gateway_status", native_enum=False, create_constraint=True), server_default="active", nullable=False),
        sa.Column("timeout_ms", sa.Integer(), server_default="30000", nullable=False),
        sa.Column("routing", sa.JSON(), server_default='{"strategy":"priority"}', nullable=False),
        sa.Column("logging", sa.JSON(), server_default='{"enabled":true}', nullable=False),
        sa.Column("privacy", sa.JSON(), server_default='{"log_content":false,"retention_days":7}', nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("slug", name="uq_gateways_slug"),
        sa.CheckConstraint("length(trim(name)) BETWEEN 1 AND 100", name="ck_gateways_name"),
        sa.CheckConstraint("length(slug) BETWEEN 1 AND 63 AND slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="ck_gateways_slug"),
        sa.CheckConstraint("timeout_ms BETWEEN 1000 AND 120000", name="ck_gateways_timeout"),
    )
    op.create_index("ix_gateways_organization_id", "gateways", ["organization_id"])


def downgrade() -> None:
    op.drop_table("gateways")
