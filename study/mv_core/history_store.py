"""独立历史研究记录（审查整改 2）：按市场观察日 upsert，重复运行不追加，
已确认记录不得因当前缓存变化而改变；绝不用产品兜底值替代研究值。"""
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


def _is_missing(rec):
    return bool(rec.get("missing"))


def upsert_records(history_path, new_records):
    """new_records: {date: record}。冻结规则（P1-2）：
    - 有效完整记录：永久冻结，不覆盖；
    - 临时缺失记录（missing=True）：允许被后续补齐的重算结果替换；
    - 新日期：写入。返回 (history, added, frozen, updated)。"""
    hist = load_history(history_path)
    recs = hist["records"]
    added, frozen, updated = [], [], []
    for d, rec in sorted(new_records.items()):
        if d not in recs:
            recs[d] = rec
            added.append(d)
        elif _is_missing(recs[d]) and not _is_missing(rec):
            recs[d] = rec              # 缺失 → 有效：解冻更新
            updated.append(d)
        elif _is_missing(recs[d]) and _is_missing(rec):
            frozen.append(d)           # 缺失 → 缺失：不重复写
        else:
            frozen.append(d)           # 有效 → 任意：冻结
    _atomic_write(hist, history_path)
    return hist, added, frozen, updated
