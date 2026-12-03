"""Add gateway API keys and append-only audit events."""
from alembic import op
import sqlalchemy as sa

revision = "20261203_0004"
down_revision = "20261203_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint("uq_gateways_id_organization", "gateways", ["id", "organization_id"])
    op.create_table(
        "gateway_keys",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("gateway_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("prefix", sa.String(26), unique=True, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("retire_at", sa.DateTime(timezone=True)),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("length(digest) = 64", name="ck_gateway_key_digest"),
        sa.ForeignKeyConstraint(["gateway_id", "organization_id"], ["gateways.id", "gateways.organization_id"], ondelete="CASCADE", name="fk_key_gateway_tenant"),
    )
    op.create_index("ix_gateway_keys_organization_id", "gateway_keys", ["organization_id"])
    op.create_index("ix_gateway_keys_gateway_id", "gateway_keys", ["gateway_id"])
    op.create_table(
        "gateway_key_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("gateway_id", sa.Uuid(), nullable=False),
        sa.Column("key_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("replacement_key_id", sa.Uuid()),
        sa.Column("overlap_seconds", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_gateway_key_events_organization_id", "gateway_key_events", ["organization_id"])
    op.create_index("ix_gateway_key_events_gateway_id", "gateway_key_events", ["gateway_id"])
    op.execute("""CREATE FUNCTION reject_gateway_key_event_mutation() RETURNS trigger
    LANGUAGE plpgsql AS $$ BEGIN
        RAISE EXCEPTION 'Gateway key events are append-only';
    END; $$""")
    op.execute("""CREATE TRIGGER gateway_key_events_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON gateway_key_events FOR EACH STATEMENT EXECUTE FUNCTION reject_gateway_key_event_mutation()""")


def downgrade() -> None:
    op.drop_table("gateway_key_events")
    op.execute("DROP FUNCTION reject_gateway_key_event_mutation()")
    op.drop_table("gateway_keys")
    op.drop_constraint("uq_gateways_id_organization", "gateways", type_="unique")
