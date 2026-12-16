from datetime import datetime

from lxml import etree

from core.schemas.filing import InsiderFiling, TransactionRow

UNUSABLE_TICKERS = {"", "N/A", "NONE"}


class UnsupportedFiling(Exception):
    """Raised for a valid Form 4 that deals with options(not stocks)/lacks ticker symbol"""


def xpath_text(root, path: str) -> str:
    matches = root.xpath(path)
    if not matches:
        raise ValueError(f"missing field: {path}")
    return matches[0]

def xpath_text_optional(root, path: str, default: str | None = "") -> str | None:
    matches = root.xpath(path)
    if not matches:
        return default
    return matches[0]


def xpath_bool(root, path: str, default: bool = False) -> bool:
    matches = root.xpath(path)
    if not matches:
        return default
    return matches[0] in ("true", "1")



def resolve_insider_title(root) -> str:
    if xpath_bool(root, "//isOfficer/text()"):
        return xpath_text_optional(root, "//officerTitle/text()", "Officer")
    if xpath_bool(root, "//isDirector/text()"):
        return "Director"
    if xpath_bool(root, "//isTenPercentOwner/text()"):
        return "10% Owner"
    if xpath_bool(root, "//isOther/text()"):
        return xpath_text_optional(root, "//otherText/text()", "Other")
    return "Unknown"


def parse_form4(xml_content: str, accession_number: str, filing_date: datetime) -> InsiderFiling:
    root = etree.fromstring(xml_content.encode())
    rows = root.xpath("//nonDerivativeTransaction")

    if not rows:
        raise UnsupportedFiling("derivative-only filing, no share transaction")

    ticker = xpath_text(root, "//issuerTradingSymbol/text()").strip().upper()
    if ticker in UNUSABLE_TICKERS:
        raise UnsupportedFiling(f"unusable ticker: {ticker!r}")

    parsed_transactions = []
    for index, row in enumerate(rows):
        current_transaction = TransactionRow(
            row_index=index,
            # SEC allows a UTC offset ("2026-12-15-05:00"); keep the calendar date.
            transaction_date=xpath_text(row, "transactionDate/value/text()")[:10],
            transaction_code=xpath_text(row, "transactionCoding/transactionCode/text()"),
            acquired_disposed=xpath_text(
                row, "transactionAmounts/transactionAcquiredDisposedCode/value/text()"
            ),
            shares=xpath_text(row, "transactionAmounts/transactionShares/value/text()"),
            price_per_share=xpath_text_optional(
                row, "transactionAmounts/transactionPricePerShare/value/text()", None
            ),
            shares_owned_after=xpath_text_optional(
                row, "postTransactionAmounts/sharesOwnedFollowingTransaction/value/text()", None
            ),
        )
        
        if current_transaction.shares == 0:
            continue

        parsed_transactions.append(current_transaction)

    if not parsed_transactions:
        raise UnsupportedFiling("Filing has 0 shares transaction")

    return InsiderFiling(
        accession_number= accession_number,
        filing_date = filing_date,
        issuer_name = xpath_text(root,"//issuerName/text()"),
        issuer_ticker = ticker,                                                                                                                                                                   
        issuer_cik = xpath_text(root,"//issuerCik/text()"),                                          
        insider_name = xpath_text(root,"//rptOwnerName/text()"),   
        insider_title = resolve_insider_title(root),
        is_10b5_1 = xpath_bool(root, "//aff10b5One/text()"),
        transactions = parsed_transactions
    )