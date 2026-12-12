"""独立历史研究记录：按市场观察日 upsert。

冻结规则（审查 P0-2）：总体情绪与八个板块各自独立冻结——
- 有效记录（missing=False）：不被任何后续运行覆盖；
- 缺失记录（missing=True）：允许被补齐后的重算结果替换；
- 总体有效不代表板块有效；板块各自独立补齐。
结构向后兼容：旧记录无 sectors 字段也能正常读写。
"""
import json
import os
import tempfile
from pathlib import Path

HISTORY_FILE = "research_emotion_history.json"


def _atomic_write(obj, path):
    p = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".reh_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False)
        with open(tmp, encoding="utf-8") as fh:
            json.load(fh)
        os.replace(tmp, str(p))
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def load_history(path):
    p = Path(path)
    if not p.exists():
        return {"schemaVersion": 1, "records": {}}
    data = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("records"), dict):
        return data
    raise ValueError(f"历史研究记录格式非法: {p}")


def _thaw_frozen(old_rec, new_rec):
    """返回 (merged, changed)。有效冻结/缺失可更新的合并逻辑（总体 + sectors 独立）。"""
    changed = False
    merged = dict(old_rec)
    if old_rec.get("missing") and not new_rec.get("missing"):
        for k in ("fear", "greed", "composite", "nScored", "missing", "confirmedAt"):
            if k in new_rec:
                merged[k] = new_rec[k]
        changed = True
    old_secs = dict(old_rec.get("sectors") or {})
    for name, srec in (new_rec.get("sectors") or {}).items():
        o = old_secs.get(name)
        if o is None or (o.get("missing") and not srec.get("missing")):
            old_secs[name] = srec
            changed = True
    merged["sectors"] = old_secs
    return merged, changed


def upsert_records(history_path, new_records):
    """new_records: {date: record}。返回 (history, added, frozen, updated)。"""
    hist = load_history(history_path)
    recs = hist["records"]
    added, frozen, updated = [], [], []
    for d, rec in sorted(new_records.items()):
        if d not in recs:
            recs[d] = rec
            added.append(d)
        else:
            merged, changed = _thaw_frozen(recs[d], rec)
            recs[d] = merged
            (updated if changed else frozen).append(d)
    _atomic_write(hist, history_path)
    return hist, added, frozen, updated
