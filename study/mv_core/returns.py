"""前向收益计算（规范 4.2/4.3/5.3）：T+1 开盘买入，T+20 收盘卖出；未完成标 pending。"""
HORIZON_MAIN = 20
HORIZON_AUX = 5


def _row_map(rows):
    return {r[0]: (r[1], r[2]) for r in rows}


def forward_metrics(rows, signal_date):
    """返回 {r5, r20, r20_max, r20_min, status} 或 None（signal 不在行情交易日里）。

    status: "complete"（T+20 收盘已存在）/ "pending"。同标的买卖同一后复权口径。
    """
    dates = [r[0] for r in rows]
    if signal_date not in dates:
        return None
    i = dates.index(signal_date)
    n_after = len(dates) - 1 - i
    if n_after < 1:
        return None
    o1 = rows[i + 1][1]                       # T+1 开盘价
    def _g(j):
        return rows[i + j][2] / o1 - 1.0
    out = {"r5": None, "r20": None, "r20_max": None, "r20_min": None,
           "status": "pending" if n_after < HORIZON_MAIN else "complete"}
    if n_after >= HORIZON_AUX:
        out["r5"] = round(_g(HORIZON_AUX), 6)
    if n_after >= HORIZON_MAIN:
        path = [_g(j) for j in range(1, HORIZON_MAIN + 1)]
        out["r20"] = round(path[-1], 6)
        out["r20_max"] = round(max(path), 6)
        out["r20_min"] = round(min(path), 6)
    return out
