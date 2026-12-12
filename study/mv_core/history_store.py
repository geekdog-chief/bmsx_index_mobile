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


def upsert_records(history_path, new_records):
    """new_records: {date: record}。已存在的 date 不覆盖（冻结）；
    新 date 写入。返回 (history, added, frozen)。"""
    hist = load_history(history_path)
    recs = hist["records"]
    added, frozen = [], []
    for d, rec in sorted(new_records.items()):
        if d in recs:
            frozen.append(d)          # 历史已确认记录，不随缓存变化
        else:
            recs[d] = rec
            added.append(d)
    _atomic_write(hist, history_path)
    return hist, added, frozen
