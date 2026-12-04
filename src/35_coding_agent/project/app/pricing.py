"""计算报名费用：按人数确定团体折扣，再把合计四舍五入到分。"""

# 团体折扣：达到人数门槛后按比例收费（0.85 表示八五折），门槛从高到低匹配
DISCOUNT_TIERS = ((5, 0.85), (3, 0.90))


def discount_rate(participants: int) -> float:
    """返回 0 到 1 之间的收费比例；未达到任何门槛时为 1.0（原价）。"""
    for x, rate in DISCOUNT_TIERS:
        if participants >= x:
            return rate
    return 1.0


def total_fee(unit_price: float, participants: int, rate: float) -> float:
    """费用 = 单价 × 人数 × 折扣比例，结果四舍五入到分。"""
    return round(unit_price * participants * rate, 2)
