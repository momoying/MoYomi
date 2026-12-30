"""按整座货架保护蓝票和三档特惠黑碎的最低总价，不依赖遍历顺序。"""

from __future__ import annotations

from dataclasses import dataclass


ShelfKey = tuple[str, str, str]  # 账号、系统、登录区服
GOODS = ("蓝票", "黑碎1张", "黑碎2张", "黑碎3张")
TICKETS = {f"blue_ticket_{price}": price for price in (50, 60, 70, 80, 90)}


@dataclass(frozen=True)
class MerchantPlan:
    # 0 为蓝票，1、2、3 为对应张数的特惠黑碎。每档仅选一个来源。
    best: dict[int, tuple[int, ShelfKey]]
    refreshable: tuple[ShelfKey, ...]
    complete: bool


def rank_shelves(records: dict[ShelfKey, dict]) -> MerchantPlan:
    """未查的货架传空字典。部分完成时可判断当前货架，全部查完才安排回访。"""
    prices = {}
    available = set()
    complete = True
    for key, record in records.items():
        ticket = record.get("merchant_result")
        if ticket not in TICKETS and ticket not in ("unknown_price", "no_blue_ticket"):
            complete = False
            continue
        offers = {0: TICKETS[ticket]} if ticket in TICKETS else {}
        uncertain = ticket == "unknown_price"
        for shard in record.get("special_shards", ()):
            count, price = shard.get("count"), shard.get("price")
            if type(count) is not int or not 1 <= count <= 3 or type(price) is not int or not 10 <= price <= 999:
                uncertain = True
                continue
            offers[count] = min(price, offers.get(count, price))
        prices[key] = offers
        if record.get("refresh_state") == "available" and not uncertain:
            available.add(key)

    lowest = {}
    for offers in prices.values():
        for kind, price in offers.items():
            lowest[kind] = min(price, lowest.get(kind, price))

    # 四档只有 16 种覆盖组合。并列时先少占可刷货架，再少占总货架。
    # 同一货架能同时保住多档，逐档独立挑第一名可能白白损失刷新机会。
    covers = {0: (0, 0, ())}
    for key in sorted(prices):
        mask = sum(1 << kind for kind, price in prices[key].items() if price == lowest[kind])
        if not mask:
            continue
        for old, (cost, size, keys) in list(covers.items()):
            new = old | mask
            candidate = (cost + int(key in available), size + 1, keys + (key,))
            if new not in covers or candidate < covers[new]:
                covers[new] = candidate

    protected = covers[sum(1 << kind for kind in lowest)][2]
    best = {
        kind: (price, next(key for key in protected if prices[key].get(kind) == price))
        for kind, price in sorted(lowest.items())
    }
    return MerchantPlan(best, tuple(sorted(available.difference(protected))), complete)
