"""Add AWS Bedrock provider connections."""
from alembic import op
import sqlalchemy as sa

revision = "20261203_0005"
down_revision = "20261203_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "provider_connections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("gateway_id", sa.Uuid(), nullable=False),
        sa.Column("provider_type", sa.String(16), server_default="aws_bedrock", nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("auth_mode", sa.String(16), nullable=False),
        sa.Column("credentials_envelope", sa.LargeBinary(), nullable=False),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("last_tested_at", sa.DateTime(timezone=True)),
        sa.Column("last_error_code", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["gateway_id", "organization_id"], ["gateways.id", "gateways.organization_id"], ondelete="CASCADE", name="fk_provider_gateway_tenant"),
        sa.CheckConstraint("provider_type = 'aws_bedrock'", name="ck_provider_type"),
        sa.CheckConstraint("status IN ('pending','healthy','degraded','invalid','disabled')", name="ck_provider_status"),
        sa.CheckConstraint("auth_mode IN ('static','default_chain','assume_role')", name="ck_provider_auth_mode"),
    )
    op.create_index("ix_provider_connections_organization_id", "provider_connections", ["organization_id"])
    op.create_index("ix_provider_connections_gateway_id", "provider_connections", ["gateway_id"])


def downgrade() -> None:
    op.drop_table("provider_connections")
