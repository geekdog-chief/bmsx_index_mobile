"""研究原始数据留存（审查 P0-1）：追加式 JSONL，只存研究所需字段
（id/platform/sourceCode/publishTime/title），按帖子 id 去重，保留 ≥40 自然日。
评分仍从现有 STORE 读取，不复制不修改原评分库。不新增数据库。"""
import datetime as dt
import json
import os
import tempfile
from pathlib import Path

KEEP_DAYS = 40
FIELDS = ("id", "platform", "sourceCode", "publishTime", "title")


def load_records(path):
    p = Path(path)
    out = {}
    if not p.exists():
        return out
    with p.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("id"):
                out[str(rec["id"])] = rec
    return out


def merge_from_cache(records, cache, today=None):
    """把 cache 中研究字段齐全的帖子并入 records（按 id 去重）。
    返回新增数量。只存 FIELDS，不含正文。"""
    from .loaders import iter_posts
    added = 0
    for _key, plat, post in iter_posts(cache):
        pid = post.get("id")
        pt = post.get("publishTime")
        if pid is None or not pt:
            continue
        rec = {"id": str(pid), "platform": plat or "",
               "sourceCode": str(post.get("sourceCode", "")),
               "publishTime": str(pt), "title": str(post.get("title", ""))[:200]}
        if rec["id"] not in records:
            records[rec["id"]] = rec
            added += 1
    return added


def prune(records, today=None):
    """丢弃 publishTime 早于 today-KEEP_DAYS 的记录（15 日窗 + 余量）。返回删除数。"""
    today = today or dt.date.today()
    cutoff = (today - dt.timedelta(days=KEEP_DAYS)).isoformat()
    old = len(records)
    for pid in [k for k, v in records.items() if str(v.get("publishTime", ""))[:10] < cutoff]:
        del records[pid]
    return old - len(records)


def save(records, path):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".rs_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for rec in sorted(records.values(), key=lambda r: r.get("publishTime", "")):
                fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + chr(10))
        os.replace(tmp, str(p))
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def sync(cache, path, today=None):
    """merge + prune + save，返回 (added, removed)。"""
    records = load_records(path)
    added = merge_from_cache(records, cache, today)
    removed = prune(records, today)
    if added or removed:
        save(records, path)
    return added, removed


def load_window(path, obs_date, window_days=15):
    """取 [obs_date-(window_days-1), obs_date] 窗内记录（与 emotion.windows 同口径）。"""
    from .windows import window_start
    lo = window_start(obs_date)
    return [r for r in load_records(path).values()
            if lo <= str(r.get("publishTime", ""))[:10] <= obs_date]
