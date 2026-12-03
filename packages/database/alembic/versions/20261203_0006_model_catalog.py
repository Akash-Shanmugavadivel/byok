"""Add model deployments and gateway-scoped public aliases."""

import sqlalchemy as sa
from alembic import op

revision = "20261203_0006"
down_revision = "20261203_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_provider_id_gateway_org",
        "provider_connections",
        ["id", "gateway_id", "organization_id"],
    )
    op.create_table(
        "model_deployments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "organization_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("gateway_id", sa.Uuid(), nullable=False),
        sa.Column("provider_id", sa.Uuid(), nullable=False),
        sa.Column("alias", sa.String(64), nullable=False),
        sa.Column("provider_model", sa.String(2048), nullable=False),
        sa.Column("capabilities", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["provider_id", "gateway_id", "organization_id"],
            [
                "provider_connections.id",
                "provider_connections.gateway_id",
                "provider_connections.organization_id",
            ],
            ondelete="CASCADE",
            name="fk_model_provider_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["gateway_id", "organization_id"],
            ["gateways.id", "gateways.organization_id"],
            ondelete="CASCADE",
            name="fk_model_gateway_tenant",
        ),
        sa.UniqueConstraint("gateway_id", "alias", name="uq_model_alias_gateway"),
        sa.CheckConstraint(
            "length(alias) BETWEEN 1 AND 64 AND alias ~ '^[a-z][a-z0-9]*([-_][a-z0-9]+)*$'",
            name="ck_model_alias",
        ),
    )
    for column in ("organization_id", "gateway_id", "provider_id"):
        op.create_index("ix_model_deployments_" + column, "model_deployments", [column])


def downgrade() -> None:
    op.drop_table("model_deployments")
    op.drop_constraint("uq_provider_id_gateway_org", "provider_connections", type_="unique")
