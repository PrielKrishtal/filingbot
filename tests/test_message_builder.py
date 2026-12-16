from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from core.database.models import Filing, Transaction
from core.schemas.enums import AcquiredDisposed, SignalStrength, TransactionCode
from ingestion.form4_parser import parse_form4
from workers.notification.message_builder import (
    MARKER_BUY,
    MARKER_NEUTRAL,
    MARKER_SELL,
    build_alert_message,
    build_edgar_url,
    describe_transaction,
    format_compact_usd,
    format_date,
    format_shares,
)


@pytest.mark.parametrize(
    "code, expected_tuple",
    [
        (TransactionCode.P, (MARKER_BUY, "BUY")),
        (TransactionCode.S, (MARKER_SELL, "SELL")),
        (TransactionCode.M, (MARKER_NEUTRAL, "EXERCISE")),
        (TransactionCode.X, (MARKER_NEUTRAL, "EXERCISE")),
        (TransactionCode.O, (MARKER_NEUTRAL, "EXERCISE")),
        (TransactionCode.A, (MARKER_NEUTRAL, "AWARD")),
        (TransactionCode.G, (MARKER_NEUTRAL, "GIFT")),
        (TransactionCode.F, (MARKER_NEUTRAL, "WITHHOLD")),
        (TransactionCode.C, (MARKER_NEUTRAL, "OTHER")),
        (TransactionCode.J, (MARKER_NEUTRAL, "OTHER")),
    ],
)
def test_describe_transaction(code: TransactionCode, expected_tuple: tuple[str, str]):
    assert describe_transaction(code) == expected_tuple


def test_describe_transaction_never_raises_for_any_sec_code():
    for code in TransactionCode:
        marker, action = describe_transaction(code)
        assert marker and action


@pytest.mark.parametrize(
    "value, expected",
    [
        (Decimal(500), "$500.00"),
        (Decimal(15300), "$15.3K"),
        (Decimal(2400000), "$2.4M"),
        (Decimal(1250000000), "$1.2B"),
    ],
)
def test_format_compact_usd(value, expected):
    assert format_compact_usd(value) == expected


def test_format_shares():
    assert format_shares(Decimal("20000.00")) == "20,000"
    assert format_shares(Decimal("1234.5000")) == "1,234.5"


def test_format_date():
    assert format_date(datetime(2026, 9, 7, tzinfo=timezone.utc)) == "Sep 7, 2026"
    assert format_date(datetime(2026, 12, 31, tzinfo=timezone.utc)) == "Dec 31, 2026"


def test_build_edgar_url():
    filing = Filing(
        issuer_cik="1234567",
        accession_number="0001234567-26-000123",
    )
    assert build_edgar_url(filing) == (
        "https://www.sec.gov/Archives/edgar/data/"
        "1234567/000123456726000123/0001234567-26-000123-index.htm"
    )


def test_build_alert_message_escapes_and_full_output():
    filing = Filing(
        transactions=[
            Transaction(
                row_index=0,
                transaction_date=date(2026, 9, 7),
                transaction_code=TransactionCode.P,
                acquired_disposed=AcquiredDisposed.ACQUIRED,
                shares=Decimal(20000),
                price_per_share=Decimal("120.00"),
                shares_owned_after=Decimal(3520000),
            )
        ],
        signal_strength=SignalStrength.HIGH,
        issuer_ticker="TEST",
        issuer_name="Acme & Co",
        insider_name="Jane <Doe>",
        insider_title="Chief Executive Officer",
        filing_date=datetime(2026, 9, 7, tzinfo=timezone.utc),
        is_10b5_1=False,
        classification_reasoning="Voluntary purchase after four consecutive sales.",
        issuer_cik="1234567",
        accession_number="0001234567-26-000123",
    )

    message = build_alert_message(filing)

    # unescaped input never appears raw in HTML output
    assert "Acme & Co" not in message
    assert "<Doe>" not in message
    assert "Acme &amp; Co" in message
    assert "Jane &lt;Doe&gt;" in message
    assert "TEST" in message
    assert "BUY" in message
    assert "$2.4M" in message
    assert "20,000 shares" in message
    assert "3,520,000 shares" in message
    assert "Sep 7, 2026" in message
    assert "10b5-1 plan: No" in message
    assert filing.classification_reasoning in message
    assert "0001234567-26-000123-index.htm" in message


def alert_for(rows: list[Transaction]) -> str:
    return build_alert_message(
        Filing(
            accession_number="0001234567-26-000123",
            filing_date=datetime(2026, 9, 7, tzinfo=timezone.utc),
            issuer_name="Acme",
            issuer_ticker="TEST",
            issuer_cik="1234567",
            insider_name="Jane Doe",
            insider_title="Director",
            is_10b5_1=False,
            signal_strength=SignalStrength.MEDIUM,
            classification_reasoning="reason",
            transactions=rows,
        )
    )


def parsed_rows(fixture: str) -> list[Transaction]:
    xml = (Path(__file__).parent / "fixtures" / fixture).read_text()
    filed = datetime(2026, 9, 7, tzinfo=timezone.utc)
    return [
        Transaction(**row.model_dump())
        for row in parse_form4(xml, "a-1", filed).transactions
    ]


def test_multi_row_sale_shows_the_summed_trade_and_counts_the_rest():
    message = alert_for(
        parsed_rows("form4_apple_0000320193_2026_svp_10b5_sale.xml")
    )

    assert "SELL $7.7M" in message
    assert "Sell: 30,002 shares @ $255.35" in message
    assert "Other transactions in this filing: 2" in message
    assert "Holdings after: 136,810 shares" in message


def test_priceless_trade_shows_shares_instead_of_a_value():
    message = alert_for(parsed_rows("form4_multi_trade_1.xml"))

    assert "EXERCISE 85 shares" in message
    assert "Exercise: 85 shares (price not reported)" in message
    assert "$" not in message.split("<a href")[0]


def test_buys_and_sells_together_are_flagged_and_missing_holdings_omitted():
    rows = [
        Transaction(
            row_index=index,
            transaction_date=date(2026, 9, 7),
            transaction_code=code,
            acquired_disposed=direction,
            shares=Decimal(shares),
            price_per_share=Decimal(10),
            shares_owned_after=None,
        )
        for index, (code, direction, shares) in enumerate(
            [
                (TransactionCode.P, AcquiredDisposed.ACQUIRED, 100),
                (TransactionCode.S, AcquiredDisposed.DISPOSED, 500),
            ]
        )
    ]

    message = alert_for(rows)

    assert "Sell: 500 shares" in message
    assert "Both buys and sells were filed" in message
    assert "Holdings after" not in message
