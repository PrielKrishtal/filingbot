"""Tests the insider-history summary on filings parsed from real multi-row Form 4s."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from core.database.models import Filing, Transaction
from core.schemas.enums import TransactionCode
from ingestion.form4_parser import parse_form4
from workers.classification.history_service import (
    get_insider_history,
    summarize_history,
)

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)
APPLE_SALE = "form4_apple_0000320193_2026_svp_10b5_sale.xml"
TESLA_EXERCISE_AND_SALE = "form4_tesla_1318605_2026_cfo_exercise_and_sale.xml"
PRICELESS_EXERCISE = "form4_multi_trade_1.xml"
APPLE_SALE_VALUE = Decimal("7660875.04")


def stored_filing(fixture: str, days_ago: int) -> Filing:
    filing_date = NOW - timedelta(days=days_ago)
    parsed = parse_form4((FIXTURES / fixture).read_text(), "a-1", filing_date)
    return Filing(
        filing_date=filing_date,
        transactions=[Transaction(**row.model_dump()) for row in parsed.transactions],
    )


def test_no_prior_filings():
    history = summarize_history([], NOW, TransactionCode.P)

    assert history.total_prior_filings == 0
    assert history.days_since_last_trade is None
    assert history.largest_prior_value is None
    assert history.is_first_purchase_after_sales is False


def test_multi_row_filings_are_counted_by_their_main_trade():
    filings = [
        stored_filing(APPLE_SALE, 100),
        stored_filing(TESLA_EXERCISE_AND_SALE, 30),
        stored_filing(PRICELESS_EXERCISE, 10),
    ]

    history = summarize_history(filings, NOW, TransactionCode.P)

    assert history.total_prior_filings == 3
    assert history.days_since_last_trade == 10
    assert history.sale_count_12m == 2
    assert history.purchase_count_12m == 0
    assert history.largest_prior_value == APPLE_SALE_VALUE
    assert history.is_first_purchase_after_sales is True


def test_sale_older_than_a_year_keeps_its_value_but_is_not_counted():
    history = summarize_history(
        [stored_filing(APPLE_SALE, 400)], NOW, TransactionCode.P
    )

    assert history.sale_count_12m == 0
    assert history.largest_prior_value == APPLE_SALE_VALUE


def test_filing_without_rows_only_counts_toward_the_total():
    filing = Filing(filing_date=NOW - timedelta(days=5), transactions=[])

    history = summarize_history([filing], NOW, TransactionCode.S)

    assert history.total_prior_filings == 1
    assert history.days_since_last_trade == 5
    assert history.sale_count_12m == 0


async def test_get_insider_history_summarises_what_the_query_returns():
    result = MagicMock()
    result.scalars.return_value.all.return_value = [stored_filing(APPLE_SALE, 20)]
    session = MagicMock(execute=AsyncMock(return_value=result))

    history = await get_insider_history(
        session, "Jane Doe", "1", NOW, TransactionCode.S
    )

    assert history.total_prior_filings == 1
    assert history.sale_count_12m == 1
