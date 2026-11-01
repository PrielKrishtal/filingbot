from decimal import Decimal

from core.schemas.enums import AcquiredDisposed, TransactionCode
from core.schemas.filing import PrimaryAction, TransactionRow

BUY = (TransactionCode.P, AcquiredDisposed.ACQUIRED)
SELL = (TransactionCode.S, AcquiredDisposed.DISPOSED)

CODE_RANK = {TransactionCode.P: 0, TransactionCode.S: 1}
OTHER_RANK = 2


def get_primary_action(transactions: list[TransactionRow]) -> PrimaryAction:
    if not transactions:
        raise ValueError("a filing needs at least one transaction row")

    groups = _group_by_action(transactions)

    summaries = {}
    for action, rows in groups.items():
        summaries[action] = _summarize_group(rows)

    if BUY in summaries and SELL in summaries:
        return _pick_larger_by_value(summaries[BUY], summaries[SELL])

    return _pick_most_important(list(summaries.values()))


def _group_by_action(
    transactions: list[TransactionRow],
) -> dict[tuple[TransactionCode, AcquiredDisposed], list[TransactionRow]]:
    groups = {}
    for row in transactions:
        action = (row.transaction_code, row.acquired_disposed)
        if action not in groups:
            groups[action] = []
        groups[action].append(row)
    return groups


def _summarize_group(rows: list[TransactionRow]) -> PrimaryAction:
    total_shares = Decimal(0)
    priced_shares = Decimal(0)
    priced_value = Decimal(0)
    last_row = rows[0]

    for row in rows:
        total_shares += row.shares
        if row.price_per_share is not None:
            priced_shares += row.shares
            priced_value += row.shares * row.price_per_share
        if row.row_index > last_row.row_index:
            last_row = row

    if priced_shares > 0:
        total_value = priced_value
        avg_price = priced_value / priced_shares
    else:
        total_value = None
        avg_price = None

    return PrimaryAction(
        transaction_code=rows[0].transaction_code,
        acquired_disposed=rows[0].acquired_disposed,
        shares=total_shares,
        total_value=total_value,
        avg_price=avg_price,
        shares_owned_after=last_row.shares_owned_after,
    )


def _pick_larger_by_value(buy: PrimaryAction, sell: PrimaryAction) -> PrimaryAction:
    buy_value = buy.total_value or Decimal(0)
    sell_value = sell.total_value or Decimal(0)
    larger = buy if buy_value >= sell_value else sell
    return larger.model_copy(update={"mixed_direction": True})


def _pick_most_important(summaries: list[PrimaryAction]) -> PrimaryAction:
    best = summaries[0]
    for candidate in summaries[1:]:
        if _is_more_important(candidate, best):
            best = candidate
    return best


def _is_more_important(candidate: PrimaryAction, best: PrimaryAction) -> bool:
    candidate_rank = CODE_RANK.get(candidate.transaction_code, OTHER_RANK)
    best_rank = CODE_RANK.get(best.transaction_code, OTHER_RANK)
    if candidate_rank != best_rank:
        return candidate_rank < best_rank
    return candidate.shares > best.shares
