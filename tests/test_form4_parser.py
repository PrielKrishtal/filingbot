from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from core.schemas.enums import AcquiredDisposed, TransactionCode
from ingestion.form4_parser import UnsupportedFiling, parse_form4

FIXTURES = Path(__file__).parent / "fixtures"

ACCESSION = "0001234567-26-000001"
FILING_DATE = datetime(2026, 3, 31, tzinfo=timezone.utc)


def load(filename: str) -> str:
    return (FIXTURES / filename).read_text()


def test_parse_tesla_option_exercise():
    filing = parse_form4(load("form4_tesla_1318605_2026_purchase.xml"), ACCESSION, FILING_DATE)

    assert filing.issuer_name == "Tesla, Inc."
    assert filing.issuer_ticker == "TSLA"
    assert filing.issuer_cik == "0001318605"
    assert filing.insider_name == "Zhu Xiaotong"
    assert filing.insider_title == "SVP"
    assert filing.is_10b5_1 is False

    assert len(filing.transactions) == 1
    row = filing.transactions[0]
    assert row.row_index == 0
    assert row.transaction_date == date(2026, 3, 31)
    assert row.transaction_code == TransactionCode.M
    assert row.acquired_disposed == AcquiredDisposed.ACQUIRED
    assert row.shares == Decimal(20000)
    assert row.price_per_share == Decimal("20.57")
    assert row.shares_owned_after == Decimal(20000)


def test_parse_apple_10b5_sale_reads_every_row():
    filing = parse_form4(load("form4_apple_0000320193_2026_svp_10b5_sale.xml"), ACCESSION, FILING_DATE)

    assert filing.issuer_name == "Apple Inc."
    assert filing.issuer_ticker == "AAPL"
    assert filing.is_10b5_1 is True

    codes = [row.transaction_code for row in filing.transactions]
    assert codes == [TransactionCode.M, TransactionCode.F, TransactionCode.S, TransactionCode.S]
    assert [row.row_index for row in filing.transactions] == [0, 1, 2, 3]


def test_each_row_reads_its_own_values():
    filing = parse_form4(load("form4_apple_0000320193_2026_svp_10b5_sale.xml"), ACCESSION, FILING_DATE)

    first_sale = filing.transactions[2]
    second_sale = filing.transactions[3]

    assert first_sale.shares == Decimal(20338)
    assert first_sale.price_per_share == Decimal("255.12")
    assert first_sale.shares_owned_after == Decimal(146474)

    assert second_sale.shares == Decimal(9664)
    assert second_sale.price_per_share == Decimal("255.82")
    assert second_sale.shares_owned_after == Decimal(136810)


def test_parse_tesla_cfo_exercise_and_sale():
    filing = parse_form4(load("form4_tesla_1318605_2026_cfo_exercise_and_sale.xml"), ACCESSION, FILING_DATE)

    assert filing.issuer_name == "Tesla, Inc."
    assert filing.insider_name == "Taneja Vaibhav"
    assert filing.insider_title == "Chief Financial Officer"

    assert len(filing.transactions) == 2
    exercise = filing.transactions[0]
    sale = filing.transactions[1]

    assert exercise.transaction_code == TransactionCode.M
    assert exercise.shares == Decimal(6538)

    assert sale.transaction_code == TransactionCode.S
    assert sale.acquired_disposed == AcquiredDisposed.DISPOSED
    assert sale.shares == Decimal("2264.5")
    assert sale.price_per_share == Decimal("397.031")


def test_parse_microsoft_tax_withholding():
    filing = parse_form4(load("form4_microsoft_0000789019_2026_evp_tax_withholding.xml"), ACCESSION, FILING_DATE)

    assert filing.issuer_name == "MICROSOFT CORP"
    assert filing.issuer_ticker == "MSFT"
    assert filing.is_10b5_1 is False

    row = filing.transactions[0]
    assert row.transaction_code == TransactionCode.F
    assert row.shares == Decimal("31.095")
    assert row.price_per_share == Decimal("395.55")
    assert row.shares_owned_after == Decimal("48576.5643")


