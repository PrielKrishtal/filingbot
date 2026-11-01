from datetime import date
from decimal import Decimal

import pytest

from core.primary_action import get_primary_action
from core.schemas.enums import AcquiredDisposed, TransactionCode
from core.schemas.filing import TransactionRow

ACQUIRED = AcquiredDisposed.ACQUIRED
DISPOSED = AcquiredDisposed.DISPOSED


def make_row(
    row_index: int,
    code: TransactionCode,
    direction: AcquiredDisposed,
    shares: str,
    price: str | None = None,
    owned_after: str | None = None,
) -> TransactionRow:
    return TransactionRow(
        row_index=row_index,
        transaction_date=date(2026, 4, 1),
        transaction_code=code,
        acquired_disposed=direction,
        shares=shares,
        price_per_share=price,
        shares_owned_after=owned_after,
    )


def test_empty_list_raises():
    with pytest.raises(ValueError):
        get_primary_action([])


def test_apple_multi_lot_sale_is_summed():
    rows = [
        make_row(0, TransactionCode.M, ACQUIRED, "64317", None, "201127"),
        make_row(1, TransactionCode.F, DISPOSED, "34315", "255.63", "166812"),
        make_row(2, TransactionCode.S, DISPOSED, "20338", "255.12", "146474"),
        make_row(3, TransactionCode.S, DISPOSED, "9664", "255.82", "136810"),
    ]

    action = get_primary_action(rows)

    assert action.transaction_code == TransactionCode.S
    assert action.shares == Decimal(30002)
    assert action.total_value == Decimal("7660875.04")
    assert action.avg_price == Decimal("7660875.04") / Decimal(30002)
    assert action.shares_owned_after == Decimal(136810)
    assert action.mixed_direction is False


def test_tesla_sale_beats_bigger_option_exercise():
    rows = [
        make_row(0, TransactionCode.M, ACQUIRED, "6538", "0.0", "20371"),
        make_row(1, TransactionCode.S, DISPOSED, "2264.5", "397.031", "18106.5"),
    ]

    action = get_primary_action(rows)

    assert action.transaction_code == TransactionCode.S
    assert action.shares == Decimal("2264.5")
    assert action.total_value == Decimal("899076.6995")
    assert action.avg_price == Decimal("397.031")
    assert action.shares_owned_after == Decimal("18106.5")


def test_unpriced_exercise_has_no_value():
    rows = [make_row(0, TransactionCode.M, ACQUIRED, "85", None, "2682")]

    action = get_primary_action(rows)

    assert action.transaction_code == TransactionCode.M
    assert action.shares == Decimal(85)
    assert action.total_value is None
    assert action.avg_price is None
    assert action.shares_owned_after == Decimal(2682)


def test_avg_price_ignores_unpriced_rows():
    rows = [
        make_row(0, TransactionCode.S, DISPOSED, "30", "10"),
        make_row(1, TransactionCode.S, DISPOSED, "20", None),
    ]

    action = get_primary_action(rows)

    assert action.shares == Decimal(50)
    assert action.total_value == Decimal(300)
    assert action.avg_price == Decimal(10)


def test_holdings_come_from_the_last_row_even_out_of_order():
    rows = [
        make_row(3, TransactionCode.S, DISPOSED, "20", "12", "510"),
        make_row(2, TransactionCode.S, DISPOSED, "30", "10", "530"),
    ]

    assert get_primary_action(rows).shares_owned_after == Decimal(510)


def test_purchase_beats_bigger_non_sale_action():
    rows = [
        make_row(0, TransactionCode.M, ACQUIRED, "10000", None, "10000"),
        make_row(1, TransactionCode.P, ACQUIRED, "10", "50", "10010"),
    ]

    action = get_primary_action(rows)

    assert action.transaction_code == TransactionCode.P
    assert action.mixed_direction is False


def test_same_rank_picks_more_shares():
    rows = [
        make_row(0, TransactionCode.F, DISPOSED, "40", "10"),
        make_row(1, TransactionCode.M, ACQUIRED, "100"),
    ]

    assert get_primary_action(rows).transaction_code == TransactionCode.M


def test_mixed_buy_and_sell_picks_larger_value():
    rows = [
        make_row(0, TransactionCode.P, ACQUIRED, "1000", "10"),
        make_row(1, TransactionCode.S, DISPOSED, "50000", "10"),
    ]

    action = get_primary_action(rows)

    assert action.transaction_code == TransactionCode.S
    assert action.mixed_direction is True


def test_mixed_tie_goes_to_buy():
    rows = [
        make_row(0, TransactionCode.P, ACQUIRED, "1000", "10"),
        make_row(1, TransactionCode.S, DISPOSED, "1000", "10"),
    ]

    action = get_primary_action(rows)

    assert action.transaction_code == TransactionCode.P
    assert action.mixed_direction is True


def test_mixed_unpriced_side_counts_as_zero():
    rows = [
        make_row(0, TransactionCode.P, ACQUIRED, "1000", None),
        make_row(1, TransactionCode.S, DISPOSED, "10", "1"),
    ]

    action = get_primary_action(rows)

    assert action.transaction_code == TransactionCode.S
    assert action.mixed_direction is True
