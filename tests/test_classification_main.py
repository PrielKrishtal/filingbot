"""Tests how the classification worker feeds a stored filing to its collaborators."""

from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

from core.database.models import Filing, Transaction
from core.schemas.enums import (
    AcquiredDisposed,
    SignalStrength,
    TransactionClassification,
    TransactionCode,
)
from core.schemas.filing import ClassificationResult
from workers.classification import main as classification_main

ACCESSION = "0001234567-26-000123"


def make_row(
    row_index: int, code: TransactionCode, direction: AcquiredDisposed, shares: int
) -> Transaction:
    return Transaction(
        row_index=row_index,
        transaction_date=date(2026, 9, 7),
        transaction_code=code,
        acquired_disposed=direction,
        shares=Decimal(shares),
        price_per_share=Decimal(100),
        shares_owned_after=Decimal(5000),
    )


async def test_history_is_queried_for_the_primary_action_code(monkeypatch):
    # The sale is the smaller, later row: picking the first or largest row would give M.
    filing = Filing(
        accession_number=ACCESSION,
        filing_date=datetime(2026, 9, 7, tzinfo=timezone.utc),
        issuer_name="Acme Corp",
        issuer_ticker="TEST",
        issuer_cik="1234567",
        insider_name="Jane Doe",
        insider_title="Chief Financial Officer",
        is_10b5_1=False,
        transactions=[
            make_row(0, TransactionCode.M, AcquiredDisposed.ACQUIRED, 1000),
            make_row(1, TransactionCode.S, AcquiredDisposed.DISPOSED, 400),
        ],
    )
    session = MagicMock(commit=AsyncMock())
    session.execute = AsyncMock(return_value=MagicMock(scalar_one=lambda: filing))
    session_factory = MagicMock()
    session_factory.return_value.__aenter__ = AsyncMock(return_value=session)
    session_factory.return_value.__aexit__ = AsyncMock(return_value=False)
    history = AsyncMock()
    classify = AsyncMock(
        return_value=ClassificationResult(
            signal_strength=SignalStrength.MEDIUM,
            transaction_classification=TransactionClassification.other,
            reasoning="test",
        )
    )
    monkeypatch.setattr(classification_main, "AsyncSessionLocal", session_factory)
    monkeypatch.setattr(classification_main, "get_insider_history", history)
    monkeypatch.setattr(classification_main, "classify_filing", classify)
    monkeypatch.setattr(classification_main, "publish", AsyncMock())
    monkeypatch.setattr(classification_main, "ack", AsyncMock())

    await classification_main.process_classifying(
        "1-0", {"accession_number": ACCESSION}
    )

    assert history.await_args.kwargs["current_transaction_code"] == TransactionCode.S
    assert len(classify.await_args.args[0].transactions) == 2
    assert filing.signal_strength == SignalStrength.MEDIUM