def test_footnote_only_price_is_none():
    filing = parse_form4(load("form4_multi_trade_1.xml"), ACCESSION, FILING_DATE)

    row = filing.transactions[0]
    assert row.transaction_code == TransactionCode.M
    assert row.price_per_share is None
    assert row.shares_owned_after == Decimal(2682)


def test_accession_and_date_passed_through():
    filing = parse_form4(load("form4_tesla_1318605_2026_purchase.xml"), ACCESSION, FILING_DATE)

    assert filing.accession_number == ACCESSION
    assert filing.filing_date == FILING_DATE


ROW_TEMPLATE = """
        <nonDerivativeTransaction>
            <transactionDate><value>2026-04-01</value></transactionDate>
            <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
            <transactionAmounts>
                <transactionShares><value>{shares}</value></transactionShares>
                <transactionPricePerShare><value>10</value></transactionPricePerShare>
                <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
            </transactionAmounts>
            <postTransactionAmounts>
                <sharesOwnedFollowingTransaction><value>1000</value></sharesOwnedFollowingTransaction>
            </postTransactionAmounts>
        </nonDerivativeTransaction>"""


def build_xml(share_amounts: list[str]) -> str:
    rows = ""
    for shares in share_amounts:
        rows += ROW_TEMPLATE.format(shares=shares)

    return f"""<ownershipDocument>
    <issuer>
        <issuerCik>0001318605</issuerCik>
        <issuerName>Tesla, Inc.</issuerName>
        <issuerTradingSymbol>TSLA</issuerTradingSymbol>
    </issuer>
    <reportingOwner>
        <reportingOwnerId><rptOwnerName>Test Insider</rptOwnerName></reportingOwnerId>
    </reportingOwner>
    <nonDerivativeTable>{rows}
    </nonDerivativeTable>
</ownershipDocument>"""


def test_transaction_date_with_utc_offset_is_accepted():
    xml = build_xml(["500"]).replace("2026-04-01", "2026-04-01-05:00")

    filing = parse_form4(xml, ACCESSION, FILING_DATE)

    assert filing.transactions[0].transaction_date == date(2026, 4, 1)


def test_zero_share_rows_are_skipped():
    filing = parse_form4(build_xml(["0", "500"]), ACCESSION, FILING_DATE)

    assert len(filing.transactions) == 1
    assert filing.transactions[0].shares == Decimal(500)
    assert filing.transactions[0].row_index == 1


def test_filing_with_only_zero_share_rows_is_skipped():
    with pytest.raises(UnsupportedFiling, match="0 shares"):
        parse_form4(build_xml(["0"]), ACCESSION, FILING_DATE)


DERIVATIVE_ONLY_XML = """<ownershipDocument>
    <issuer>
        <issuerCik>0001318605</issuerCik>
        <issuerName>Tesla, Inc.</issuerName>
        <issuerTradingSymbol>TSLA</issuerTradingSymbol>
    </issuer>
    <derivativeTable>
        <derivativeTransaction>
            <transactionCoding><transactionCode>A</transactionCode></transactionCoding>
        </derivativeTransaction>
    </derivativeTable>
</ownershipDocument>"""

NO_TICKER_XML = """<ownershipDocument>
    <issuer>
        <issuerCik>0001318605</issuerCik>
        <issuerName>Some Private Co</issuerName>
        <issuerTradingSymbol>N/A</issuerTradingSymbol>
    </issuer>
    <nonDerivativeTable>
        <nonDerivativeTransaction>
            <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
        </nonDerivativeTransaction>
    </nonDerivativeTable>
</ownershipDocument>"""


def test_derivative_only_filing_is_skipped_not_an_error():
    with pytest.raises(UnsupportedFiling, match="derivative-only"):
        parse_form4(DERIVATIVE_ONLY_XML, ACCESSION, FILING_DATE)


def test_unusable_ticker_is_skipped_not_an_error():
    with pytest.raises(UnsupportedFiling, match="unusable ticker"):
        parse_form4(NO_TICKER_XML, ACCESSION, FILING_DATE)
