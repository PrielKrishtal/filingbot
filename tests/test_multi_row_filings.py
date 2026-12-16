"""Parses multi-row Form 4s and checks which trade is picked as the main one."""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from core.primary_action import get_primary_action
from core.schemas.enums import TransactionCode
from core.schemas.filing import PrimaryAction
from ingestion.form4_parser import parse_form4

FIXTURES = Path(__file__).parent / "fixtures"
FILING_DATE = datetime(2026, 3, 31, tzinfo=timezone.utc)

SYNTHETIC_ROW = """<nonDerivativeTransaction>
    <transactionDate><value>2026-04-01</value></transactionDate>
    <transactionCoding><transactionCode>{code}</transactionCode></transactionCoding>
    <transactionAmounts>
        <transactionShares><value>{shares}</value></transactionShares>
        <transactionPricePerShare><value>10</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>{direction}</value></transactionAcquiredDisposedCode>
    </transactionAmounts>
</nonDerivativeTransaction>"""

# Synthetic: none of the real fixtures has both a purchase and a sale.
SYNTHETIC_PURCHASE_AND_SALE = f"""<ownershipDocument>
    <issuer>
        <issuerCik>0000000000</issuerCik>
        <issuerName>Synthetic Test Co</issuerName>
        <issuerTradingSymbol>TEST</issuerTradingSymbol>
    </issuer>
    <reportingOwner>
        <reportingOwnerId><rptOwnerName>Test Insider</rptOwnerName></reportingOwnerId>
    </reportingOwner>
    <nonDerivativeTable>
        {SYNTHETIC_ROW.format(code="P", shares=900, direction="A")}
        {SYNTHETIC_ROW.format(code="S", shares=100, direction="D")}
    </nonDerivativeTable>
</ownershipDocument>"""


def main_trade(xml: str) -> PrimaryAction:
    return get_primary_action(parse_form4(xml, "a-1", FILING_DATE).transactions)


@pytest.mark.parametrize(
    ("fixture", "code", "shares", "total_value"),
    [
        (
            "form4_apple_0000320193_2026_svp_10b5_sale.xml",
            TransactionCode.S,
            "30002",
            "7660875.04",
        ),
        (
            "form4_tesla_1318605_2026_cfo_exercise_and_sale.xml",
            TransactionCode.S,
            "2264.5",
            "899076.6995",
        ),
        ("form4_multi_trade_1.xml", TransactionCode.M, "85", None),
    ],
    ids=["multi-lot sale", "exercise and sale", "priceless exercise"],
)
def test_main_trade_of_a_real_filing(fixture, code, shares, total_value):
    trade = main_trade((FIXTURES / fixture).read_text())

    assert trade.transaction_code == code
    assert trade.shares == Decimal(shares)
    assert trade.total_value == (None if total_value is None else Decimal(total_value))


def test_purchase_and_sale_picks_the_larger_side_and_flags_it():
    trade = main_trade(SYNTHETIC_PURCHASE_AND_SALE)

    assert trade.transaction_code == TransactionCode.P
    assert trade.total_value == Decimal(9000)
    assert trade.mixed_direction is True
