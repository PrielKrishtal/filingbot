"""add transactions table

Revision ID: 0aec5879251d
Revises: f84f2be491f7
Create Date: 2026-10-19 17:24:31.839987

"""
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0aec5879251d"
down_revision: str | None = "f84f2be491f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_TRADE_COLUMNS = ("shares_traded", "price_per_share", "total_value", "shares_owned_after")

transaction_code = postgresql.ENUM(name="transactioncode", create_type=False)
acquired_disposed = postgresql.ENUM("ACQUIRED", "DISPOSED", name="acquireddisposed")


def upgrade() -> None:
    acquired_disposed.create(op.get_bind())

    op.create_table(
        "transactions",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("filing_id", sa.String(), nullable=False),
        sa.Column("row_index", sa.Integer(), nullable=False),
        sa.Column("transaction_date", sa.Date(), nullable=False),
        sa.Column("transaction_code", transaction_code, nullable=False),
        sa.Column(
            "acquired_disposed",
            postgresql.ENUM(name="acquireddisposed", create_type=False),
            nullable=False,
        ),
        sa.Column("shares", sa.Numeric(), nullable=False),
        sa.Column("price_per_share", sa.Numeric(), nullable=True),
        sa.Column("shares_owned_after", sa.Numeric(), nullable=True),
        sa.ForeignKeyConstraint(["filing_id"], ["filings.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("filing_id", "row_index", name="uq_transactions_filing_id_row_index"),
    )

    op.alter_column("filings", "transaction_code", existing_type=transaction_code, nullable=True)
    for column in OLD_TRADE_COLUMNS:
        op.alter_column("filings", column, existing_type=sa.Numeric(), nullable=True)


def downgrade() -> None:
    for column in OLD_TRADE_COLUMNS:
        op.alter_column("filings", column, existing_type=sa.Numeric(), nullable=False)
    op.alter_column("filings", "transaction_code", existing_type=transaction_code, nullable=False)

    op.drop_table("transactions")
    acquired_disposed.drop(op.get_bind())
