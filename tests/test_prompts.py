"""Tests what the classifier is told about multi-row and unpriced filings."""

from datetime import datetime, timezone
from pathlib import Path

from core.primary_action import get_primary_action
from core.schemas.filing import InsiderFiling, InsiderHistory
from ingestion.form4_parser import parse_form4
from workers.classification.prompts import build_user_prompt

FIXTURES = Path(__file__).parent / "fixtures"
FILED = datetime(2026, 3, 31, tzinfo=timezone.utc)
NO_HISTORY = InsiderHistory(is_first_purchase_after_sales=False)


def parsed(fixture: str) -> InsiderFiling:
    return parse_form4((FIXTURES / fixture).read_text(), "a-1", FILED)


def prompt_for(filing: InsiderFiling) -> str:
    return build_user_prompt(
        filing, NO_HISTORY, get_primary_action(filing.transactions)
    )


def test_lists_every_row_under_the_main_transaction():
    prompt = prompt_for(parsed("form4_apple_0000320193_2026_svp_10b5_sale.xml"))

    assert "Main transaction: S disposed, 30002 shares at $255.35" in prompt
    assert prompt.count("\n- S disposed") == 2
    assert "- M acquired, 64317 shares (price not reported)" in prompt


def test_unreported_values_are_written_in_words():
    prompt = prompt_for(parsed("form4_multi_trade_1.xml"))

    assert "85 shares (price not reported)" in prompt
    assert "None" not in prompt


def test_long_filings_are_cut_after_ten_rows():
    filing = parsed("form4_multi_trade_1.xml")
    row = filing.transactions[0]
    filing.transactions = [
        row.model_copy(update={"row_index": index}) for index in range(12)
    ]

    prompt = prompt_for(filing)

    assert prompt.count("\n- M acquired") == 10
    assert "- and 2 more" in prompt
