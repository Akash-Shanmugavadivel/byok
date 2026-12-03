"""Create the initial migration baseline."""

from collections.abc import Sequence

revision: str = "20261201_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """The foundation has no domain tables; Alembic still records this revision."""


def downgrade() -> None:
    """Return to an empty schema."""
