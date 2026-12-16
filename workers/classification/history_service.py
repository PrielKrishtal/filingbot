"""Summarises an insider's earlier filings at one company for the classifier."""

from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.database.models import Filing
from core.primary_action import get_primary_action
from core.schemas.enums import TransactionCode
from core.schemas.filing import InsiderHistory, TransactionRow


async def get_insider_history(
    session: AsyncSession,
    insider_name: str,
    issuer_cik: str,
    before: datetime,
    current_transaction_code: TransactionCode,
) -> InsiderHistory:
    """Load the insider's earlier filings for this issuer and summarise them.

    Args:
        session: Open database session.
        insider_name: Reporting owner, as stored on the filing.
        issuer_cik: Company the trades are in.
        before: Only filings dated earlier than this count.
        current_transaction_code: Main-trade code of the filing being classified.

    Returns:
        The history the classifier compares the current trade against.
    """
    stmt = (
        select(Filing)
        .options(selectinload(Filing.transactions))
        .where(
            Filing.insider_name == insider_name,
            Filing.issuer_cik == issuer_cik,
            Filing.filing_date < before,
        )
    )
    prior_filings = (await session.execute(stmt)).scalars().all()
    return summarize_history(prior_filings, before, current_transaction_code)


def summarize_history(
    prior_filings: Sequence[Filing],
    before: datetime,
    current_transaction_code: TransactionCode,
) -> InsiderHistory:
    """Count and size earlier filings by their main trade.

    Each filing is judged by `get_primary_action`, the same rule used for the
    current filing, so the two are comparable.

    Args:
        prior_filings: Earlier filings with their transaction rows loaded.
        before: Date of the current filing.
        current_transaction_code: Main-trade code of the current filing.

    Returns:
        Totals over all filings, buy and sell counts over the last 12 months,
        and the largest earlier main-trade value.
    """
    year_ago = before - timedelta(days=365)
    purchase_count = 0
    sale_count = 0
    values = []
    for filing in prior_filings:
        if not filing.transactions:
            continue  # saved before the transactions table and never re-parsed
        action = get_primary_action(
            [TransactionRow.model_validate(row) for row in filing.transactions]
        )
        if action.total_value is not None:
            values.append(action.total_value)
        if filing.filing_date < year_ago:
            continue
        if action.transaction_code == TransactionCode.P:
            purchase_count += 1
        elif action.transaction_code == TransactionCode.S:
            sale_count += 1

    last_date = max((filing.filing_date for filing in prior_filings), default=None)
    return InsiderHistory(
        total_prior_filings=len(prior_filings),
        days_since_last_trade=None if last_date is None else (before - last_date).days,
        purchase_count_12m=purchase_count,
        sale_count_12m=sale_count,
        largest_prior_value=max(values, default=None),
        is_first_purchase_after_sales=(
            current_transaction_code == TransactionCode.P
            and purchase_count == 0
            and sale_count > 0
        ),
    )
