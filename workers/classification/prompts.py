"""Prompts sent to the LLM that classifies a filing."""

from decimal import Decimal

from core.schemas.filing import (
    InsiderFiling,
    InsiderHistory,
    PrimaryAction,
    TransactionRow,
)

MAX_PROMPT_ROWS = 10

SYSTEM_PROMPT = """You are a financial filing analyst. You receive insider trading data
from a SEC Form 4 filing, plus that insider's trading history at the same company.
Classify whether this transaction signals insider confidence or is routine/administrative.

The main transaction is already chosen for you; classify that one. Several rows are normal
(price lots, or an exercise followed by a sale): use the other rows only as context.

Consider:
1. Transaction code — P=open-market purchase, S=open-market sale, M=option exercise (plan),
   X=in-the-money option exercise, O=out-of-the-money option exercise, C=derivative conversion,
   D=shares returned to the company, I=discretionary plan trade, J=other acquisition or disposition,
   K=equity swap, U=tendered in a takeover, V=voluntarily reported early, G=gift.
2. Insider title — CEO/CFO/COO/President carry the highest signal.
3. Dollar value — above $100K is notable, above $500K is very significant.
4. 10b5-1 flag — if set, this was pre-planned, lower signal.
5. History — a first purchase after a run of sales is a strong signal; routine repeated purchases are lower signal.

signal_strength must be one of: HIGH, MEDIUM, LOW, NOISE.
transaction_classification must be one of: voluntary_purchase, option_exercise, planned_sale, tax_disposition, gift, other.
"""


def build_user_prompt(
    filing: InsiderFiling, history: InsiderHistory, primary_action: PrimaryAction
) -> str:
    """Describe one filing and the insider's history for the classifier.

    Args:
        filing: The filing with its transaction rows.
        history: The insider's earlier filings at this company.
        primary_action: The filing's main trade.

    Returns:
        The user message. Unreported values are written in words, never as "None".
    """
    main = (
        f"{_describe_action(primary_action)}, {primary_action.shares} shares "
        f"{_describe_price(primary_action.avg_price)}"
    )
    if primary_action.total_value is not None:
        main += f", total ${primary_action.total_value:.2f}"
    if primary_action.mixed_direction:
        main += " (both buys and sells were filed; this is the larger side)"

    rows = [
        f"- {_describe_action(row)}, {row.shares} shares "
        f"{_describe_price(row.price_per_share)}"
        for row in filing.transactions[:MAX_PROMPT_ROWS]
    ]
    hidden_rows = len(filing.transactions) - len(rows)
    if hidden_rows:
        rows.append(f"- and {hidden_rows} more")

    days = history.days_since_last_trade
    days_text = "no earlier filing" if days is None else days
    largest = history.largest_prior_value
    largest_text = "not available" if largest is None else largest
    after_sales = history.is_first_purchase_after_sales
    return "\n".join(
        [
            f"Insider: {filing.insider_name}, {filing.insider_title}",
            f"Main transaction: {main}",
            "All transaction rows:",
            *rows,
            f"10b5-1 plan: {filing.is_10b5_1}",
            "",
            "History at this company:",
            f"- Prior filings: {history.total_prior_filings}",
            f"- Days since last trade: {days_text}",
            f"- Purchases in last 12 months: {history.purchase_count_12m}",
            f"- Sales in last 12 months: {history.sale_count_12m}",
            f"- Largest prior transaction value: {largest_text}",
            f"- First purchase after a run of sales: {after_sales}",
        ]
    )


def _describe_action(trade: PrimaryAction | TransactionRow) -> str:
    return f"{trade.transaction_code.value} {trade.acquired_disposed.name.lower()}"


def _describe_price(price: Decimal | None) -> str:
    return "(price not reported)" if price is None else f"at ${price:.2f}"


def build_corrective_prompt(previous_response: str, error: str) -> str:
    return f"""Your previous response did not match the required schema.

Your response was:
{previous_response}

Validation error:
{error}

Respond again with valid JSON matching the schema exactly.
"""
