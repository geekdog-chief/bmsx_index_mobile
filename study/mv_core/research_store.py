"""研究原始数据留存 + 采集覆盖台账（四轮整改 P0-1/P0-2）。

- research_posts.jsonl：原子重写保存，只存研究字段
  （id/platform/sourceCode/publishTime/title），按 id 去重，保留 >=40 自然日。
- research_coverage.json：每平台每日采集完整性状态（ok/partial）。
  "成功采集但零帖子"记 ok——零帖不等于采集失败；"采集失败/分页触顶无法
  确认完整"记 partial。15 天窗口按覆盖台账判断，不按帖子数推断。
评分仍从现有 STORE 读取，不复制不修改原评分库。不新增数据库。
"""
import datetime as dt
import json
import os
import tempfile
from pathlib import Path

KEEP_DAYS = 40
FIELDS = ("id", "platform", "sourceCode", "publishTime", "title")
FULL_STATUSES = ("third_trading_day_reached", "source_exhausted_before_third_trading_day",
                 "third_day_reached", "non_chronological_hot_feed", "full")


def _atomic_write_json(obj, path):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".rs_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False)
        os.replace(tmp, str(p))
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise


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


def load_coverage(path):
    p = Path(path)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def merge_from_cache(records, coverage, cache, today=None):
    """cache -> 留存记录 + 覆盖台账。返回新增帖子数。

    覆盖判定：源未触顶且状态属"完整" -> 该源当日 ok；任一平台当日有 ok 源
    即该 (platform,day) 覆盖有效（零帖日也算）。capHit 或 partial 状态 ->
    partial（不证明完整）。ok 优先，partial 不降级已有 ok。"""
    from .loaders import iter_posts
    added = 0
    for key, src in cache.items():
        if not isinstance(src, dict):
            continue
        plat = str(src.get("platform") or "").lower()
        if not plat:
            for p in ("ths", "eastmoney", "sina", "taoguba"):
                if str(key).startswith(p):
                    plat = p
                    break
        fdate = str(src.get("fetchedAt", ""))[:10]
        if plat and fdate:
            status = str(src.get("coverageStatus", ""))
            cap = bool(src.get("capHit"))
            day_ok = (not cap) and (status in FULL_STATUSES or status == "")
            cov = coverage.setdefault(plat, {})
            if day_ok:
                cov[fdate] = "ok"
            else:
                cov.setdefault(fdate, "partial")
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


def prune(records, coverage, today=None):
    today = today or dt.date.today()
    cutoff = (today - dt.timedelta(days=KEEP_DAYS)).isoformat()
    n0 = len(records)
    for pid in [k for k, v in records.items() if str(v.get("publishTime", ""))[:10] < cutoff]:
        del records[pid]
    removed = n0 - len(records)
    for plat in list(coverage):
        for d in [d for d in coverage[plat] if d < cutoff]:
            del coverage[plat][d]
    return removed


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


def sync(cache, posts_path, coverage_path=None, today=None):
    """merge + prune + save，返回 (added, removed)。"""
    records = load_records(posts_path)
    coverage = load_coverage(coverage_path) if coverage_path else {}
    added = merge_from_cache(records, coverage, cache, today)
    removed = prune(records, coverage, today)
    if added or removed:
        save(records, posts_path)
    if coverage_path:
        _atomic_write_json(coverage, coverage_path)
    return added, removed


def load_window(path, obs_date, window_days=15):
    from .windows import window_start
    lo = window_start(obs_date)
    return [r for r in load_records(path).values()
            if lo <= str(r.get("publishTime", ""))[:10] <= obs_date]


def covered_days(coverage, platform, obs_date, window_days=15):
    """该平台在窗口内覆盖有效（ok）的自然日列表。"""
    from .windows import window_start
    lo = window_start(obs_date)
    return sorted(d for d, s in (coverage.get(platform) or {}).items()
                  if s == "ok" and lo <= d <= obs_date)
