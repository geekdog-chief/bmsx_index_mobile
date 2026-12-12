"""研究原始数据留存 + 采集覆盖台账（五轮整改 P0-1/P0-2）。

- research_posts.jsonl：原子重写，只存研究字段，按 id 去重，保留 >=40 自然日。
  任何运行都保证文件存在（含零新增场景），支持断点续跑。
- research_coverage.json：每平台每日覆盖状态，独立保存，不依赖 JSONL。
  判定规则（严格白名单）：源状态属于 OK_STATUSES 且未触顶才算该源成功；
  空/未知/capHit/热帖流(non_chronological_hot_feed)全部算失败；
  平台当日覆盖 = 该平台当日所有有记录的源全部成功才记 ok，任一失败记 partial；
  零帖成功日 = 有效覆盖。绝不因单源成功宣布平台完整。
评分仍从现有 STORE 读取。不新增数据库。
"""
import datetime as dt
import json
import os
import tempfile
from pathlib import Path

KEEP_DAYS = 40
FIELDS = ("id", "platform", "sourceCode", "publishTime", "title")
OK_STATUSES = ("third_trading_day_reached", "source_exhausted_before_third_trading_day",
               "third_day_reached")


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
    """cache -> 留存记录 + 覆盖台账。返回新增帖子数。"""
    from .loaders import iter_posts
    added = 0
    day_sources = {}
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
        if not (plat and fdate):
            continue
        status = str(src.get("coverageStatus", ""))
        cap = bool(src.get("capHit"))
        ok = (not cap) and status in OK_STATUSES
        ds = day_sources.setdefault((plat, fdate), {"ok": 0, "fail": 0})
        ds["ok" if ok else "fail"] += 1
    for (plat, fdate), ds in day_sources.items():
        cov = coverage.setdefault(plat, {})
        if ds["fail"] == 0 and ds["ok"] > 0:
            cov[fdate] = "ok"
        else:
            cov[fdate] = "partial"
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
    """merge + prune + 保存。P0-1：无论是否有新增，两个文件都保证落盘。"""
    records = load_records(posts_path)
    coverage = load_coverage(coverage_path) if coverage_path else {}
    added = merge_from_cache(records, coverage, cache, today)
    removed = prune(records, coverage, today)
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
    from .windows import window_start
    lo = window_start(obs_date)
    return sorted(d for d, s in (coverage.get(platform) or {}).items()
                  if s == "ok" and lo <= d <= obs_date)
