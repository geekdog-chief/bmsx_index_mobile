"""严格 15 自然日窗口 + 观察日时刻截断（规范 4.2/5.2，无未来函数）。"""
import datetime as _dt

WINDOW_DAYS = 15          # 严格 15 自然日，禁用 30/60/全期兜底
OBS_CUTOFF = "T15:40:00"  # 情绪快照形成时刻：T 日帖子只取此刻之前


def window_start(obs_date):
    """观察日 T 的窗口起点（含）：T-14 自然日。"""
    d = _dt.date.fromisoformat(obs_date) - _dt.timedelta(days=WINDOW_DAYS - 1)
    return d.isoformat()


def in_window(publish_time, obs_date):
    """publish_time(ISO) 是否属于观察日 T 的严格 15 自然日观察窗。

    条件：publish_date ∈ [T-14, T] 且 publish_time ≤ T 15:40（时刻截断）。
    """
    if not isinstance(publish_time, str) or len(publish_time) < 10:
        return False
    day = publish_time[:10]
    if day < window_start(obs_date) or day > obs_date:
        return False
    return publish_time[:19] <= obs_date + "T" + OBS_CUTOFF[1:]
