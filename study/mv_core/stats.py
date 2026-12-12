"""统计检验（RESEARCH_PLAN §3/§6，一字不改）：滚动扩展分位、20 日事件间距、
三项检验 + Bonferroni、区块自助法稳健性。纯 Python 实现，无第三方依赖。"""
import math
import random

BONFERRONI_ALPHA = 0.05 / 3.0
EXTREME_PCT = 0.90          # 前 10% 极端区间
MIN_EVENTS = 10             # 有效独立事件下限（仅极端事件检验）
SPEARMAN_MIN_PAIRS = 30     # Spearman 检验的有效配对样本下限（预案：非事件门槛）
EVENT_SPACING = 20          # 事件最小间隔（交易日）
OBSERVATION_DAYS = 60       # 前 60 交易日只观察
BLOCK_LEN = 20              # 区块自助法块长


def expanding_percentile(values):
    """第 i 日的分位 = values[0..i-1] 中 ≤ values[i] 的比例；首日 None（§6.3）。"""
    out = []
    hist = []
    for v in values:
        if v is None:
            out.append(None)
            continue
        out.append(None if not hist else sum(1 for h in hist if h <= v) / len(hist))
        hist.append(v)
    return out


def extreme_events(dates, values, side):
    """side="high": 值进前 10% 高位；side="low": 前 10% 低位。返回 [{date, pct}]，
    前 60 个交易日不判定（§6.2）。"""
    pcts = expanding_percentile(values)
    ev = []
    for i, (d, v, p) in enumerate(zip(dates, values, pcts)):
        if p is None or i < OBSERVATION_DAYS:
            continue
        hit = (side == "high" and p >= EXTREME_PCT) or (side == "low" and p <= 1 - EXTREME_PCT)
        if hit:
            ev.append({"date": d, "pct": round(p, 4)})
    return ev


def spacing_filter(events, dates, min_gap=EVENT_SPACING):
    """按时间序取间隔 ≥ min_gap 交易日的独立事件（§6.4）。"""
    idx = {d: i for i, d in enumerate(dates)}
    picked, last = [], -10**9
    for e in events:
        i = idx.get(e["date"], -1)
        if i - last >= min_gap:
            picked.append(e)
            last = i
    return picked


# ---- 纯 Python 的 t 分布双侧 p 值（Welch） ----
def _betacf(a, b, x):
    MAXIT, EPS, FPMIN = 200, 3e-14, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    if abs(d) < FPMIN: d = FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN: d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN: c = FPMIN
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN: d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN: c = FPMIN
        d = 1.0 / d
        de = d * c
        h *= de
        if abs(de - 1.0) < EPS:
            break
    return h


def _betai(a, b, x):
    if x <= 0: return 0.0
    if x >= 1: return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                  + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def t_p_value(t, df):
    """双侧 p 值：p = I_{df/(df+t^2)}(df/2, 1/2)"""
    if df <= 0: return None
    x = df / (df + t * t)
    return max(0.0, min(1.0, _betai(df / 2.0, 0.5, x)))


def welch_t(sample, rest):
    """Welch 双样本 t 检验（双侧）。返回 {n1, n2, mean1, mean2, diff, t, df, p}。"""
    n1, n2 = len(sample), len(rest)
    if n1 < 2 or n2 < 2:
        return {"n1": n1, "n2": n2, "p": None}
    m1, m2 = sum(sample) / n1, sum(rest) / n2
    v1 = sum((x - m1) ** 2 for x in sample) / (n1 - 1)
    v2 = sum((x - m2) ** 2 for x in rest) / (n2 - 1)
    se2 = v1 / n1 + v2 / n2
    if se2 <= 0:
        return {"n1": n1, "n2": n2, "mean1": m1, "mean2": m2, "diff": m1 - m2, "p": None}
    t = (m1 - m2) / math.sqrt(se2)
    df = se2 ** 2 / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
    return {"n1": n1, "n2": n2, "mean1": round(m1, 6), "mean2": round(m2, 6),
            "diff": round(m1 - m2, 6), "t": round(t, 4), "df": round(df, 1),
            "p": t_p_value(t, df)}


def _ranks(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            r[order[k]] = avg
        i = j + 1
    return r


def spearman(xs, ys):
    """Spearman 秩相关 + 双侧 p（t 近似）。返回 {n, r, p}。"""
    pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pairs)
    if n < 3:
        return {"n": n, "r": None, "p": None}
    rx, ry = _ranks([p[0] for p in pairs]), _ranks([p[1] for p in pairs])
    mx, my = sum(rx) / n, sum(ry) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sxx = sum((a - mx) ** 2 for a in rx)
    syy = sum((b - my) ** 2 for b in ry)
    if sxx <= 0 or syy <= 0:
        return {"n": n, "r": None, "p": None}
    r = sxy / math.sqrt(sxx * syy)
    if abs(r) >= 1.0:
        return {"n": n, "r": round(r, 4), "p": 0.0}
    t = r * math.sqrt((n - 2) / (1 - r * r))
    return {"n": n, "r": round(r, 4), "p": t_p_value(t, n - 2)}


def block_bootstrap_p(dates, values, event_dates, alternative, reps=1000, seed=20261212):
    """区块自助法（审查整改 5）：基于真实时间顺序的日度序列做 20 交易日循环块
    重采样，事件标签与收益配对关系随位置保持。dates/values 为完整对齐序列
    （含事件日与非事件日），event_dates 为事件集合。
    alternative="greater"/"less"。返回重采样稳健性指标（非正式检验 p 值，
    正式显著性仍以 Welch t 双侧 p + Bonferroni 判定，P1-4）。"""
    import statistics
    n = len(dates)
    idx = {d: i for i, d in enumerate(dates)}
    # P1-4：未完成 20 日收益（None）的记录剔除出本次重采样，不整体判空
    valid_pos = [i for i, v in enumerate(values) if v is not None]
    ev_set = set(idx[d] for d in event_dates if d in idx) & set(valid_pos)
    if not ev_set or len(valid_pos) < BLOCK_LEN + 2:
        return None
    pos_list = valid_pos                     # 保持真实时间顺序
    val_map = {i: values[i] for i in valid_pos}

    m = len(pos_list)

    def _diff(positions):
        ev = [val_map[p] for p in positions if p in ev_set]
        rest = [val_map[p] for p in positions if p not in ev_set]
        if not ev or not rest:
            return None
        return statistics.mean(ev) - statistics.mean(rest)

    rng = random.Random(seed)
    count = 0
    for _ in range(reps):
        picks = []
        while len(picks) < m:
            b = rng.randrange(m)
            picks.extend(pos_list[(b + k) % m] for k in range(BLOCK_LEN))
        d = _diff(picks[:m])
        if d is None:
            continue
        if alternative == "greater" and d <= 0:
            count += 1
        elif alternative == "less" and d >= 0:
            count += 1
    return round(count / reps, 4)


def verdict_with_gate(p, n_events):
    """审查整改 3：有效独立事件 < 10 → 一律 insufficient/observing，
    不得凭 p 值提前宣布有效，也不得因样本不足宣布无效。"""
    if n_events < MIN_EVENTS:
        return "insufficient"
    return "pass" if (p is not None and p < BONFERRONI_ALPHA) else "fail"
