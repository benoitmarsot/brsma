# Author: benoitmarsot

from datetime import date, timedelta
from fractions import Fraction


def apportion[T](total: int, weights: list[tuple[T, Fraction]]) -> dict[T, int]:
    weight_sum = sum((weight for _, weight in weights), Fraction())
    return round_shares(total, [(key, total * weight / weight_sum) for key, weight in weights])


def round_shares[T](total: int, ideal: list[tuple[T, Fraction]]) -> dict[T, int]:
    rounded = {key: int(share) for key, share in ideal}
    remaining = total - sum(rounded.values())
    # Stable input order breaks ties; orders are sorted by account before allocation.
    for key, _ in sorted(ideal, key=lambda row: row[1] - rounded[row[0]], reverse=True)[:remaining]:
        rounded[key] += 1
    return rounded


def paper_settle_date(trade_date: date) -> date:
    settle = trade_date + timedelta(days=1)
    while settle.weekday() >= 5:
        settle += timedelta(days=1)
    return settle
