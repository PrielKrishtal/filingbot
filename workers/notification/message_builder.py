from datetime import datetime
from decimal import Decimal
from html import escape

from core.database.models import Filing
from core.primary_action import get_primary_action
from core.schemas.enums import TransactionCode
from core.schemas.filing import PrimaryAction, TransactionRow

MARKER_BUY = "🟢"
MARKER_SELL = "🔴"
MARKER_NEUTRAL = "⚪"

EDGAR_FILING_INDEX_URL = (
    "https://www.sec.gov/Archives/edgar/data/"
    "{cik}/{accession_no_dashes}/{accession}-index.htm"
)

COMPACT_USD_UNITS = (
    (Decimal(1000000000), "B"),
    (Decimal(1000000), "M"),
    (Decimal(1000), "K"),
)


def build_alert_message(filing: Filing) -> str:
    """Format the Telegram alert for a classified filing.

    Args:
        filing: Stored filing with its transaction rows loaded.

    Returns:
        The message as Telegram HTML, describing the filing's main trade.

    Raises:
        ValueError: If the filing has no transaction rows.
    """
    rows = [TransactionRow.model_validate(row) for row in filing.transactions]
    trade = get_primary_action(rows)
    color_marker, action = describe_transaction(trade.transaction_code)
    preplanned_label = "Yes" if filing.is_10b5_1 else "No"

    headline = (
        f"{color_marker} <b>{filing.signal_strength.value} SIGNAL · "
        f"{escape(filing.issuer_ticker)}</b> — "
        f"{action} {format_headline_amount(trade)}"
    )

    lines = [
        headline,
        "",
        f"<b>{escape(filing.insider_name)}</b> — {escape(filing.insider_title)}",
        escape(filing.issuer_name),
        "",
        *build_trade_lines(action, trade, rows),
        f"Filed: {format_date(filing.filing_date)} · 10b5-1 plan: {preplanned_label}",
        "",
        "<b>Why it matters</b>",
        escape(filing.classification_reasoning),
        "",
        f'<a href="{escape(build_edgar_url(filing))}">View filing on SEC EDGAR →</a>',
    ]
    return "\n".join(lines)


def format_headline_amount(trade: PrimaryAction) -> str:
    """Return the trade's dollar value, or its share count if no price was filed."""
    if trade.total_value is None:
        return f"{format_shares(trade.shares)} shares"
    return format_compact_usd(trade.total_value)


def build_trade_lines(
    action: str, trade: PrimaryAction, rows: list[TransactionRow]
) -> list[str]:
    """Describe the main trade, leaving out whatever the filing did not report.

    Args:
        action: Label for the trade, such as "BUY".
        trade: The filing's main trade.
        rows: All transaction rows of the filing.

    Returns:
        The message lines for the trade.
    """
    price = (
        "(price not reported)"
        if trade.avg_price is None
        else f"@ ${trade.avg_price:,.2f}"
    )
    lines = [f"{action.capitalize()}: {format_shares(trade.shares)} shares {price}"]

    main_group = (trade.transaction_code, trade.acquired_disposed)
    other_count = sum(
        (row.transaction_code, row.acquired_disposed) != main_group for row in rows
    )
    if other_count:
        lines.append(f"Other transactions in this filing: {other_count}")
    if trade.mixed_direction:
        lines.append("Both buys and sells were filed; the larger side is shown.")
    if trade.shares_owned_after is not None:
        lines.append(
            f"Holdings after: {format_shares(trade.shares_owned_after)} shares"
        )
    return lines


def describe_transaction(code: TransactionCode) -> tuple[str, str]:
    match code:
        case TransactionCode.P:
            return (MARKER_BUY, "BUY")
        case TransactionCode.S:
            return (MARKER_SELL, "SELL")
        case TransactionCode.M | TransactionCode.O | TransactionCode.X:
            return (MARKER_NEUTRAL, "EXERCISE")
        case TransactionCode.A:
            return (MARKER_NEUTRAL, "AWARD")
        case TransactionCode.G:
            return (MARKER_NEUTRAL, "GIFT")
        case TransactionCode.F:
            return (MARKER_NEUTRAL, "WITHHOLD")
        case _:
            return (MARKER_NEUTRAL, "OTHER")


def format_compact_usd(value: Decimal) -> str:
    for threshold, suffix in COMPACT_USD_UNITS:
        if abs(value) >= threshold:
            return f"${value / threshold:,.1f}{suffix}"
    return f"${value:,.2f}"


def format_shares(shares: Decimal) -> str:
    if shares == shares.to_integral_value():
        return f"{shares:,.0f}"
    return f"{shares.normalize():,f}"


def format_date(moment: datetime) -> str:
    return f"{moment:%b} {moment.day}, {moment.year}"


def build_edgar_url(filing: Filing) -> str:
    return EDGAR_FILING_INDEX_URL.format(
        cik=int(filing.issuer_cik),
        accession_no_dashes=filing.accession_number.replace("-", ""),
        accession=filing.accession_number,
    )
